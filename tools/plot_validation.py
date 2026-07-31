"""Generate paper-quality validation plots (Academic P0-2, task 3.6).

Produces a 4-panel figure comparing simulation vs Starlink-on-the-Road
measurements: (a) latency CDF, (b) throughput scatter, (c) relative error
histogram, (d) rain degradation curve.

Usage:
    python tools/plot_validation.py [--output docs/figures/validation.pdf]
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__))))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

import link_budget as lb
from starlink_validation import (
    ELEV_MASK_DEG, LATENCY_OVERHEAD_MS, SAT_ALT_KM, UTIL_FRACTION,
    compute_capacity_mbps, generate_walker_delta, load_iperf, load_ping,
    simulate_epoch,
)

# Paper style.
plt.rcParams.update({
    "font.size": 9,
    "axes.labelsize": 10,
    "axes.titlesize": 10,
    "legend.fontsize": 8,
    "figure.dpi": 150,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.02,
})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "data", "starlink_measurements"))
    parser.add_argument("--output", default=os.path.join(
        os.path.dirname(__file__), "..", "docs", "figures", "validation.pdf"))
    parser.add_argument("--max-samples", type=int, default=0)
    args = parser.parse_args()

    data_dir = os.path.abspath(args.data_dir)
    out_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    # Load data.
    pings = load_ping(os.path.join(data_dir, "ping.csv"))
    iperfs = load_iperf(os.path.join(data_dir, "iperf.csv"))
    if args.max_samples:
        pings = pings[:args.max_samples]
        iperfs = iperfs[:args.max_samples]

    constellation = generate_walker_delta()
    all_ts = [p[0] for p in pings] + [i[0] for i in iperfs]
    epoch = min(all_ts)

    # Simulate latency.
    ping_ts = [p[0] for p in pings]
    meas_rtt = np.array([p[1] for p in pings])
    _, sim_rtt_list, _ = simulate_epoch(constellation, epoch, ping_ts)
    sim_rtt = np.array([s if s is not None else np.nan for s in sim_rtt_list])

    # Simulate throughput.
    iperf_ts = [i[0] for i in iperfs]
    meas_dl = np.array([i[1] for i in iperfs])
    elevs_list, _, sim_cap_list = simulate_epoch(constellation, epoch, iperf_ts)
    sim_cap = np.array([s if s is not None else np.nan for s in sim_cap_list])
    elevs = np.array([e if e is not None else np.nan for e in elevs_list])

    # Valid mask.
    lat_ok = ~np.isnan(sim_rtt)
    thr_ok = ~np.isnan(sim_cap) & (meas_dl > 1.0)

    # --- Figure ---
    fig, axes = plt.subplots(2, 2, figsize=(7.0, 5.5))

    # (a) Latency CDF.
    ax = axes[0, 0]
    m_sorted = np.sort(meas_rtt[lat_ok])
    s_sorted = np.sort(sim_rtt[lat_ok])
    cdf = np.linspace(0, 1, len(m_sorted))
    ax.plot(m_sorted, cdf, "b-", lw=1.2, label="Measured RTT")
    cdf_s = np.linspace(0, 1, len(s_sorted))
    ax.plot(s_sorted, cdf_s, "r--", lw=1.2, label="Simulated")
    ax.set_xlabel("Latency (ms)")
    ax.set_ylabel("CDF")
    ax.set_title("(a) Latency CDF")
    ax.legend(loc="lower right")
    ax.set_xlim(30, 120)
    ax.grid(True, alpha=0.3)

    # (b) Throughput scatter.
    ax = axes[0, 1]
    m_t = meas_dl[thr_ok]
    s_t = sim_cap[thr_ok]
    ax.scatter(m_t, s_t, s=2, alpha=0.15, c="steelblue", rasterized=True)
    lim = [0, max(m_t.max(), s_t.max()) * 1.05]
    ax.plot(lim, lim, "k--", lw=0.8, label="y = x")
    ax.set_xlabel("Measured DL (Mbps)")
    ax.set_ylabel("Simulated capacity (Mbps)")
    ax.set_title("(b) Throughput: sim vs measured")
    ax.legend(loc="upper left")
    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.grid(True, alpha=0.3)

    # (c) Relative error histogram.
    ax = axes[1, 0]
    rel_err = (s_t - m_t) / m_t * 100.0  # percent
    rel_err_clip = rel_err[np.abs(rel_err) < 200]  # clip extreme outliers
    ax.hist(rel_err_clip, bins=60, color="steelblue", edgecolor="none",
            alpha=0.8, density=True)
    ax.axvline(0, color="k", lw=0.8, ls="--")
    ax.axvline(np.median(rel_err), color="r", lw=1.0,
               label="median = %.1f%%" % np.median(rel_err))
    ax.set_xlabel("Relative error (%)")
    ax.set_ylabel("Density")
    ax.set_title("(c) Throughput relative error")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # (d) Rain degradation curve.
    ax = axes[1, 1]
    elev_range = np.linspace(25, 90, 50)
    for rain, ls in [(0, "-"), (5, "--"), (15, "-."), (30, ":")]:
        caps = [compute_capacity_mbps(float(e), rain_mmh=rain,
                                      capacity_model="physical",
                                      util_fraction=UTIL_FRACTION)
                for e in elev_range]
        ax.plot(elev_range, caps, ls, lw=1.2, label="%d mm/h" % rain)
    ax.set_xlabel("Elevation (deg)")
    ax.set_ylabel("Capacity (Mbps)")
    ax.set_title("(d) Physical link-budget rain degradation")
    ax.legend(title="Rain rate")
    ax.grid(True, alpha=0.3)
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))

    fig.suptitle("Starlink Validation: Simulation vs Measurement\n"
                 "(Starlink-on-the-Road, Osnabr\\\"uck DE, Jan--Mar 2024)",
                 fontsize=9, y=1.01)
    fig.tight_layout()
    fig.savefig(out_path)
    print("Figure saved: %s" % out_path)

    # Also save PNG for quick preview.
    png_path = out_path.rsplit(".", 1)[0] + ".png"
    fig.savefig(png_path, dpi=150)
    print("PNG preview: %s" % png_path)


if __name__ == "__main__":
    main()
