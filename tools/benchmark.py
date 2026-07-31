"""Performance benchmark & correctness validation (Academic P0-3, task 4.1).

Produces the tool-paper experiment set:
  1. Scalability benchmark: ticks/s and snapshot size at 72/440/1584/4000 sats.
  2. Correctness: packet conservation (exact), M/D/1 queueing validation,
     per-hop latency decomposition.

Outputs a JSON results file + paper-quality performance curve (PDF/PNG).

Usage:
    python tools/benchmark.py [--output-dir results/benchmark]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import packet_sim as ps

# ---------------------------------------------------------------------------
# Constellation & topology generation (structured Walker-delta grid)
# ---------------------------------------------------------------------------

def walker_delta_topology(planes, sats_per, alt_km=550.0, isl_prop_s=0.02):
    """Generate nodes + ISL edges for a Walker-delta grid.

    Returns (nodes, edges, transit) where edges are 4-tuples (a, b, 'isl', prop).
    """
    nodes = []
    for p in range(planes):
        for s in range(sats_per):
            nodes.append("Sat-%d-%d" % (p, s))
    edges = []
    for p in range(planes):
        for s in range(sats_per):
            src = "Sat-%d-%d" % (p, s)
            # Intra-plane ring.
            dst_intra = "Sat-%d-%d" % (p, (s + 1) % sats_per)
            edges.append((src, dst_intra, "isl", isl_prop_s))
            # Inter-plane (to same position in next plane).
            dst_inter = "Sat-%d-%d" % ((p + 1) % planes, s)
            edges.append((src, dst_inter, "isl", isl_prop_s))
    transit = set(nodes)
    return nodes, edges, transit


def add_ground_flows(nodes, edges, num_gs=4, rate_pps=200.0):
    """Attach ground stations with Poisson flows to random satellites."""
    import random
    rng = random.Random(42)
    sats = [n for n in nodes if n.startswith("Sat-")]
    flows = {}
    for i in range(num_gs):
        gs = "GS-%d" % i
        src_sat = rng.choice(sats)
        dst_sat = rng.choice(sats)
        while dst_sat == src_sat:
            dst_sat = rng.choice(sats)
        nodes.append(gs)
        edges.append((gs, src_sat, "gsl", 0.005))
        flows[gs] = dst_sat  # route towards dst_sat (not another GS)
    # Actually flows go GS -> nearest sat -> mesh -> dst sat.
    # For benchmark simplicity: GS sources to a sat, sink is another GS.
    # Redo: pairs of GS (source, sink).
    nodes_clean = [n for n in nodes if not n.startswith("GS-")]
    edges_clean = [e for e in edges if "gsl" not in e[2]]
    flows = {}
    for i in range(num_gs // 2):
        gs_src = "GS-src-%d" % i
        gs_dst = "GS-dst-%d" % i
        src_sat = rng.choice(sats)
        dst_sat = rng.choice(sats)
        nodes_clean.extend([gs_src, gs_dst])
        edges_clean.append((gs_src, src_sat, "gsl", 0.005))
        edges_clean.append((gs_dst, dst_sat, "gsl", 0.005))
        flows[gs_src] = gs_dst
    return nodes_clean, edges_clean, flows


# ---------------------------------------------------------------------------
# Benchmark runner
# ---------------------------------------------------------------------------

SCALES = [
    (72, 6, 12),
    (440, 20, 22),
    (1584, 72, 22),
    (4032, 72, 56),
]


def bench_scale(planes, sats_per, ticks=200, dt=0.2, rate_pps=200.0, seed=0):
    """Run the engine at a given scale; return performance metrics."""
    nodes, edges, transit = walker_delta_topology(planes, sats_per)
    nodes, edges, flows = add_ground_flows(nodes, edges, num_gs=8,
                                           rate_pps=rate_pps)
    eng = ps.PacketEngine(seed=seed)
    eng.sync_topology(nodes, edges, transit=transit)
    flow_rate = {src: rate_pps for src in flows}
    eng.sync_flows(flows, flow_rate=flow_rate)

    # Warm-up (route computation).
    eng.advance(dt)
    eng.snapshot(dt)

    # Timed run.
    t = dt
    t0 = time.perf_counter()
    snap_size = 0
    for _ in range(ticks):
        t += dt
        eng.advance(t)
        snap = eng.snapshot(dt)
        if snap_size == 0:
            serializable = dict(snap)
            serializable["links"] = {
                "|".join(sorted(k)): v for k, v in snap["links"].items()
            }
            snap_size = len(json.dumps(serializable, default=str))
    elapsed = time.perf_counter() - t0

    gen = sum(eng.n_generated.values())
    conserved = gen == eng.total_delivered + eng.total_dropped + eng.in_flight
    return {
        "sats": planes * sats_per,
        "planes": planes,
        "sats_per": sats_per,
        "nodes": len(nodes),
        "edges": len(edges),
        "ticks": ticks,
        "elapsed_s": round(elapsed, 3),
        "ticks_per_sec": round(ticks / elapsed, 1),
        "snapshot_kb": round(snap_size / 1024, 1),
        "delivered": eng.total_delivered,
        "dropped": eng.total_dropped,
        "in_flight": eng.in_flight,
        "conserved": conserved,
    }


# ---------------------------------------------------------------------------
# Correctness: M/D/1 validation
# ---------------------------------------------------------------------------

def validate_md1():
    """Single-link M/D/1 queueing: compare measured latency with theory.

    Setup: source -> bottleneck link (low capacity) -> sink.
    Theory: E[W] = rho / (2*mu*(1-rho)) + 1/mu  (M/D/1 sojourn).
    """
    cap_bps = 1e6  # 1 Mbps bottleneck
    pkt_size = 1500  # bytes
    service_rate = cap_bps / (pkt_size * 8)  # pkts/s (mu)
    arrival_rate = service_rate * 0.7  # rho = 0.7
    rho = arrival_rate / service_rate

    # Theory: M/D/1 mean sojourn = service_time + rho/(2*mu*(1-rho))
    service_time_s = 1.0 / service_rate
    md1_sojourn_s = service_time_s + rho / (2 * service_rate * (1 - rho))
    md1_sojourn_ms = md1_sojourn_s * 1000

    # Simulation: 2-node chain with bottleneck.
    nodes = ["Src", "Mid", "Dst"]
    prop_s = 0.001  # 1ms propagation per hop (negligible vs queueing)
    edges = [
        ("Src", "Mid", "gsl", prop_s, cap_bps, 0.0),
        ("Mid", "Dst", "gsl", prop_s, 1e10, 0.0),  # fast egress
    ]
    eng = ps.PacketEngine(seed=7)
    eng.sync_topology(nodes, edges, transit={"Mid"})
    eng.sync_flows({"Src": "Dst"}, flow_rate={"Src": arrival_rate})

    # Run long enough for steady state.
    t = 0.0
    dt = 0.2
    latencies = []
    for _ in range(500):  # 100 seconds
        t += dt
        eng.advance(t)
        snap = eng.snapshot(dt)
        s = snap["summary"]
        if s["avg_e2e_latency_ms"] > 0:
            latencies.append(s["avg_e2e_latency_ms"])

    measured_ms = np.mean(latencies) if latencies else 0
    # Expected includes 2 hops of propagation (2ms) + queueing at bottleneck.
    expected_ms = md1_sojourn_ms + 2 * prop_s * 1000
    error_pct = abs(measured_ms - expected_ms) / expected_ms * 100

    return {
        "rho": rho,
        "theory_ms": round(expected_ms, 3),
        "measured_ms": round(measured_ms, 3),
        "error_pct": round(error_pct, 2),
        "delivered": eng.total_delivered,
        "conserved": sum(eng.n_generated.values()) ==
                     eng.total_delivered + eng.total_dropped + eng.in_flight,
    }


def validate_per_hop(num_hops=6, prop_s=0.02):
    """Per-hop propagation accumulation: e2e latency == num_hops * prop_s.

    A linear chain Src -> H1 -> ... -> Hn -> Dst with huge link capacity and
    a trickle of traffic so queueing is negligible. The measured end-to-end
    latency should equal exactly ``num_hops * prop_s`` (plus nothing else),
    confirming the engine accumulates per-hop propagation correctly.
    """
    nodes = ["Src"] + ["H%d" % i for i in range(1, num_hops)] + ["Dst"]
    edges = []
    big_cap = 1e10
    for a, b in zip(nodes[:-1], nodes[1:]):
        edges.append((a, b, "isl", prop_s, big_cap, 0.0))
    transit = set(nodes[1:-1])

    eng = ps.PacketEngine(seed=11)
    eng.sync_topology(nodes, edges, transit=transit)
    eng.sync_flows({"Src": "Dst"}, flow_rate={"Src": 1.0})  # 1 pps trickle

    t = 0.0
    dt = 0.2
    latencies = []
    for _ in range(150):  # 30 seconds
        t += dt
        eng.advance(t)
        snap = eng.snapshot(dt)
        s = snap["summary"]
        if s["avg_e2e_latency_ms"] > 0:
            latencies.append(s["avg_e2e_latency_ms"])

    measured_ms = np.mean(latencies) if latencies else 0
    theory_ms = num_hops * prop_s * 1000
    error_pct = abs(measured_ms - theory_ms) / theory_ms * 100 if theory_ms else 0
    return {
        "hops": num_hops,
        "prop_per_hop_ms": round(prop_s * 1000, 3),
        "theory_ms": round(theory_ms, 3),
        "measured_ms": round(measured_ms, 3),
        "error_pct": round(error_pct, 2),
        "delivered": eng.total_delivered,
        "conserved": sum(eng.n_generated.values()) ==
                     eng.total_delivered + eng.total_dropped + eng.in_flight,
    }


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------

def plot_benchmark(results, output_path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 9, "figure.dpi": 150,
                         "savefig.bbox": "tight"})
    sats = [r["sats"] for r in results]
    tps = [r["ticks_per_sec"] for r in results]
    snap_kb = [r["snapshot_kb"] for r in results]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6.5, 2.8))
    ax1.loglog(sats, tps, "o-", color="C0", lw=1.3, markersize=6)
    ax1.set_xlabel("Constellation size (satellites)")
    ax1.set_ylabel("Ticks per second")
    ax1.set_title("(a) Simulation throughput")
    ax1.grid(True, alpha=0.3, which="both")

    ax2.semilogy(sats, snap_kb, "s-", color="C1", lw=1.3, markersize=6)
    ax2.set_xlabel("Constellation size (satellites)")
    ax2.set_ylabel("Snapshot size (KB)")
    ax2.set_title("(b) Frame size")
    ax2.grid(True, alpha=0.3, which="both")

    fig.tight_layout()
    fig.savefig(output_path)
    png = output_path.rsplit(".", 1)[0] + ".png"
    fig.savefig(png, dpi=150)
    print("Figure: %s (+ %s)" % (output_path, png))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Benchmark & validation (4.1)")
    parser.add_argument("--output-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "results", "benchmark"))
    parser.add_argument("--ticks", type=int, default=200)
    parser.add_argument("--skip-large", action="store_true",
                        help="Skip 1584/4032 scales for quick testing")
    args = parser.parse_args()

    output_dir = os.path.abspath(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)

    # --- Performance benchmark ---
    print("=== Performance Benchmark ===")
    scales = SCALES[:2] if args.skip_large else SCALES
    bench_results = []
    for total, planes, sats_per in scales:
        print("  Running %d sats (%dx%d)..." % (total, planes, sats_per), end=" ")
        r = bench_scale(planes, sats_per, ticks=args.ticks)
        bench_results.append(r)
        print("%.1f ticks/s  snap=%.1f KB  conserved=%s" %
              (r["ticks_per_sec"], r["snapshot_kb"], r["conserved"]))

    # --- Correctness: M/D/1 ---
    print("\n=== M/D/1 Validation ===")
    md1 = validate_md1()
    print("  rho=%.2f  theory=%.1f ms  measured=%.1f ms  error=%.2f%%  conserved=%s"
          % (md1["rho"], md1["theory_ms"], md1["measured_ms"],
             md1["error_pct"], md1["conserved"]))

    # --- Correctness: per-hop propagation ---
    print("\n=== Per-Hop Propagation Validation ===")
    ph = validate_per_hop()
    print("  hops=%d  theory=%.1f ms  measured=%.1f ms  error=%.2f%%  conserved=%s"
          % (ph["hops"], ph["theory_ms"], ph["measured_ms"],
             ph["error_pct"], ph["conserved"]))

    # --- Conservation summary ---
    print("\n=== Conservation (all scales) ===")
    all_conserved = (all(r["conserved"] for r in bench_results)
                     and md1["conserved"] and ph["conserved"])
    print("  ALL CONSERVED: %s" % all_conserved)

    # --- Save results ---
    results = {
        "benchmark": bench_results,
        "md1_validation": md1,
        "per_hop_validation": ph,
        "all_conserved": all_conserved,
    }
    json_path = os.path.join(output_dir, "benchmark_results.json")
    with open(json_path, "w") as f:
        json.dump(results, f, indent=2)
    print("\nResults: %s" % json_path)

    # --- Plot ---
    fig_path = os.path.join(output_dir, "..", "..", "docs", "figures",
                            "benchmark.pdf")
    fig_path = os.path.abspath(fig_path)
    os.makedirs(os.path.dirname(fig_path), exist_ok=True)
    plot_benchmark(bench_results, fig_path)

    print("\nDONE")


if __name__ == "__main__":
    main()
