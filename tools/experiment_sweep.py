"""Experiment sweep runner (Academic P0-3, tasks 2.1-2.3).

Runs a matrix of experiments (scale x load x algorithm x seed) using the
SatNetRoutingEnv, collects metrics, and writes per-combination JSON results.
Supports resume (skips existing results) and isolates failures.

Usage:
    python tools/experiment_sweep.py tools/sweep_example.yaml
    python tools/experiment_sweep.py tools/sweep_example.yaml --output-dir results/sweep1
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
import traceback

import yaml

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import numpy as np
import rl_env as re
import rl_routing as rr


# ---------------------------------------------------------------------------
# 2.1  Config schema & validation
# ---------------------------------------------------------------------------

REQUIRED_KEYS = {"scales", "rates_pps", "algorithms", "seeds"}
VALID_ALGORITHMS = {"dijkstra", "load_aware", "random"}


def load_config(path):
    """Load and validate a sweep YAML config."""
    with open(path) as f:
        cfg = yaml.safe_load(f)
    if not isinstance(cfg, dict):
        raise ValueError("config must be a YAML mapping")
    missing = REQUIRED_KEYS - set(cfg.keys())
    if missing:
        raise ValueError("missing required keys: %s" % sorted(missing))
    # Type / value checks.
    for key in ("scales", "rates_pps", "seeds"):
        if not isinstance(cfg[key], list) or not cfg[key]:
            raise ValueError("'%s' must be a non-empty list" % key)
    for s in cfg["scales"]:
        if not isinstance(s, int) or s < 4:
            raise ValueError("scale must be int >= 4, got %r" % s)
    for r in cfg["rates_pps"]:
        if not (isinstance(r, (int, float)) and r > 0):
            raise ValueError("rate must be positive number, got %r" % r)
    for a in cfg["algorithms"]:
        if a not in VALID_ALGORITHMS:
            raise ValueError("unknown algorithm '%s' (valid: %s)"
                             % (a, sorted(VALID_ALGORITHMS)))
    for s in cfg["seeds"]:
        if not isinstance(s, int):
            raise ValueError("seed must be int, got %r" % s)
    # Optional params with defaults.
    cfg.setdefault("dt", 0.2)
    cfg.setdefault("episode_steps", 100)
    cfg.setdefault("beta", 0.2)
    return cfg


def combinations(cfg):
    """Yield all (scale, rate, algorithm, seed) tuples."""
    return list(itertools.product(
        cfg["scales"], cfg["rates_pps"], cfg["algorithms"], cfg["seeds"]))


def combo_id(scale, rate, algo, seed):
    """Deterministic filename-safe identifier for one combination."""
    return "n%d_r%g_%s_s%d" % (scale, rate, algo, seed)


# ---------------------------------------------------------------------------
# 2.2  Single-combination runner
# ---------------------------------------------------------------------------

def run_one(scale, rate, algo, seed, cfg):
    """Run one experiment; return a metrics dict."""
    scenario = re.make_ring_scenario(num_sats=scale, rate_pps=rate, seed=seed)
    env = re.SatNetRoutingEnv(scenario, seed=seed,
                              dt=cfg["dt"], episode_steps=cfg["episode_steps"])
    obs, info = env.reset()
    eng = env.engine

    # Configure routing algorithm.
    if algo == "dijkstra":
        eng.routing_policy = None  # engine's built-in reverse-Dijkstra
    elif algo == "load_aware":
        eng.routing_policy = rr.LoadAwarePolicy(
            eng, beta=cfg["beta"], recompute_interval=1.0)
    elif algo == "random":
        pass  # keep env.policy (TablePolicy) driven by random actions

    rng = np.random.default_rng(seed)
    nvec = env.action_nvec
    t0 = time.perf_counter()

    # Collect windowed metrics across the episode.
    latencies, jitters, throughputs = [], [], []
    terminated = False
    steps = 0
    while not terminated:
        if algo == "random":
            action = (rng.random(len(nvec)) * nvec).astype(np.int64)
        else:
            action = np.zeros(len(nvec), dtype=np.int64)  # defer to policy
        obs, reward, terminated, truncated, info = env.step(action)
        steps += 1
        # Read windowed metrics from global_features (denormalize via obs_builder).
        gf = obs["global_features"]
        latencies.append(float(gf[3]) * env.obs_builder.max_latency_ms)
        throughputs.append(float(gf[4]) * env.obs_builder.max_throughput_bps / 1e6)

    elapsed = time.perf_counter() - t0

    # Final cumulative summary from engine.
    delivered = eng.total_delivered
    dropped = eng.total_dropped
    in_flight = eng.in_flight
    generated = sum(eng.n_generated.values())
    loss_rate = dropped / max(1, delivered + dropped + in_flight)

    return {
        "combo_id": combo_id(scale, rate, algo, seed),
        "scale": scale,
        "rate_pps": rate,
        "algorithm": algo,
        "seed": seed,
        "steps": steps,
        "elapsed_s": round(elapsed, 3),
        "steps_per_sec": round(steps / elapsed, 1) if elapsed > 0 else 0,
        "generated": generated,
        "delivered": delivered,
        "dropped": dropped,
        "in_flight": in_flight,
        "loss_rate": round(loss_rate, 6),
        "avg_latency_ms": round(float(np.mean(latencies)), 3) if latencies else 0,
        "p90_latency_ms": round(float(np.percentile(latencies, 90)), 3) if latencies else 0,
        "avg_throughput_mbps": round(float(np.mean(throughputs)), 3) if throughputs else 0,
        "conserved": generated == delivered + dropped + in_flight,
    }


# ---------------------------------------------------------------------------
# 2.2  Batch runner with resume
# ---------------------------------------------------------------------------

def run_sweep(cfg, output_dir):
    """Run all combinations, writing one JSON per combo. Resumable."""
    os.makedirs(output_dir, exist_ok=True)
    combos = combinations(cfg)
    total = len(combos)
    done = 0
    skipped = 0
    failed = 0

    print("Sweep: %d combinations -> %s" % (total, output_dir))
    for i, (scale, rate, algo, seed) in enumerate(combos, 1):
        cid = combo_id(scale, rate, algo, seed)
        out_path = os.path.join(output_dir, cid + ".json")
        if os.path.exists(out_path):
            skipped += 1
            continue
        try:
            result = run_one(scale, rate, algo, seed, cfg)
            with open(out_path, "w") as f:
                json.dump(result, f, indent=2)
            done += 1
            print("  [%d/%d] %s  lat=%.1f ms  loss=%.4f  %.0f steps/s"
                  % (i, total, cid, result["avg_latency_ms"],
                     result["loss_rate"], result["steps_per_sec"]))
        except Exception as e:
            failed += 1
            err_path = os.path.join(output_dir, cid + ".error")
            with open(err_path, "w") as f:
                f.write(traceback.format_exc())
            print("  [%d/%d] %s  FAILED: %s" % (i, total, cid, e))

    print("\nDone: %d new, %d skipped (resume), %d failed, %d total"
          % (done, skipped, failed, total))
    return done, skipped, failed


# ---------------------------------------------------------------------------
# 2.3  Metrics aggregation
# ---------------------------------------------------------------------------

def aggregate(output_dir):
    """Load all result JSONs and produce an aggregated summary CSV + dict."""
    results = []
    for fname in sorted(os.listdir(output_dir)):
        if fname.endswith(".json"):
            with open(os.path.join(output_dir, fname)) as f:
                results.append(json.load(f))
    if not results:
        print("No results found in %s" % output_dir)
        return []

    # Write CSV.
    csv_path = os.path.join(output_dir, "aggregate.csv")
    keys = ["combo_id", "scale", "rate_pps", "algorithm", "seed",
            "avg_latency_ms", "p90_latency_ms", "loss_rate",
            "avg_throughput_mbps", "delivered", "dropped",
            "steps_per_sec", "conserved"]
    with open(csv_path, "w", newline="") as f:
        f.write(",".join(keys) + "\n")
        for r in results:
            f.write(",".join(str(r.get(k, "")) for k in keys) + "\n")
    print("Aggregate CSV: %s (%d rows)" % (csv_path, len(results)))

    # Group summary (mean over seeds).
    groups = {}
    for r in results:
        key = (r["scale"], r["rate_pps"], r["algorithm"])
        groups.setdefault(key, []).append(r)
    print("\n%-8s %-10s %-12s %-8s %-8s %-10s %-8s" %
          ("scale", "rate_pps", "algorithm", "lat_ms", "p90_ms", "loss", "thr_Mbps"))
    for (scale, rate, algo), rs in sorted(groups.items()):
        lat = np.mean([r["avg_latency_ms"] for r in rs])
        p90 = np.mean([r["p90_latency_ms"] for r in rs])
        loss = np.mean([r["loss_rate"] for r in rs])
        thr = np.mean([r["avg_throughput_mbps"] for r in rs])
        print("%-8d %-10g %-12s %-8.1f %-8.1f %-10.5f %-8.1f" %
              (scale, rate, algo, lat, p90, loss, thr))
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Experiment sweep (P0-3)")
    parser.add_argument("config", help="Sweep YAML config file")
    parser.add_argument("--output-dir", default=None,
                        help="Results directory (default: results/<config stem>)")
    parser.add_argument("--aggregate-only", action="store_true",
                        help="Skip running; only aggregate existing results")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.output_dir:
        output_dir = args.output_dir
    else:
        stem = os.path.splitext(os.path.basename(args.config))[0]
        output_dir = os.path.join(os.path.dirname(__file__), "..", "results", stem)
    output_dir = os.path.abspath(output_dir)

    if not args.aggregate_only:
        run_sweep(cfg, output_dir)
    aggregate(output_dir)


if __name__ == "__main__":
    main()
