"""Sensitivity analysis + calibration/validation split for the Starlink
validation (Academic P0.5, stage 1, tasks 1.2-1.4).

Addresses the methodological gaps of a single point estimate:

  1.2  Constant sensitivity -- sweep the two calibration constants
       (UTIL_FRACTION for throughput, LATENCY_OVERHEAD_MS for latency)
       and report the response surface of the error metric. Shows how
       fragile / robust the headline number is to the calibrated knobs.
  1.3  Full error distribution -- report abs median / p10 / p90 / mean,
       within-X%% fractions and a CDF, not just a signed median.
  1.4  Calibration / validation split -- fit UTIL_FRACTION on a
       calibration subset (minimise abs median relative error), then
       report the held-out validation error. This is the honest number
       a reviewer expects: the model is not evaluated on the data it
       was tuned on.

The expensive geometry (best-elevation per timestamp) is computed once
and cached, so the sweeps are fast.

Usage:
    python tools/validation_sensitivity.py [--max-samples 0]
                                           [--cal-frac 0.5]
                                           [--json results.json]
                                           [--fig docs/figures/sensitivity.pdf]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__))))

import link_budget as lb
from starlink_validation import (
    BASE_CAP_BPS, ELEV_MASK_DEG, LIGHT_KM_S, SAT_ALT_KM,
    UTIL_FRACTION, compute_capacity_mbps, generate_walker_delta,
    load_iperf, load_ping, simulate_epoch,
)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def _geometry(constellation, epoch, timestamps, elev_mask):
    """Return (elevs, slant_km) per timestamp (None when not visible)."""
    elevs, _, _ = simulate_epoch(constellation, epoch, timestamps,
                                 elev_mask=elev_mask,
                                 capacity_model="physical")
    slants = [lb.slant_range_km(e, SAT_ALT_KM) if e is not None else None
              for e in elevs]
    return elevs, slants


def throughput_metric(elevs, meas, util_fraction, rain_mmh=0.0):
    """Abs median / p90 relative error + within-20%% for a util fraction."""
    errs = []
    for e, m in zip(elevs, meas):
        if e is None or m is None or m <= 1.0:
            continue
        s = compute_capacity_mbps(e, rain_mmh=rain_mmh,
                                  capacity_model="physical",
                                  util_fraction=util_fraction)
        errs.append(abs(s - m) / m)
    if not errs:
        return None
    errs = np.array(errs)
    return {
        "n": len(errs),
        "abs_median": float(np.median(errs)),
        "abs_p10": float(np.percentile(errs, 10)),
        "abs_p90": float(np.percentile(errs, 90)),
        "abs_mean": float(np.mean(errs)),
        "within_20": float(np.mean(errs <= 0.20)),
    }


def latency_metric(slants, meas, overhead_ms):
    """Abs median / p90 relative RTT error for a latency overhead."""
    errs = []
    for d, m in zip(slants, meas):
        if d is None or m is None or m <= 0:
            continue
        s = 2.0 * d / LIGHT_KM_S * 1000.0 + overhead_ms
        errs.append(abs(s - m) / m)
    if not errs:
        return None
    errs = np.array(errs)
    return {
        "n": len(errs),
        "abs_median": float(np.median(errs)),
        "abs_p90": float(np.percentile(errs, 90)),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "data", "starlink_measurements"))
    ap.add_argument("--max-samples", type=int, default=0)
    ap.add_argument("--cal-frac", type=float, default=0.5,
                    help="fraction of iperf samples used for calibration")
    ap.add_argument("--rain-mmh", type=float, default=0.0)
    ap.add_argument("--json", default=None)
    ap.add_argument("--fig", default=os.path.join(
        os.path.dirname(__file__), "..", "docs", "figures", "sensitivity.pdf"))
    args = ap.parse_args()

    data_dir = os.path.abspath(args.data_dir)
    pings = load_ping(os.path.join(data_dir, "ping.csv"))
    iperfs = load_iperf(os.path.join(data_dir, "iperf.csv"))
    if args.max_samples:
        pings = pings[:args.max_samples]
        iperfs = iperfs[:args.max_samples]

    constellation = generate_walker_delta()
    all_ts = [p[0] for p in pings] + [i[0] for i in iperfs]
    epoch = min(all_ts)

    # --- geometry (computed once) ---
    print("computing geometry for %d ping + %d iperf samples ..." %
          (len(pings), len(iperfs)))
    ping_elevs, ping_slants = _geometry(
        constellation, epoch, [p[0] for p in pings], ELEV_MASK_DEG)
    ip_elevs, _ = _geometry(
        constellation, epoch, [i[0] for i in iperfs], ELEV_MASK_DEG)
    meas_rtt = [p[1] for p in pings]
    meas_dl = [i[1] for i in iperfs]

    # === 1.2 throughput sensitivity: sweep UTIL_FRACTION ===
    util_grid = np.linspace(0.05, 0.50, 19)
    util_curve = []
    for u in util_grid:
        m = throughput_metric(ip_elevs, meas_dl, float(u), args.rain_mmh)
        if m:
            util_curve.append((float(u), m))
    print("\n=== Throughput sensitivity (UTIL_FRACTION sweep) ===")
    print("  util   abs_med  abs_p90  within20")
    for u, m in util_curve:
        print("  %.3f  %.4f   %.4f   %.3f" %
              (u, m["abs_median"], m["abs_p90"], m["within_20"]))

    # === 1.2 latency sensitivity: sweep LATENCY_OVERHEAD_MS ===
    oh_grid = np.linspace(0.0, 100.0, 21)
    oh_curve = []
    for oh in oh_grid:
        m = latency_metric(ping_slants, meas_rtt, float(oh))
        if m:
            oh_curve.append((float(oh), m))
    print("\n=== Latency sensitivity (LATENCY_OVERHEAD_MS sweep) ===")
    print("  overhead  abs_med  abs_p90")
    for oh, m in oh_curve:
        print("  %6.1f   %.4f   %.4f" % (oh, m["abs_median"], m["abs_p90"]))

    # === 1.4 calibration / validation split ===
    n_ip = len(iperfs)
    n_cal = int(n_ip * args.cal_frac)
    cal_elevs, cal_meas = ip_elevs[:n_cal], meas_dl[:n_cal]
    val_elevs, val_meas = ip_elevs[n_cal:], meas_dl[n_cal:]

    # fit UTIL_FRACTION on calibration subset (minimise abs median error).
    fit_grid = np.linspace(0.05, 0.60, 111)
    best_u, best_err = UTIL_FRACTION, 1e9
    cal_scan = []
    for u in fit_grid:
        m = throughput_metric(cal_elevs, cal_meas, float(u), args.rain_mmh)
        if m:
            cal_scan.append((float(u), m["abs_median"]))
            if m["abs_median"] < best_err:
                best_err, best_u = m["abs_median"], float(u)
    print("\n=== Calibration / validation split ===")
    print("  calibration samples: %d   validation samples: %d" %
          (len(cal_meas), len(val_meas)))
    print("  fitted UTIL_FRACTION = %.4f (cal abs median = %.4f)" %
          (best_u, best_err))

    cal_fit = throughput_metric(cal_elevs, cal_meas, best_u, args.rain_mmh)
    val_fit = throughput_metric(val_elevs, val_meas, best_u, args.rain_mmh)
    val_default = throughput_metric(val_elevs, val_meas, UTIL_FRACTION,
                                    args.rain_mmh)
    print("  [fitted u=%.3f]  cal abs_med=%.4f  val abs_med=%.4f  "
          "val p90=%.4f  val within20=%.3f" %
          (best_u, cal_fit["abs_median"], val_fit["abs_median"],
           val_fit["abs_p90"], val_fit["within_20"]))
    print("  [default u=%.3f] val abs_med=%.4f  val p90=%.4f  "
          "val within20=%.3f" %
          (UTIL_FRACTION, val_default["abs_median"],
           val_default["abs_p90"], val_default["within_20"]))

    results = {
        "n_ping": len(pings), "n_iperf": n_ip,
        "rain_mmh": args.rain_mmh, "cal_frac": args.cal_frac,
        "util_sensitivity": [{"util": u, **m} for u, m in util_curve],
        "overhead_sensitivity": [{"overhead_ms": oh, **m}
                                 for oh, m in oh_curve],
        "calibration_split": {
            "n_cal": len(cal_meas), "n_val": len(val_meas),
            "fitted_util_fraction": best_u,
            "cal_abs_median": cal_fit["abs_median"],
            "val_abs_median": val_fit["abs_median"],
            "val_abs_p90": val_fit["abs_p90"],
            "val_within_20": val_fit["within_20"],
            "val_default_util_abs_median": val_default["abs_median"],
        },
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, indent=2)
        print("\n  results written to %s" % args.json)

    # === figure: 3-panel sensitivity + split ===
    fig, axes = plt.subplots(1, 3, figsize=(10.5, 3.3))
    ax = axes[0]
    ax.plot([u for u, _ in util_curve],
            [m["abs_median"] for _, m in util_curve], "o-", lw=1.2, ms=3,
            label="abs median")
    ax.plot([u for u, _ in util_curve],
            [m["abs_p90"] for _, m in util_curve], "s--", lw=1.0, ms=3,
            label="abs p90")
    ax.axvline(best_u, color="r", ls=":", lw=1.0,
               label="fitted u=%.3f" % best_u)
    ax.axvline(UTIL_FRACTION, color="k", ls=":", lw=1.0,
               label="default u=%.2f" % UTIL_FRACTION)
    ax.set_xlabel("UTIL_FRACTION")
    ax.set_ylabel("Throughput relative error")
    ax.set_title("(a) Throughput sensitivity")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3)

    ax = axes[1]
    ax.plot([oh for oh, _ in oh_curve],
            [m["abs_median"] for _, m in oh_curve], "o-", lw=1.2, ms=3,
            label="abs median")
    ax.plot([oh for oh, _ in oh_curve],
            [m["abs_p90"] for _, m in oh_curve], "s--", lw=1.0, ms=3,
            label="abs p90")
    ax.set_xlabel("LATENCY_OVERHEAD_MS")
    ax.set_ylabel("RTT relative error")
    ax.set_title("(b) Latency sensitivity")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3)

    ax = axes[2]
    us = [u for u, _ in cal_scan]
    ax.plot(us, [e for _, e in cal_scan], "-", lw=1.2, color="steelblue",
            label="calibration")
    val_scan = []
    for u in fit_grid:
        m = throughput_metric(val_elevs, val_meas, float(u), args.rain_mmh)
        if m:
            val_scan.append((float(u), m["abs_median"]))
    ax.plot([u for u, _ in val_scan], [e for _, e in val_scan], "-",
            lw=1.2, color="darkorange", label="validation (held-out)")
    ax.axvline(best_u, color="r", ls=":", lw=1.0)
    ax.set_xlabel("UTIL_FRACTION")
    ax.set_ylabel("Abs median relative error")
    ax.set_title("(c) Cal/val split")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3)

    fig.tight_layout()
    out = os.path.abspath(args.fig)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fig.savefig(out)
    fig.savefig(out.rsplit(".", 1)[0] + ".png", dpi=150)
    print("\n  figure saved: %s" % out)
    print("DONE")


if __name__ == "__main__":
    main()
