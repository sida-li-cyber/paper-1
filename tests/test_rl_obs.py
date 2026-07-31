"""Validation for the RL observation space (Academic P0-1, task 1.1).

Acceptance criteria from docs/academic-p0-plan.md task 1.1:
  * the observation is a fixed-length vector / dict;
  * under a fixed seed, two resets produce an identical observation.

We additionally assert the nominal [0, 1] bounds on the normalized features
and that a driven episode actually populates the arrays (non-trivial traffic),
so the builder is proven to read real engine state rather than emit constants.

Run:  python tests/test_rl_obs.py
"""
import os
import sys

import numpy as np

# Engine + obs modules live in <root>/hypatia-master/satviz; tests in <root>/tests.
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import packet_sim as ps
import rl_obs as ro


# ---------------------------------------------------------------------------
# A small, fully deterministic scenario: an 8-satellite ISL ring plus two
# ground stations, one sourcing Poisson traffic to the other. Static topology
# (no handovers) so the only randomness is the seeded Poisson event stream.
# ---------------------------------------------------------------------------

def scenario():
    sats = ["Sat-%d" % i for i in range(8)]
    nodes = sats + ["GS-A", "GS-B"]
    edges = []
    for i in range(8):
        a, b = sats[i], sats[(i + 1) % 8]
        edges.append((a, b, "isl", 0.02))      # 20 ms ISL propagation
    edges.append(("GS-A", sats[0], "gsl", 0.005))
    edges.append(("GS-B", sats[4], "gsl", 0.005))
    flows = {"GS-A": "GS-B"}
    transit = set(sats)
    return nodes, edges, flows, transit


def drive(seed, seconds=2.0, dt=0.2):
    """Run one fresh engine over the scenario; return (builder, last_obs)."""
    nodes, edges, flows, transit = scenario()
    eng = ps.PacketEngine(seed=seed)
    eng.sync_topology(nodes, edges, transit=transit)
    eng.sync_flows(flows, flow_rate={"GS-A": 200.0},
                   flow_prio={"GS-A": ps.PRIO_BEST_EFFORT})
    builder = ro.ObservationBuilder(
        nodes, edges,
        queue_capacity_pkts=eng.cfg["queue_capacity_pkts"])
    t = 0.0
    obs = None
    for _ in range(int(round(seconds / dt))):
        t = round(t + dt, 9)
        eng.advance(t)
        obs = builder(eng, eng.snapshot(dt))
    return builder, obs, eng


def obs_equal(a, b):
    return (np.array_equal(a["node_features"], b["node_features"])
            and np.array_equal(a["link_features"], b["link_features"])
            and np.array_equal(a["global_features"], b["global_features"])
            and np.array_equal(a["sim_time"], b["sim_time"]))


def test_fixed_shape():
    builder, obs, _ = drive(seed=1)
    spec = builder.space_spec()
    assert obs["node_features"].shape == spec["node_features"]["shape"]
    assert obs["link_features"].shape == spec["link_features"]["shape"]
    assert obs["global_features"].shape == spec["global_features"]["shape"]
    # 10 nodes (8 sats + 2 GS), 10 undirected links (8 ring + 2 GSL).
    assert builder.num_nodes == 10, builder.num_nodes
    assert builder.num_edges == 10, builder.num_edges
    assert obs["node_features"].shape == (10, ro.NUM_NODE_FEATURES)
    assert obs["link_features"].shape == (10, ro.NUM_LINK_FEATURES)
    assert obs["global_features"].shape == (ro.NUM_GLOBAL_FEATURES,)
    print("[PASS] fixed shape: nodes=%d edges=%d" %
          (builder.num_nodes, builder.num_edges))


def test_determinism_two_resets():
    _, obs_a, _ = drive(seed=1234)
    _, obs_b, _ = drive(seed=1234)
    assert obs_equal(obs_a, obs_b), "same seed must give identical obs"
    # A different seed should (almost surely) diverge in the traffic counters.
    _, obs_c, _ = drive(seed=9999)
    assert not obs_equal(obs_a, obs_c), "different seed should differ"
    print("[PASS] determinism: identical obs under fixed seed, diverges otherwise")


def test_bounds_and_activity():
    builder, obs, eng = drive(seed=7, seconds=3.0)
    for key in ("node_features", "link_features", "global_features"):
        arr = obs[key]
        assert np.all(arr >= 0.0), (key, arr.min())
        # Nominal upper bound is 1.0; allow the documented soft overflow on
        # count features but nothing should be wildly out of range.
        assert np.all(arr <= 1.5), (key, arr.max())
    # Traffic actually happened: some packets delivered or dropped.
    assert eng.total_delivered + eng.total_dropped > 0, "no traffic generated"
    # The source node row must have a non-zero pkts_sent feature.
    src_row = obs["node_features"][builder.node_pos("GS-A")]
    assert src_row[0] > 0.0, "source pkts_sent feature is zero"
    # At least one link carried traffic (non-zero utilization row).
    assert obs["link_features"][:, 0].sum() > 0.0, "no link utilization recorded"
    print("[PASS] bounds in [0,1.5]; delivered=%d dropped=%d in_flight=%d" %
          (eng.total_delivered, eng.total_dropped, eng.in_flight))


def test_conservation_still_holds():
    # The observation layer is read-only; confirm the underlying engine still
    # satisfies exact packet conservation (generated = delivered+dropped+inflight).
    _, _, eng = drive(seed=42, seconds=2.0)
    gen = sum(eng.n_generated.values())
    assert gen == eng.total_delivered + eng.total_dropped + eng.in_flight, \
        (gen, eng.total_delivered, eng.total_dropped, eng.in_flight)
    print("[PASS] conservation: gen=%d = delivered+dropped+in_flight" % gen)


def main():
    test_fixed_shape()
    test_determinism_two_resets()
    test_bounds_and_activity()
    test_conservation_still_holds()
    print("ALL RL-OBS TESTS PASSED")


if __name__ == "__main__":
    main()
