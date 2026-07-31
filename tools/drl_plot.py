"""Aggregate + plot DRL routing experiment results (Academic P0.5-4).

Reads a results JSON produced by ``tools/drl_agents.py`` (a list of per-run
records) and turns it into:

  * a console comparison table (mean +/- 95% CI across seeds), and
  * a two-panel figure (end-to-end latency, packet loss) comparing the
    Dijkstra baseline against the DQN / PPO learners as a function of load.

The figure is the paper-ready artefact for the DRL-maturation stage: curves
carry confidence intervals so the "RL beats shortest-path under congestion"
claim is backed by proper statistics rather than a single seed.

Usage:
    python tools/drl_plot.py [--json results/drl/stage4.json]
                             [--scale 8]
                             [--out docs/figures/drl_comparison.pdf]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def std(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def ci95(xs):
    """Half-width of the 95% CI (normal approx, t~2 for small n)."""
    if len(xs) < 2:
        return 0.0
    # t_{0.975} ~ 2.0 for the small seed counts used here.
    return 2.0 * std(xs) / math.sqrt(len(xs))


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def aggregate(records, scale_filter=None):
    """Group records by (algo, scale, rate) -> {metric: (mean, ci, n)}."""
    groups = {}
    for r in records:
        if "error" in r:
            continue
        if scale_filter is not None and r.get("scale") != scale_filter:
            continue
        key = (r["algo"], r["scale"], r["rate_pps"])
        groups.setdefault(key, []).append(r)

    out = {}
    for key, runs in groups.items():
        lat = [x["eval_latency_ms"] for x in runs]
        loss = [x["eval_loss_ratio"] * 100.0 for x in runs]
        rew = [x["eval_reward_mean"] for x in runs]
        out[key] = {
            "n": len(runs),
            "lat": (mean(lat), ci95(lat)),
            "loss": (mean(loss), ci95(loss)),
            "reward": (mean(rew), ci95(rew)),
        }
    return out


def print_table(agg):
    """Pretty-print the aggregated comparison table."""
    rates = sorted({k[2] for k in agg})
    scales = sorted({k[1] for k in agg})
    algos = ["dijkstra", "dqn", "ppo"]
    for scale in scales:
        print("\n=== scale = %d sats ===" % scale)
        print("%-10s %-18s %-18s" % ("algo", "latency ms (95%CI)",
                                     "loss %% (95%CI)"))
        for rate in rates:
            print("  -- rate = %d pps --" % rate)
            for algo in algos:
                v = agg.get((algo, scale, rate))
                if not v:
                    continue
                lm, lc = v["lat"]
                pm, pc = v["loss"]
                print("  %-8s %6.1f +/- %5.1f   %5.1f +/- %4.1f  (n=%d)"
                      % (algo, lm, lc, pm, pc, v["n"]))


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------

def make_plot(agg, out_path, scale):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rates = sorted({k[2] for k in agg if k[1] == scale})
    algos = ["dijkstra", "dqn", "ppo"]
    labels = {"dijkstra": "Dijkstra (SP)", "dqn": "DQN", "ppo": "PPO"}
    colors = {"dijkstra": "#888888", "dqn": "#1f77b4", "ppo": "#d62728"}
    markers = {"dijkstra": "s", "dqn": "o", "ppo": "^"}

    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    metrics = [("lat", "End-to-end latency (ms)", axes[0]),
               ("loss", "Packet loss (%)", axes[1])]

    for metric, ylabel, ax in metrics:
        for algo in algos:
            xs, ys, errs = [], [], []
            for rate in rates:
                v = agg.get((algo, scale, rate))
                if not v:
                    continue
                m, c = v[metric]
                xs.append(rate)
                ys.append(m)
                errs.append(c)
            if not xs:
                continue
            ax.errorbar(xs, ys, yerr=errs, label=labels[algo],
                        color=colors[algo], marker=markers[algo],
                        markersize=6, capsize=3, linewidth=1.6)
        ax.set_xlabel("Offered load (pps)")
        ax.set_ylabel(ylabel)
        ax.grid(True, alpha=0.3)
        ax.legend()
        ax.set_title("scale = %d satellites" % scale)

    fig.suptitle("DRL routing vs shortest-path baseline (mean +/- 95% CI)",
                 fontsize=11)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    fig.savefig(out_path, dpi=150)
    print("\nfigure -> %s" % out_path)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    here = os.path.dirname(__file__)
    parser = argparse.ArgumentParser(description="Plot DRL results (P0.5-4)")
    parser.add_argument("--json", default=os.path.join(
        here, "..", "results", "drl", "stage4.json"))
    parser.add_argument("--scale", type=int, default=None,
                        help="Plot only this scale (default: smallest present)")
    parser.add_argument("--out", default=os.path.join(
        here, "..", "docs", "figures", "drl_comparison.pdf"))
    args = parser.parse_args()

    with open(args.json) as f:
        records = json.load(f)

    agg = aggregate(records, scale_filter=args.scale)
    if not agg:
        print("No usable records in %s" % args.json)
        sys.exit(1)

    print_table(agg)

    scale = args.scale if args.scale is not None else min(k[1] for k in agg)
    make_plot(agg, args.out, scale)


if __name__ == "__main__":
    main()
