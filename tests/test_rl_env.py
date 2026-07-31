"""Validation for the gym environment (Academic P0-1, tasks 1.2/1.3/1.4/1.6).

Acceptance:
  * 1.4  reset/step/render/close contract holds; passes the built-in env_check
         (the gym.utils.env_checker equivalent, usable without gymnasium);
  * 1.2  action layout is topology-derived and structurally valid (no illegal
         next-hops representable);
  * 1.3  a single episode's return is reproducible and reward components are
         individually readable;
  * 1.6  a random policy runs an episode without crashing, packet conservation
         stays exact, and step frequency is in the hundreds of Hz.

Run:  python tests/test_rl_env.py
"""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import rl_env as re


def test_env_check():
    env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=8, seed=11),
                              seed=11, episode_steps=20)
    assert env.env_check() is True
    print("[PASS] env_check (shapes / contract / determinism / conservation)")


def test_action_layout():
    env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=8), seed=0)
    # 8 satellites are the forwarding nodes; GS-A/GS-B are source/sink.
    assert env.controlled_nodes == ["Sat-%d" % i for i in range(8)], \
        env.controlled_nodes
    assert env.destinations == ["GS-B"], env.destinations
    assert len(env.slots) == 8, len(env.slots)
    # Each ring satellite has 2-3 neighbours; every action slot must have a
    # positive arity so the whole action space is legal.
    assert np.all(env.action_nvec >= 2), env.action_nvec
    # decode_action maps a zero action to real neighbours only.
    table, invalid = env.decode_action(np.zeros(len(env.slots), dtype=np.int64))
    assert invalid == 0
    for node, hops in table.items():
        for dst, nh in hops.items():
            assert nh in env.node_neighbors[node], (node, dst, nh)
    print("[PASS] action layout: %d slots, nvec=%s, all legal" %
          (len(env.slots), env.action_nvec.tolist()))


def test_reward_components_readable():
    env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=8, rate_pps=400),
                              seed=5, episode_steps=15)
    obs, info = env.reset()
    rng = np.random.default_rng(0)
    last = None
    total = 0.0
    for _ in range(15):
        a = (rng.random(len(env.action_nvec)) * env.action_nvec).astype(np.int64)
        obs, reward, terminated, truncated, info = env.step(a)
        total += reward
        last = info
    comps = last["reward_components"]
    assert set(comps) == {"latency", "loss", "jitter"}, comps
    assert all(isinstance(v, float) for v in comps.values())
    assert isinstance(total, float)
    print("[PASS] reward components readable: %s (episode return=%.4f)" %
          ({k: round(v, 4) for k, v in comps.items()}, total))


def test_random_episode_no_crash_conservation():
    env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=12, rate_pps=300),
                              seed=3, episode_steps=60)
    obs, info = env.reset()
    rng = np.random.default_rng(3)
    terminated = False
    steps = 0
    while not terminated:
        a = (rng.random(len(env.action_nvec)) * env.action_nvec).astype(np.int64)
        obs, reward, terminated, truncated, info = env.step(a)
        steps += 1
        assert info["conserved"], "conservation violated at step %d" % steps
        assert info["invalid_actions"] == 0
    assert steps == 60, steps
    assert terminated and not truncated
    assert info["pkts_delivered"] + info["pkts_dropped"] > 0
    print("[PASS] random episode: %d steps, delivered=%d dropped=%d, conserved"
          % (steps, info["pkts_delivered"], info["pkts_dropped"]))


def test_episode_return_reproducible():
    def episode_return(seed):
        env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=8, seed=seed),
                                  seed=seed, episode_steps=25)
        env.reset()
        rng = np.random.default_rng(seed)
        total = 0.0
        for _ in range(25):
            a = (rng.random(len(env.action_nvec)) * env.action_nvec).astype(np.int64)
            _, r, *_ = env.step(a)
            total += r
        return total
    r1 = episode_return(21)
    r2 = episode_return(21)
    assert r1 == r2, (r1, r2)
    print("[PASS] episode return reproducible under fixed seed (%.6f)" % r1)


def test_step_frequency():
    # Measure stepping overhead under a stable, non-looping policy -- the
    # regime an RL agent operates in. (Random actions create routing loops that
    # multiply DES events and are not representative of env overhead.)
    env = re.SatNetRoutingEnv(re.make_ring_scenario(num_sats=8), seed=0,
                              episode_steps=100000)
    env.reset()
    # Encode the engine's Dijkstra next-hop for every slot as a fixed action.
    eng = env.engine
    eng.advance(0.0)  # force the first route refresh so engine.route is filled
    good = np.zeros(len(env.slots), dtype=np.int64)
    for slot, (node, dst) in enumerate(env.slots):
        nh = eng.route.get(node, {}).get(dst)
        nbrs = env.node_neighbors[node]
        good[slot] = nbrs.index(nh) if nh in nbrs else 0
    t0 = time.perf_counter()
    steps = 3000
    for _ in range(steps):
        env.step(good)
    elapsed = time.perf_counter() - t0
    hz = steps / elapsed
    assert hz >= 200, "step frequency too low: %.0f Hz" % hz
    print("[PASS] step frequency %.0f Hz under stable policy (>= 200)" % hz)


def main():
    test_env_check()
    test_action_layout()
    test_reward_components_readable()
    test_random_episode_no_crash_conservation()
    test_episode_return_reproducible()
    test_step_frequency()
    print("ALL RL-ENV TESTS PASSED")


if __name__ == "__main__":
    main()
