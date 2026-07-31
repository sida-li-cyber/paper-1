"""Plot sweep results (Academic P0-3, task 2.4).

Generates paper-style curves: latency and loss vs traffic load, grouped by
algorithm, for each scale. Deterministic output (same data -> same bytes).

Usage:
    python tools/plot_results.py results/sweep_example
    python tools/plot_results.py results/sweep_example --output docs/figures/sweep.pdf
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# Fixed paper style (deterministic rendering).
plt.rcParams.update({
    "font.size": 9,
    "axes.labelsize": 10,
    "axes.titlesize": 10,
    "legend.fontsize": 8,
    "figure.dpi": 150,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.02,
    "lines.linewidth": 1.3,
    "lines.markersize": 5,
})

ALGO_STYLES = {
    "dijkstra": {"color": "C0", "marker": "o", "ls": "-", "label": "Dijkstra (SPF)"},
    "load_aware": {"color": "C1", "marker": "s", "ls": "--", "label": "Load-aware"},
    "random": {"color": "C2", "marker": "^", "ls": ":", "label": "Random"},
}


def load_results(results_dir):
    """Load all JSON result files into a list."""
    results = []
    for fname in sorted(os.listdir(results_dir)):
        if fname.endswith(".json"):
            with open(os.path.join(results_dir, fname)) as f:
                results.append(json.load(f))
    return results


def group_by(results):
    """Group results: scale -> algorithm -> rate -> [metrics over seeds]."""
    groups = {}
    for r in results:
        key = (r["scale"], r["algorithm"], r["rate_pps"])
        groups.setdefault(key, []).append(r)
    return groups


def mean_std(values):
    arr = np.array(values, dtype=float)
    return float(arr.mean()), float(arr.std()) if len(arr) > 1 else 0.0


def plot_sweep(results, output_path):
    """Generate a 2-column figure: latency vs load, loss vs load (per scale)."""
    scales = sorted(set(r["scale"] for r in results))
    algos = sorted(set(r["algorithm"] for r in results))
    groups = group_by(results)

    n_scales = len(scales)
    fig, axes = plt.subplots(n_scales, 2, figsize=(7.0, 2.5 * n_scales),
                             squeeze=False)

    for row, scale in enumerate(scales):
        rates = sorted(set(r["rate_pps"] for r in results if r["scale"] == scale))

        for algo in algos:
            style = ALGO_STYLES.get(algo, {"color": "C3", "marker": "x",
                                           "ls": "-", "label": algo})
            lat_mean, lat_std, loss_mean, loss_std = [], [], [], []
            valid_rates = []
            for rate in rates:
                rs = groups.get((scale, algo, rate), [])
                if not rs:
                    continue
                valid_rates.append(rate)
                lm, ls = mean_std([r["avg_latency_ms"] for r in rs])
                lat_mean.append(lm)
                lat_std.append(ls)
                lom, los = mean_std([r["loss_rate"] for r in rs])
                loss_mean.append(lom * 100)  # percent
                loss_std.append(los * 100)

            if not valid_rates:
                continue
            ax_lat = axes[row, 0]
            ax_loss = axes[row, 1]
            ax_lat.errorbar(valid_rates, lat_mean, yerr=lat_std,
                            color=style["color"], marker=style["marker"],
                            ls=style["ls"], label=style["label"], capsize=2)
            ax_loss.errorbar(valid_rates, loss_mean, yerr=loss_std,
                             color=style["color"], marker=style["marker"],
                             ls=style["ls"], label=style["label"], capsize=2)

        axes[row, 0].set_ylabel("Avg latency (ms)")
        axes[row, 0].set_title("Scale: %d sats" % scale)
        axes[row, 0].legend()
        axes[row, 0].grid(True, alpha=0.3)
        axes[row, 0].set_xscale("log")

        axes[row, 1].set_ylabel("Packet loss (%)")
        axes[row, 1].legend()
        axes[row, 1].grid(True, alpha=0.3)
        axes[row, 1].set_xscale("log")

    axes[-1, 0].set_xlabel("Traffic rate (pps)")
    axes[-1, 1].set_xlabel("Traffic rate (pps)")
    fig.tight_layout()
    fig.savefig(output_path)
    print("Figure saved: %s" % output_path)
    png_path = output_path.rsplit(".", 1)[0] + ".png"
    fig.savefig(png_path, dpi=150)
    print("PNG preview: %s" % png_path)


def main():
    parser = argparse.ArgumentParser(description="Plot sweep results (P0-3)")
    parser.add_argument("results_dir", help="Directory with sweep JSON results")
    parser.add_argument("--output", default=None,
                        help="Output figure path (default: docs/figures/sweep.pdf)")
    args = parser.parse_args()

    results_dir = os.path.abspath(args.results_dir)
    if args.output:
        output_path = os.path.abspath(args.output)
    else:
        output_path = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "docs", "figures", "sweep.pdf"))
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    results = load_results(results_dir)
    if not results:
        print("No results found in %s" % results_dir)
        sys.exit(1)
    print("Loaded %d results from %s" % (len(results), results_dir))
    plot_sweep(results, output_path)


if __name__ == "__main__":
    main()
