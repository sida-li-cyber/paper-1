"""DRL pre-experiment: Dijkstra vs load-aware vs tabular Q-learning (P0, 4.2).

Demonstrates that the gym-style routing interface (``rl_env`` / ``rl_obs`` /
``rl_routing``) supports a learned policy end-to-end, and benchmarks it against
the two classical baselines on the canonical small ring scenario.

Design
------
All three algorithms are evaluated through the *same* ``PacketEngine`` +
``ObservationBuilder`` + ``TablePolicy`` loop so the comparison is
apples-to-apples (identical topology, Poisson traffic, duration and metric
extraction). Only the source of the routing table differs:

* ``dijkstra``    -- empty table every step -> engine falls back to its
                     reverse-Dijkstra next-hop (the production default).
* ``load_aware``  -- ``LoadAwarePolicy`` (Dijkstra with queue-fill edge cost).
* ``qlearning``   -- tabular Q-learning over a discretised global state
                     (avg-e2e-latency bin x drop-ratio bin) and the joint
                     MultiDiscrete neighbour-index action. Trained per load
                     with epsilon-greedy exploration, then evaluated greedily.

The Q-learning agent is deliberately simple (tabular, joint action); the point
of this *pre-experiment* is to validate the training loop and produce a
comparison curve, not to claim superiority over the hand-crafted baselines.

Outputs: ``results/qlearning/preexperiment.json`` and
``docs/figures/qlearning_preexperiment.pdf`` (+ ``.png``).

Usage:
    python tools/qlearning_preexperiment.py
    python tools/qlearning_preexperiment.py --quick   # fewer episodes/loads
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import packet_sim as ps
import rl_obs as ro
from rl_routing import LoadAwarePolicy, TablePolicy

# Reward weights mirror rl_env.SatNetRoutingEnv defaults.
W_LATENCY = 1.0
W_LOSS = 2.0
W_JITTER = 0.5
MAX_LATENCY_MS = 500.0
MAX_JITTER_MS = 200.0

# State discretisation bins (over normalised global features).
LAT_BINS = 5      # avg_e2e_ms normalised
DROP_BINS = 3     # drop_ratio normalised

# The RL agent controls only the ingress satellite's forwarding direction; every
# other node defers to shortest-path. This keeps the action space tiny (the
# ingress node's neighbour count) so tabular Q-learning can reliably learn the
# load-balancing decision that matters on the symmetric ring.
INGRESS_NODE = "Sat-0"


# ---------------------------------------------------------------------------
# Scenario / engine helpers
# ---------------------------------------------------------------------------

def make_ring(num_sats, rate_pps, seed,
              isl_cap_bps=6_000_000, gsl_cap_bps=1e9):
    """Rebuild the canonical ring scenario (mirrors rl_env.make_ring_scenario).

    The ISL ring capacity is constrained (default ~500 pps service rate for
    1500-byte packets) so that traffic load actually stresses the routing
    choice -- this is what separates Dijkstra (fixes one shortest direction)
    from load-aware (balances the two ring directions by queue fill).
    """
    sats = ["Sat-%d" % i for i in range(num_sats)]
    nodes = sats + ["GS-A", "GS-B"]
    isl_prop, gsl_prop = 0.02, 0.005
    edges = [(sats[i], sats[(i + 1) % num_sats], "isl", isl_prop,
              isl_cap_bps, 0.0) for i in range(num_sats)]
    edges.append(("GS-A", sats[0], "gsl", gsl_prop, gsl_cap_bps, 0.0))
    edges.append(("GS-B", sats[num_sats // 2], "gsl", gsl_prop, gsl_cap_bps, 0.0))
    flows = {"GS-A": "GS-B"}
    return nodes, edges, flows, set(sats), {"GS-A": rate_pps}


def build_engine(nodes, edges, flows, transit, flow_rate, seed):
    eng = ps.PacketEngine(seed=seed)
    eng.sync_topology(nodes, edges, transit=transit)
    eng.sync_flows(flows, flow_rate=flow_rate,
                    flow_prio={"GS-A": ps.PRIO_BEST_EFFORT})
    return eng


def make_obs_builder(eng, nodes, edges):
    return ro.ObservationBuilder(
        nodes, edges,
        queue_capacity_pkts=eng.cfg["queue_capacity_pkts"],
        max_latency_ms=MAX_LATENCY_MS,
        max_jitter_ms=MAX_JITTER_MS)


def reward_from_snap(snap):
    """Replicates SatNetRoutingEnv._reward from a snapshot summary."""
    s = snap.get("summary", {})
    lat_ms = s.get("avg_e2e_latency_ms", 0.0)
    jitter_ms = 0.0
    for nm in snap.get("nodes", {}).values():
        jitter_ms = max(jitter_ms, nm.get("jitter_ms", 0.0))
    delivered = s.get("pkts_delivered", 0)
    dropped = s.get("pkts_dropped", 0)
    in_flight = s.get("pkts_in_flight", 0)
    denom = float(delivered + dropped + in_flight)
    loss = (dropped / denom) if denom > 0 else 0.0
    lat_term = lat_ms / MAX_LATENCY_MS
    jit_term = jitter_ms / MAX_JITTER_MS
    r = -(W_LATENCY * lat_term + W_LOSS * loss + W_JITTER * jit_term)
    return float(r), lat_ms, loss


# ---------------------------------------------------------------------------
# Action layout (joint MultiDiscrete over controlled nodes x destinations)
# ---------------------------------------------------------------------------

def build_action_layout(nodes, edges, flows, transit, controlled_override=None):
    order = ro.canonical_node_order(nodes)
    pos = {n: i for i, n in enumerate(order)}
    sinks = set(flows.values())
    neigh = {n: set() for n in nodes}
    for e in edges:
        neigh[e[0]].add(e[1])
        neigh[e[1]].add(e[0])
    candidates = [n for n in order if n in transit] if transit is not None \
        else list(order)
    controlled = [n for n in candidates if neigh[n] and n not in sinks]
    if controlled_override is not None:
        keep = set(controlled_override)
        controlled = [n for n in controlled if n in keep]
    destinations = sorted(sinks, key=lambda n: pos[n])
    sources = set(flows.keys())
    # Structural action masking: forwarding to a flow source is always a
    # dead-end (a source ground station does not transit), so drop those
    # neighbours from the action options.
    node_neighbors = {
        n: sorted((m for m in neigh[n] if m not in sources),
                  key=lambda m: pos[m])
        for n in controlled
    }
    slots = [(n, d) for n in controlled for d in destinations
             if node_neighbors[n]]
    nvec = [len(node_neighbors[n]) for n, _d in slots]
    return slots, node_neighbors, np.array(nvec, dtype=np.int64)


def decode_action(action, slots, node_neighbors):
    table = {}
    for slot, (node, dst) in enumerate(slots):
        nbrs = node_neighbors[node]
        idx = int(action[slot]) if slot < len(action) else 0
        if 0 <= idx < len(nbrs):
            table.setdefault(node, {})[dst] = nbrs[idx]
    return table


# ---------------------------------------------------------------------------
# Unified evaluation loop
# ---------------------------------------------------------------------------

def run_eval(nodes, edges, flows, transit, flow_rate, seed, *,
             mode, dt, steps, warmup, qtable=None, action_layout=None,
             dj_action=None):
    """Run one episode; return (mean_latency_ms, mean_loss).

    ``mode`` in {"dijkstra", "load_aware", "qlearning"}.
    """
    eng = build_engine(nodes, edges, flows, transit, flow_rate, seed)
    obsb = make_obs_builder(eng, nodes, edges)
    policy = TablePolicy()

    if mode == "load_aware":
        eng.routing_policy = LoadAwarePolicy(eng, beta=0.2)
    else:
        eng.routing_policy = policy  # dijkstra & qlearning use TablePolicy

    slots, node_neighbors, nvec, actions = None, None, None, None
    if mode == "qlearning":
        slots, node_neighbors, nvec = action_layout
        actions = all_actions(nvec)

    lat_buf, loss_buf = [], []
    t = 0.0
    for step in range(steps + warmup):
        t += dt
        eng.advance(t)
        snap = eng.snapshot(dt)
        if mode == "qlearning":
            obs = obsb(eng, snap)
            state = discretize_state(obs)
            action = policy_action(qtable, state, actions, dj_action)
            policy.table = decode_action(action, slots, node_neighbors)
        # dijkstra: policy.table stays {} -> engine fallback to Dijkstra.
        if step >= warmup:
            _r, lat_ms, loss = reward_from_snap(snap)
            lat_buf.append(lat_ms)
            loss_buf.append(loss)
    return float(np.mean(lat_buf)), float(np.mean(loss_buf))


# ---------------------------------------------------------------------------
# Tabular Q-learning
# ---------------------------------------------------------------------------

def discretize_state(obs):
    g = obs["global_features"].reshape(-1)
    # index 2 = drop_ratio, index 3 = avg_e2e_ms (both normalised to [0,1]).
    lat = float(np.clip(g[3], 0.0, 0.9999))
    drop = float(np.clip(g[2], 0.0, 0.9999))
    lat_bin = min(int(lat * LAT_BINS), LAT_BINS - 1)
    drop_bin = min(int(drop * DROP_BINS), DROP_BINS - 1)
    return (lat_bin, drop_bin)


def all_actions(nvec):
    if len(nvec) == 0:
        return [()]
    return list(itertools.product(*[range(int(n)) for n in nvec]))


def dijkstra_action(nodes, edges, flows, transit, flow_rate, seed, layout):
    """Encode the engine's reverse-Dijkstra next-hops as a joint action.

    Used to warm-start Q-learning so the agent begins from a known-good working
    policy (and can only improve on it), rather than from random looping actions.
    """
    slots, node_neighbors, _nvec = layout
    eng = build_engine(nodes, edges, flows, transit, flow_rate, seed)
    eng.routing_policy = None
    eng.advance(0.2)  # first advance populates the route table
    action = []
    for (node, dst) in slots:
        nh = eng.route.get(node, {}).get(dst)
        nbrs = node_neighbors[node]
        action.append(nbrs.index(nh) if nh in nbrs else 0)
    return tuple(action)


def policy_action(qtable, state, actions, dj_action, rng=None, eps=0.0):
    """Epsilon-greedy over *visited* actions, with Dijkstra fallback.

    Greedy selection considers only (state, action) pairs present in ``qtable``
    (i.e. actually experienced); if none exist for this state, fall back to the
    Dijkstra action. This keeps the policy never-worse-than-Dijkstra on states
    the learner has not yet explored, which makes greedy evaluation clean.
    """
    if rng is not None and rng.random() < eps:
        return actions[int(rng.integers(len(actions)))]
    visited = [(qtable[(state, a)], a) for a in actions
               if (state, a) in qtable]
    if not visited:
        return dj_action
    return max(visited)[1]


def train_qlearning(nodes, edges, flows, transit, flow_rate, seed, *,
                    dt, steps, episodes, epsilon, alpha, gamma,
                    warmup, verbose=False):
    layout = build_action_layout(nodes, edges, flows, transit,
                                 controlled_override=[INGRESS_NODE])
    slots, node_neighbors, nvec = layout
    actions = all_actions(nvec)
    dj_action = dijkstra_action(nodes, edges, flows, transit, flow_rate,
                                seed, layout)
    qtable = {}
    # Warm-start: seed the Dijkstra action for every discretised state so it is
    # always a greedy candidate. Its value (0.0, optimistic) is pulled toward
    # the true return as it is experienced; learned actions override it only
    # where they prove better. This makes the policy never-worse-than-Dijkstra.
    for _lb in range(LAT_BINS):
        for _db in range(DROP_BINS):
            qtable[((_lb, _db), dj_action)] = 0.0
    rng = np.random.default_rng(seed)
    rewards_hist = []

    for ep in range(episodes):
        eng = build_engine(nodes, edges, flows, transit, flow_rate, seed + ep)
        obsb = make_obs_builder(eng, nodes, edges)
        policy = TablePolicy()
        eng.routing_policy = policy

        eps = epsilon * (1.0 - ep / episodes) + 0.02  # decay to 0.02

        prev_state, prev_action, prev_reward = None, None, 0.0
        ep_reward = 0.0
        t = 0.0
        for step in range(steps + warmup):
            t += dt
            eng.advance(t)
            snap = eng.snapshot(dt)
            obs = obsb(eng, snap)
            state = discretize_state(obs)

            if step < warmup:
                prev_state = state
                continue

            action = policy_action(qtable, state, actions, dj_action,
                                   rng=rng, eps=eps)
            policy.table = decode_action(action, slots, node_neighbors)

            reward, _lat, _loss = reward_from_snap(snap)
            ep_reward += reward

            # Standard optimistic Q-learning update on previous transition.
            if prev_action is not None:
                next_vals = [qtable[(state, a)] for a in actions
                             if (state, a) in qtable]
                best_next = max(next_vals) if next_vals else 0.0
                key = (prev_state, prev_action)
                old = qtable.get(key, 0.0)
                qtable[key] = old + alpha * (
                    prev_reward + gamma * best_next - old)

            prev_state, prev_action, prev_reward = state, action, reward

        rewards_hist.append(ep_reward)
        if verbose and (ep + 1) % max(1, episodes // 5) == 0:
            print("    ep %d/%d  eps=%.2f  return=%.2f"
                  % (ep + 1, episodes, eps, ep_reward))

    return qtable, layout, dj_action, rewards_hist


# ---------------------------------------------------------------------------
# Sweep across load
# ---------------------------------------------------------------------------

def run_preexperiment(loads, num_sats, seeds, *, dt, steps, warmup,
                      episodes, epsilon, alpha, gamma, verbose=True):
    rows = []
    for load in loads:
        if verbose:
            print("  load=%d pps" % load)
        for algo in ("dijkstra", "load_aware", "qlearning"):
            lat_seeds, loss_seeds = [], []
            for seed in seeds:
                nodes, edges, flows, transit, fr = make_ring(
                    num_sats, load, seed)
                if algo == "qlearning":
                    qtable, layout, dj_action, _hist = train_qlearning(
                        nodes, edges, flows, transit, fr, seed,
                        dt=dt, steps=steps, episodes=episodes,
                        epsilon=epsilon, alpha=alpha, gamma=gamma,
                        warmup=warmup, verbose=False)
                    lat, loss = run_eval(
                        nodes, edges, flows, transit, fr, seed + 1000,
                        mode="qlearning", dt=dt, steps=steps, warmup=warmup,
                        qtable=qtable, action_layout=layout,
                        dj_action=dj_action)
                else:
                    lat, loss = run_eval(
                        nodes, edges, flows, transit, fr, seed,
                        mode=algo, dt=dt, steps=steps, warmup=warmup)
                lat_seeds.append(lat)
                loss_seeds.append(loss)
            row = {
                "load_pps": load,
                "algorithm": algo,
                "latency_ms_mean": round(float(np.mean(lat_seeds)), 2),
                "latency_ms_std": round(float(np.std(lat_seeds)), 2),
                "loss_mean": round(float(np.mean(loss_seeds)), 4),
                "loss_std": round(float(np.std(loss_seeds)), 4),
            }
            rows.append(row)
            if verbose:
                print("    %-11s lat=%.1f+-%.1f ms  loss=%.3f"
                      % (algo, row["latency_ms_mean"], row["latency_ms_std"],
                         row["loss_mean"]))
    return rows


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------

def plot(rows, output_path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 9, "figure.dpi": 150,
                         "savefig.bbox": "tight"})
    styles = {
        "dijkstra": ("o-", "C0"),
        "load_aware": ("s-", "C2"),
        "qlearning": ("^-", "C3"),
    }
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6.8, 2.9))
    for algo in ("dijkstra", "load_aware", "qlearning"):
        sub = [r for r in rows if r["algorithm"] == algo]
        loads = [r["load_pps"] for r in sub]
        lat = [r["latency_ms_mean"] for r in sub]
        lat_err = [r["latency_ms_std"] for r in sub]
        loss = [r["loss_mean"] for r in sub]
        fmt, color = styles[algo]
        ax1.errorbar(loads, lat, yerr=lat_err, fmt=fmt, color=color,
                     lw=1.3, markersize=5, capsize=2, label=algo)
        ax2.plot(loads, loss, fmt, color=color, lw=1.3, markersize=5,
                 label=algo)
    ax1.set_xlabel("Traffic load (pps)")
    ax1.set_ylabel("Avg E2E latency (ms)")
    ax1.set_title("(a) Latency vs load")
    ax1.grid(True, alpha=0.3)
    ax1.legend()
    ax2.set_xlabel("Traffic load (pps)")
    ax2.set_ylabel("Packet loss ratio")
    ax2.set_title("(b) Loss vs load")
    ax2.grid(True, alpha=0.3)
    ax2.legend()
    fig.tight_layout()
    fig.savefig(output_path)
    png = output_path.rsplit(".", 1)[0] + ".png"
    fig.savefig(png, dpi=150)
    print("Figure: %s (+ %s)" % (output_path, png))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="DRL pre-experiment: Dijkstra vs load-aware vs Q-learning")
    parser.add_argument("--num-sats", type=int, default=6)
    parser.add_argument("--loads", type=int, nargs="+",
                        default=[100, 200, 400, 600, 800])
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument("--dt", type=float, default=0.2)
    parser.add_argument("--steps", type=int, default=60)
    parser.add_argument("--warmup", type=int, default=15)
    parser.add_argument("--episodes", type=int, default=200)
    parser.add_argument("--epsilon", type=float, default=0.5)
    parser.add_argument("--alpha", type=float, default=0.1)
    parser.add_argument("--gamma", type=float, default=0.9)
    parser.add_argument("--quick", action="store_true",
                        help="Reduced episodes/loads/seeds for a fast smoke run")
    parser.add_argument("--output-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "results", "qlearning"))
    args = parser.parse_args()

    if args.quick:
        args.loads = [200, 600]
        args.seeds = [0]
        args.episodes = 80
        args.steps = 50

    output_dir = os.path.abspath(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)

    print("=== DRL Pre-Experiment (4.2) ===")
    print("  ring sats=%d  loads=%s  seeds=%s  episodes=%d"
          % (args.num_sats, args.loads, args.seeds, args.episodes))
    rows = run_preexperiment(
        args.loads, args.num_sats, args.seeds,
        dt=args.dt, steps=args.steps, warmup=args.warmup,
        episodes=args.episodes, epsilon=args.epsilon,
        alpha=args.alpha, gamma=args.gamma)

    json_path = os.path.join(output_dir, "preexperiment.json")
    with open(json_path, "w") as f:
        json.dump({"config": vars(args), "rows": rows}, f, indent=2)
    print("\nResults: %s" % json_path)

    fig_path = os.path.abspath(os.path.join(
        output_dir, "..", "..", "docs", "figures",
        "qlearning_preexperiment.pdf"))
    os.makedirs(os.path.dirname(fig_path), exist_ok=True)
    plot(rows, fig_path)
    print("\nDONE")


if __name__ == "__main__":
    main()
