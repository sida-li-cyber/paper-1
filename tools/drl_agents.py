"""DRL routing agents: DQN and PPO (P0.5 Stage 4).

Deep RL agents for the SatNetRoutingEnv, replacing the tabular Q-learning
pre-experiment with scalable function approximation.

Architecture:
  - Shared observation encoder: flatten node_features + link_features + global
  - DQN: epsilon-greedy with target network, experience replay
  - PPO: actor-critic with GAE, clipped surrogate objective

Both agents operate on the env's MultiDiscrete action space with structural
action masking (illegal actions get -inf logit).

Usage:
    python tools/drl_agents.py --algo dqn --scale 32 --rate 600 --seeds 5
    python tools/drl_agents.py --algo ppo --scale 32 --rate 600 --seeds 5
    python tools/drl_agents.py --algo both --sweep  # full experiment matrix
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    import torch.nn.functional as F
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

from rl_env import SatNetRoutingEnv, StaticScenario, make_ring_scenario
from rl_obs import ObservationBuilder


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class DQNConfig:
    lr: float = 3e-4
    gamma: float = 0.99
    epsilon_start: float = 1.0
    epsilon_end: float = 0.02
    epsilon_decay_steps: int = 5000
    buffer_size: int = 50000
    batch_size: int = 64
    target_update_freq: int = 200
    hidden_dim: int = 128
    train_steps: int = 10000
    eval_episodes: int = 10


@dataclass
class PPOConfig:
    lr: float = 3e-4
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip_eps: float = 0.2
    entropy_coef: float = 0.01
    value_coef: float = 0.5
    max_grad_norm: float = 0.5
    ppo_epochs: int = 4
    mini_batch_size: int = 64
    rollout_steps: int = 128
    hidden_dim: int = 128
    train_iterations: int = 80
    eval_episodes: int = 10


# ---------------------------------------------------------------------------
# Observation encoder
# ---------------------------------------------------------------------------

def obs_to_vector(obs_dict, obs_builder):
    """Flatten observation dict -> 1D numpy array."""
    parts = []
    if "node_features" in obs_dict:
        parts.append(obs_dict["node_features"].flatten())
    if "link_features" in obs_dict:
        parts.append(obs_dict["link_features"].flatten())
    if "global_features" in obs_dict:
        parts.append(obs_dict["global_features"].flatten())
    if "sim_time" in obs_dict:
        parts.append(np.array([obs_dict["sim_time"]]))
    return np.concatenate(parts).astype(np.float32)


def get_action_mask(env):
    """Structural action mask (1=valid, 0=invalid), concatenated per slot.

    For each slot ``(node, dst)`` the destination is a flow sink; a neighbour
    that is itself a flow *source* is a back-to-source dead end (forwarding a
    packet back toward where it originated guarantees a loop / 100% loss), so
    it is masked out. This removes the structurally hopeless actions and lets
    the agent concentrate on the genuine load-balancing choice. Layout matches
    ``env.action_nvec`` (slot i occupies ``[offset_i, offset_i + nvec_i)``).
    """
    slots = getattr(env, "slots", None)
    nbrs = getattr(env, "node_neighbors", None)
    flows = getattr(getattr(env, "scenario", None), "flows", None)
    nvec = getattr(env, "action_nvec", None)
    if slots is None or nbrs is None or flows is None or nvec is None:
        return np.ones(int(env.action_space.nvec.sum()), dtype=np.float32)

    sources = set(flows.keys())
    mask = np.ones(int(nvec.sum()), dtype=np.float32)
    offset = 0
    for (node, dst), n in zip(slots, nvec):
        neighbours = nbrs[node]
        slot_mask = np.ones(int(n), dtype=np.float32)
        for j, m in enumerate(neighbours):
            if m in sources:
                slot_mask[j] = 0.0
        # Never fully mask a slot (degenerate head); fall back to all-valid.
        if not slot_mask.any():
            slot_mask[:] = 1.0
        mask[offset:offset + int(n)] = slot_mask
        offset += int(n)
    return mask


# ---------------------------------------------------------------------------
# DQN Agent
# ---------------------------------------------------------------------------

if HAS_TORCH:

    class DQNNetwork(nn.Module):
        def __init__(self, obs_dim, action_dims, hidden_dim=128):
            """Multi-head DQN: shared trunk + one head per action slot."""
            super().__init__()
            self.trunk = nn.Sequential(
                nn.Linear(obs_dim, hidden_dim),
                nn.ReLU(),
                nn.Linear(hidden_dim, hidden_dim),
                nn.ReLU(),
            )
            self.heads = nn.ModuleList([
                nn.Linear(hidden_dim, n_actions)
                for n_actions in action_dims
            ])
            self.action_dims = action_dims

        def forward(self, x, mask=None):
            h = self.trunk(x)
            q_values = []
            offset = 0
            for i, head in enumerate(self.heads):
                q = head(h)
                if mask is not None:
                    n = self.action_dims[i]
                    m = mask[:, offset:offset + n]
                    q = q + (1 - m) * (-1e9)
                    offset += n
                q_values.append(q)
            return q_values

    class ReplayBuffer:
        def __init__(self, capacity):
            self.buf = deque(maxlen=capacity)

        def push(self, obs, action, reward, next_obs, done, mask):
            self.buf.append((obs, action, reward, next_obs, done, mask))

        def sample(self, batch_size):
            indices = np.random.choice(len(self.buf), batch_size, replace=False)
            batch = [self.buf[i] for i in indices]
            return (np.array(b) for b in zip(*batch))

        def __len__(self):
            return len(self.buf)

    def train_dqn(env, obs_builder, config: DQNConfig, seed=0):
        """Train DQN agent, return (rewards_history, eval_results)."""
        torch.manual_seed(seed)
        np.random.seed(seed)

        obs_spec = obs_builder.space_spec()
        # Compute obs dimension.
        sample_obs, _ = env.reset(seed=seed)
        obs_vec = obs_to_vector(sample_obs, obs_builder)
        obs_dim = len(obs_vec)
        action_dims = list(env.action_space.nvec)

        net = DQNNetwork(obs_dim, action_dims, config.hidden_dim)
        target_net = DQNNetwork(obs_dim, action_dims, config.hidden_dim)
        target_net.load_state_dict(net.state_dict())
        optimizer = optim.Adam(net.parameters(), lr=config.lr)
        buffer = ReplayBuffer(config.buffer_size)

        rewards_history = []
        step_count = 0

        for episode in range(config.train_steps // env.episode_steps + 1):
            obs, info = env.reset(seed=seed + episode)
            obs_vec = obs_to_vector(obs, obs_builder)
            ep_reward = 0.0
            epsilon = max(config.epsilon_end,
                         config.epsilon_start - step_count / config.epsilon_decay_steps)

            for t in range(env.episode_steps):
                mask = get_action_mask(env)
                mask_t = torch.FloatTensor(mask).unsqueeze(0)

                if np.random.random() < epsilon:
                    # Random valid action.
                    action = np.array([
                        np.random.choice(np.where(
                            mask[sum(action_dims[:i]):sum(action_dims[:i+1])] > 0
                        )[0]) if mask[sum(action_dims[:i]):sum(action_dims[:i+1])].any()
                        else 0
                        for i in range(len(action_dims))
                    ])
                else:
                    with torch.no_grad():
                        obs_t = torch.FloatTensor(obs_vec).unsqueeze(0)
                        q_heads = net(obs_t, mask_t)
                        action = np.array([q.argmax(dim=-1).item() for q in q_heads])

                next_obs, reward, terminated, truncated, info = env.step(action)
                done = terminated or truncated
                next_vec = obs_to_vector(next_obs, obs_builder)
                next_mask = get_action_mask(env)

                buffer.push(obs_vec, action, reward, next_vec, done, mask)
                obs_vec = next_vec
                ep_reward += reward
                step_count += 1

                # Train.
                if len(buffer) >= config.batch_size and step_count % 4 == 0:
                    b_obs, b_act, b_rew, b_next, b_done, b_mask = buffer.sample(config.batch_size)
                    b_obs_t = torch.FloatTensor(b_obs)
                    b_next_t = torch.FloatTensor(b_next)
                    b_rew_t = torch.FloatTensor(b_rew)
                    b_done_t = torch.FloatTensor(b_done.astype(np.float32))
                    b_mask_t = torch.FloatTensor(b_mask)

                    q_heads = net(b_obs_t, b_mask_t)
                    with torch.no_grad():
                        next_q_heads = target_net(b_next_t, b_mask_t)
                        next_q = torch.stack([q.max(dim=-1)[0] for q in next_q_heads]).sum(0)
                        target = b_rew_t + config.gamma * next_q * (1 - b_done_t)

                    loss = sum(
                        F.mse_loss(q_heads[i][np.arange(len(b_act)), b_act[:, i]], target)
                        for i in range(len(action_dims))
                    )
                    optimizer.zero_grad()
                    loss.backward()
                    optimizer.step()

                if step_count % config.target_update_freq == 0:
                    target_net.load_state_dict(net.state_dict())

                if done:
                    break

            rewards_history.append(ep_reward)

        # Evaluation.
        eval_results = evaluate_agent(env, obs_builder, net, action_dims,
                                      config.eval_episodes, seed + 9999)
        return rewards_history, eval_results

    # -------------------------------------------------------------------
    # PPO Agent
    # -------------------------------------------------------------------

    class ActorCritic(nn.Module):
        def __init__(self, obs_dim, action_dims, hidden_dim=128):
            super().__init__()
            self.trunk = nn.Sequential(
                nn.Linear(obs_dim, hidden_dim),
                nn.Tanh(),
                nn.Linear(hidden_dim, hidden_dim),
                nn.Tanh(),
            )
            self.policy_heads = nn.ModuleList([
                nn.Linear(hidden_dim, n) for n in action_dims
            ])
            self.value_head = nn.Linear(hidden_dim, 1)
            self.action_dims = action_dims

        def forward(self, x, mask=None):
            h = self.trunk(x)
            logits = []
            offset = 0
            for i, head in enumerate(self.policy_heads):
                l = head(h)
                if mask is not None:
                    n = self.action_dims[i]
                    m = mask[:, offset:offset + n]
                    l = l + (1 - m) * (-1e9)
                    offset += n
                logits.append(l)
            value = self.value_head(h)
            return logits, value

        def get_action(self, obs_t, mask_t):
            logits, value = self.forward(obs_t, mask_t)
            dists = [torch.distributions.Categorical(logits=l) for l in logits]
            actions = [d.sample() for d in dists]
            log_prob = sum(d.log_prob(a) for d, a in zip(dists, actions))
            entropy = sum(d.entropy() for d in dists)
            return actions, log_prob, entropy, value.squeeze(-1)

    def train_ppo(env, obs_builder, config: PPOConfig, seed=0):
        """Train PPO agent, return (rewards_history, eval_results)."""
        torch.manual_seed(seed)
        np.random.seed(seed)

        sample_obs, _ = env.reset(seed=seed)
        obs_vec = obs_to_vector(sample_obs, obs_builder)
        obs_dim = len(obs_vec)
        action_dims = list(env.action_space.nvec)

        net = ActorCritic(obs_dim, action_dims, config.hidden_dim)
        optimizer = optim.Adam(net.parameters(), lr=config.lr)

        rewards_history = []

        for iteration in range(config.train_iterations):
            # Rollout.
            obs_list, act_list, rew_list = [], [], []
            log_prob_list, val_list, mask_list = [], [], []
            obs, _ = env.reset(seed=seed + iteration)
            obs_vec = obs_to_vector(obs, obs_builder)
            ep_reward = 0.0

            for t in range(config.rollout_steps):
                mask = get_action_mask(env)
                obs_t = torch.FloatTensor(obs_vec).unsqueeze(0)
                mask_t = torch.FloatTensor(mask).unsqueeze(0)

                with torch.no_grad():
                    actions, log_prob, entropy, value = net.get_action(obs_t, mask_t)

                action_np = np.array([a.item() for a in actions])
                next_obs, reward, terminated, truncated, info = env.step(action_np)
                done = terminated or truncated

                obs_list.append(obs_vec)
                act_list.append(action_np)
                rew_list.append(reward)
                log_prob_list.append(log_prob.item())
                val_list.append(value.item())
                mask_list.append(mask)
                ep_reward += reward

                obs_vec = obs_to_vector(next_obs, obs_builder)
                if done:
                    obs, _ = env.reset()
                    obs_vec = obs_to_vector(obs, obs_builder)

            rewards_history.append(ep_reward)

            # GAE.
            with torch.no_grad():
                _, _, _, last_val = net.get_action(
                    torch.FloatTensor(obs_vec).unsqueeze(0),
                    torch.FloatTensor(mask).unsqueeze(0))
                last_val = last_val.item()

            advantages = np.zeros(config.rollout_steps)
            gae = 0.0
            for t in reversed(range(config.rollout_steps)):
                next_val = val_list[t + 1] if t + 1 < config.rollout_steps else last_val
                delta = rew_list[t] + config.gamma * next_val - val_list[t]
                gae = delta + config.gamma * config.gae_lambda * gae
                advantages[t] = gae
            returns = advantages + np.array(val_list)

            # PPO update.
            obs_arr = torch.FloatTensor(np.array(obs_list))
            act_arr = torch.LongTensor(np.array(act_list))
            old_lp = torch.FloatTensor(log_prob_list)
            adv_t = torch.FloatTensor(advantages)
            ret_t = torch.FloatTensor(returns)
            mask_arr = torch.FloatTensor(np.array(mask_list))
            adv_t = (adv_t - adv_t.mean()) / (adv_t.std() + 1e-8)

            for _ in range(config.ppo_epochs):
                indices = np.random.permutation(config.rollout_steps)
                for start in range(0, config.rollout_steps, config.mini_batch_size):
                    idx = indices[start:start + config.mini_batch_size]
                    mb_obs = obs_arr[idx]
                    mb_act = act_arr[idx]
                    mb_old_lp = old_lp[idx]
                    mb_adv = adv_t[idx]
                    mb_ret = ret_t[idx]
                    mb_mask = mask_arr[idx]

                    logits, values = net(mb_obs, mb_mask)
                    dists = [torch.distributions.Categorical(logits=l) for l in logits]
                    new_lp = sum(d.log_prob(mb_act[:, i]) for i, d in enumerate(dists))
                    entropy = sum(d.entropy() for d in dists).mean()

                    ratio = torch.exp(new_lp - mb_old_lp)
                    surr1 = ratio * mb_adv
                    surr2 = torch.clamp(ratio, 1 - config.clip_eps, 1 + config.clip_eps) * mb_adv
                    policy_loss = -torch.min(surr1, surr2).mean()
                    value_loss = F.mse_loss(values.squeeze(-1), mb_ret)
                    loss = (policy_loss + config.value_coef * value_loss
                            - config.entropy_coef * entropy)

                    optimizer.zero_grad()
                    loss.backward()
                    nn.utils.clip_grad_norm_(net.parameters(), config.max_grad_norm)
                    optimizer.step()

        # Evaluation.
        eval_results = evaluate_agent_ppo(env, obs_builder, net, action_dims,
                                          config.eval_episodes, seed + 9999)
        return rewards_history, eval_results

    # -------------------------------------------------------------------
    # Evaluation helpers
    # -------------------------------------------------------------------

    def evaluate_agent(env, obs_builder, net, action_dims, n_episodes, seed):
        """Evaluate DQN agent greedily."""
        results = []
        for ep in range(n_episodes):
            obs, _ = env.reset(seed=seed + ep)
            obs_vec = obs_to_vector(obs, obs_builder)
            ep_reward = 0.0
            for t in range(env.episode_steps):
                mask = get_action_mask(env)
                with torch.no_grad():
                    obs_t = torch.FloatTensor(obs_vec).unsqueeze(0)
                    mask_t = torch.FloatTensor(mask).unsqueeze(0)
                    q_heads = net(obs_t, mask_t)
                    action = np.array([q.argmax(dim=-1).item() for q in q_heads])
                obs, reward, terminated, truncated, info = env.step(action)
                obs_vec = obs_to_vector(obs, obs_builder)
                ep_reward += reward
                if terminated or truncated:
                    break
            results.append({"reward": ep_reward, "info": info})
        return results

    def evaluate_agent_ppo(env, obs_builder, net, action_dims, n_episodes, seed):
        """Evaluate PPO agent stochastically."""
        results = []
        for ep in range(n_episodes):
            obs, _ = env.reset(seed=seed + ep)
            obs_vec = obs_to_vector(obs, obs_builder)
            ep_reward = 0.0
            for t in range(env.episode_steps):
                mask = get_action_mask(env)
                with torch.no_grad():
                    obs_t = torch.FloatTensor(obs_vec).unsqueeze(0)
                    mask_t = torch.FloatTensor(mask).unsqueeze(0)
                    actions, _, _, _ = net.get_action(obs_t, mask_t)
                    action = np.array([a.item() for a in actions])
                obs, reward, terminated, truncated, info = env.step(action)
                obs_vec = obs_to_vector(obs, obs_builder)
                ep_reward += reward
                if terminated or truncated:
                    break
            results.append({"reward": ep_reward, "info": info})
        return results


# ---------------------------------------------------------------------------
# Experiment runner
# ---------------------------------------------------------------------------

def evaluate_dijkstra(env, n_episodes, seed):
    """Baseline: pure shortest-path (Dijkstra) routing, no learning.

    Feeding an out-of-range action index for every slot makes decode_action
    build an *empty* forwarding table, so every (node, dst) decision defers
    to the engine's built-in Dijkstra next-hop. The invalid-action penalty is
    zeroed for the baseline so its reward is directly comparable to the
    learners (which are not penalised for choosing valid neighbours).
    """
    n_slots = len(env.action_nvec)
    dummy = np.full(n_slots, 999, dtype=int)   # all out-of-range -> defer
    saved_penalty = env.invalid_action_penalty
    env.invalid_action_penalty = 0.0
    results = []
    try:
        for ep in range(n_episodes):
            obs, _ = env.reset(seed=seed + ep)
            ep_reward = 0.0
            info = {}
            for _t in range(env.episode_steps):
                obs, reward, terminated, truncated, info = env.step(dummy)
                ep_reward += reward
                if terminated or truncated:
                    break
            results.append({"reward": ep_reward, "info": info})
    finally:
        env.invalid_action_penalty = saved_penalty
    return results


def run_experiment(algo, scale, rate_pps, seed, isl_cap_bps=6e6,
                   dqn_config=None, ppo_config=None,
                   control_nodes=("Sat-0",)):
    """Run one experiment configuration.

    ``control_nodes`` restricts the agent's action space to the given nodes
    (default: just the ingress satellite ``Sat-0``). Controlling only the
    ingress forwarding direction is the structurally-reduced, learnable
    formulation: the joint full-network MultiDiscrete action does not converge
    with tabular/DQN methods, whereas the 2-action ingress choice learns to
    load-balance the two ring directions under congestion. The engine still
    forwards through every transit satellite; uncontrolled (node, dst) pairs
    defer to the built-in Dijkstra next hop.
    """
    scenario = make_ring_scenario(scale, rate_pps, seed=seed,
                                  isl_cap_bps=isl_cap_bps)
    env = SatNetRoutingEnv(scenario, episode_steps=50,
                           control_nodes=list(control_nodes))
    # The env builds and exposes its own ObservationBuilder (initialised with
    # the scenario's nodes/edges), but only during the first reset(); trigger
    # one reset so env.obs_builder exists. Trainers reset again internally.
    env.reset(seed=seed)
    obs_builder = env.obs_builder

    if algo == "dqn":
        config = dqn_config or DQNConfig()
        rewards, eval_res = train_dqn(env, obs_builder, config, seed)
    elif algo == "ppo":
        config = ppo_config or PPOConfig()
        rewards, eval_res = train_ppo(env, obs_builder, config, seed)
    elif algo == "dijkstra":
        eval_episodes = (dqn_config.eval_episodes if dqn_config
                         else DQNConfig().eval_episodes)
        rewards = []
        eval_res = evaluate_dijkstra(env, eval_episodes, seed + 9999)
    else:
        raise ValueError("Unknown algo: %s" % algo)

    # Aggregate eval metrics. The env reports per-step metrics inside
    # info["reward_components"]: latency is normalised by max_latency_ms,
    # loss is already a drop ratio, jitter is normalised by max_jitter_ms.
    eval_rewards = [r["reward"] for r in eval_res]
    latencies, losses, fallbacks = [], [], []
    delivered, dropped = [], []
    for r in eval_res:
        info = r.get("info")
        if not isinstance(info, dict):
            continue
        comps = info.get("reward_components", {})
        latencies.append(comps.get("latency", 0.0) * env.max_latency_ms)
        losses.append(comps.get("loss", 0.0))
        fallbacks.append(info.get("fallback_decisions", 0))
        delivered.append(info.get("pkts_delivered", 0))
        dropped.append(info.get("pkts_dropped", 0))

    return {
        "algo": algo,
        "scale": scale,
        "rate_pps": rate_pps,
        "seed": seed,
        "eval_reward_mean": float(np.mean(eval_rewards)),
        "eval_reward_std": float(np.std(eval_rewards)),
        "eval_latency_ms": float(np.mean(latencies)) if latencies else 0.0,
        "eval_loss_ratio": float(np.mean(losses)) if losses else 0.0,
        "eval_fallback_mean": float(np.mean(fallbacks)) if fallbacks else 0.0,
        "eval_delivered": float(np.mean(delivered)) if delivered else 0.0,
        "eval_dropped": float(np.mean(dropped)) if dropped else 0.0,
        "train_final_reward": float(rewards[-1]) if rewards else 0.0,
    }


def main():
    if not HAS_TORCH:
        print("ERROR: torch not installed. Run:")
        print("  pip install torch --index-url https://download.pytorch.org/whl/cpu")
        sys.exit(1)

    parser = argparse.ArgumentParser(description="DRL routing experiments (P0.5-4)")
    parser.add_argument("--algo", choices=["dqn", "ppo", "dijkstra", "all"],
                        default="all")
    parser.add_argument("--scale", type=int, default=16)
    parser.add_argument("--rate", type=int, default=600)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--train-steps", type=int, default=DQNConfig.train_steps,
                        help="DQN environment steps per run")
    parser.add_argument("--ppo-iterations", type=int,
                        default=PPOConfig.train_iterations,
                        help="PPO rollout iterations per run")
    parser.add_argument("--eval-episodes", type=int,
                        default=DQNConfig.eval_episodes)
    parser.add_argument("--threads", type=int, default=4,
                        help="torch CPU thread count")
    parser.add_argument("--sweep", action="store_true",
                        help="Run a load/scale sweep (scales x rates x algos x seeds)")
    parser.add_argument("--json", default=None)
    args = parser.parse_args()

    torch.set_num_threads(args.threads)

    if args.algo == "all":
        algos = ["dijkstra", "dqn", "ppo"]
    else:
        algos = [args.algo]

    if args.sweep:
        # Tractable CPU matrix; the full 4x4 grid is infeasible (~days).
        scales = [8, 16]
        rates = [400, 600, 800]
    else:
        scales = [args.scale]
        rates = [args.rate]

    dqn_cfg = DQNConfig(train_steps=args.train_steps,
                        eval_episodes=args.eval_episodes)
    ppo_cfg = PPOConfig(train_iterations=args.ppo_iterations,
                        eval_episodes=args.eval_episodes)

    results = []
    total = len(algos) * len(scales) * len(rates) * args.seeds
    done = 0
    for algo in algos:
        for scale in scales:
            for rate in rates:
                for seed in range(args.seeds):
                    done += 1
                    print("[%d/%d] %s scale=%d rate=%d seed=%d ..." %
                          (done, total, algo, scale, rate, seed), end=" ")
                    sys.stdout.flush()
                    t0 = time.time()
                    try:
                        r = run_experiment(algo, scale, rate, seed,
                                           dqn_config=dqn_cfg, ppo_config=ppo_cfg)
                        print("reward=%.1f lat=%.1fms loss=%.1f%% (%.0fs)" %
                              (r["eval_reward_mean"], r["eval_latency_ms"],
                               r["eval_loss_ratio"] * 100, time.time() - t0))
                        results.append(r)
                    except Exception as e:
                        print("FAILED: %s" % e)
                        results.append({"algo": algo, "scale": scale,
                                       "rate_pps": rate, "seed": seed,
                                       "error": str(e)})

    # Save.
    output = args.json or os.path.join(
        os.path.dirname(__file__), "..", "results", "drl", "experiment.json")
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    with open(output, "w") as f:
        json.dump(results, f, indent=2)
    print("\nResults -> %s (%d runs)" % (output, len(results)))


if __name__ == "__main__":
    main()
