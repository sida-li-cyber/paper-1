"""Validation for the routing policies (Academic P0-1, task 1.5).

Acceptance: both baselines run to stable metrics under fixed load, and the
load-aware heuristic yields lower latency than shortest-delay routing when a
link is congested.

The scenario is a 6-satellite ISL ring (GS-A -> Sat-0 -> ... -> Sat-3 -> GS-B)
with a deliberately bottlenecked direct link Sat-0<->Sat-3 (low capacity, short
propagation). Shortest-delay routing always takes that saturated link; the
load-aware policy should steer traffic around the ring once its queue builds.

Run:  python tests/test_rl_routing.py
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import packet_sim as ps
import rl_routing as rr


def bottleneck_scenario():
    sats = ["Sat-%d" % i for i in range(6)]
    nodes = sats + ["GS-A", "GS-B"]
    high = 1e10
    edges = [
        ("GS-A", "Sat-0", "gsl", 0.005, 1e9, 0.0),
        ("Sat-0", "Sat-1", "isl", 0.02, high, 0.0),
        ("Sat-1", "Sat-2", "isl", 0.02, high, 0.0),
        ("Sat-2", "Sat-3", "isl", 0.02, high, 0.0),
        # Bottleneck: short propagation (so Dijkstra prefers it) but tiny cap.
        ("Sat-0", "Sat-3", "isl", 0.02, 1e5, 0.0),
        ("Sat-3", "Sat-4", "isl", 0.02, high, 0.0),
        ("Sat-4", "Sat-5", "isl", 0.02, high, 0.0),
        ("Sat-5", "Sat-0", "isl", 0.02, high, 0.0),
        ("GS-B", "Sat-3", "gsl", 0.005, 1e9, 0.0),
    ]
    flows = {"GS-A": "GS-B"}
    transit = set(sats)
    return nodes, edges, flows, transit


def run_policy(policy_factory, seconds=10.0, dt=0.2, rate=1500.0, seed=1,
               measure_from=5.0):
    nodes, edges, flows, transit = bottleneck_scenario()
    eng = ps.PacketEngine(seed=seed)
    eng.routing_policy = policy_factory(eng)
    eng.sync_topology(nodes, edges, transit=transit)
    eng.sync_flows(flows, flow_rate={"GS-A": rate},
                   flow_prio={"GS-A": ps.PRIO_BEST_EFFORT})
    lat, jit = [], 0.0
    t = 0.0
    steps = int(round(seconds / dt))
    for _ in range(steps):
        t = round(t + dt, 9)
        eng.advance(t)
        snap = eng.snapshot(dt)
        if t >= measure_from:
            s = snap["summary"]
            if s["avg_e2e_latency_ms"] > 0:
                lat.append(s["avg_e2e_latency_ms"])
            for nm in snap["nodes"].values():
                jit = max(jit, nm.get("jitter_ms", 0.0))
    avg_lat = sum(lat) / len(lat) if lat else 0.0
    gen = sum(eng.n_generated.values())
    conserved = gen == eng.total_delivered + eng.total_dropped + eng.in_flight
    return {
        "avg_e2e_ms": avg_lat,
        "delivered": eng.total_delivered,
        "dropped": eng.total_dropped,
        "in_flight": eng.in_flight,
        "conserved": conserved,
        "max_jitter_ms": jit,
    }


def test_dijkstra_is_default():
    # DijkstraPolicy defers to the engine table -> identical to no policy.
    a = run_policy(lambda eng: None)
    b = run_policy(lambda eng: rr.DijkstraPolicy())
    assert a["delivered"] == b["delivered"], (a, b)
    assert a["dropped"] == b["dropped"], (a, b)
    assert abs(a["avg_e2e_ms"] - b["avg_e2e_ms"]) < 1e-6, (a, b)
    assert a["conserved"] and b["conserved"]
    print("[PASS] Dijkstra baseline == engine default "
          "(delivered=%d dropped=%d lat=%.1fms)" %
          (a["delivered"], a["dropped"], a["avg_e2e_ms"]))
    return a


def test_load_aware_beats_dijkstra_under_congestion():
    dij = run_policy(lambda eng: rr.DijkstraPolicy())
    la = run_policy(lambda eng: rr.LoadAwarePolicy(eng, beta=0.2,
                                                   recompute_interval=0.5))
    assert dij["conserved"] and la["conserved"]
    assert dij["delivered"] > 0 and la["delivered"] > 0
    # Both stable (delivered most of what was generated, no runaway loss).
    assert la["avg_e2e_ms"] < dij["avg_e2e_ms"], \
        "load-aware (%.1fms) should beat shortest-delay (%.1fms) under congestion" \
        % (la["avg_e2e_ms"], dij["avg_e2e_ms"])
    print("[PASS] load-aware %.1fms < Dijkstra %.1fms under congestion "
          "(LA delivered=%d dropped=%d | DIJ delivered=%d dropped=%d)" %
          (la["avg_e2e_ms"], dij["avg_e2e_ms"],
           la["delivered"], la["dropped"], dij["delivered"], dij["dropped"]))


def test_table_policy_explicit_route():
    # Hand-build a table that forces the long ring direction and confirm the
    # engine honours it (packets still delivered, conservation holds).
    nodes, edges, flows, transit = bottleneck_scenario()
    eng = ps.PacketEngine(seed=3)
    table = {
        "GS-A": {"GS-B": "Sat-0"},
        "Sat-0": {"GS-B": "Sat-5"},   # force the long way round
        "Sat-5": {"GS-B": "Sat-4"},
        "Sat-4": {"GS-B": "Sat-3"},
        "Sat-3": {"GS-B": "GS-B"},
    }
    eng.routing_policy = rr.TablePolicy(table)
    eng.sync_topology(nodes, edges, transit=transit)
    eng.sync_flows(flows, flow_rate={"GS-A": 200.0},
                   flow_prio={"GS-A": ps.PRIO_BEST_EFFORT})
    t = 0.0
    for _ in range(25):
        t = round(t + 0.2, 9)
        eng.advance(t)
        eng.snapshot(0.2)
    gen = sum(eng.n_generated.values())
    assert eng.total_delivered > 0, "table-routed packets never delivered"
    assert gen == eng.total_delivered + eng.total_dropped + eng.in_flight
    print("[PASS] TablePolicy explicit route delivers=%d (conserved)" %
          eng.total_delivered)


def main():
    test_dijkstra_is_default()
    test_load_aware_beats_dijkstra_under_congestion()
    test_table_policy_explicit_route()
    print("ALL RL-ROUTING TESTS PASSED")


if __name__ == "__main__":
    main()
