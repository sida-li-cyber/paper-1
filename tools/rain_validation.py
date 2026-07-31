"""Rain validation: clear vs rain split analysis (P0.5 Stage 3).

Aligns DWD (Deutscher Wetterdienst) 10-minute precipitation observations
from station 03987 (Osnabrück) to each ping/iperf measurement timestamp,
then runs the link-budget validation separately for clear-sky and rain
samples. Compares measured throughput degradation under rain with the
simulated ITU-R P.838 rain attenuation.

Usage:
    python tools/rain_validation.py [--geometry synthetic|real]
                                    [--tle-file <path>]
                                    [--plot docs/figures/rain_validation.pdf]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone

# Ensure satviz modules are importable.
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__))))

import link_budget as lb
from starlink_validation import (
    GS_LAT_DEG, GS_LON_DEG, GS_ALT_M, SAT_ALT_KM, ELEV_MASK_DEG,
    LATENCY_OVERHEAD_MS, UTIL_FRACTION, LIGHT_KM_S, CET,
    generate_walker_delta, load_ping, load_iperf,
    simulate_epoch, simulate_epoch_real,
    throughput_errors, latency_errors,
)

# ---------------------------------------------------------------------------
# DWD precipitation loading
# ---------------------------------------------------------------------------

DWD_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "tle_archive",
                        "produkt_zehn_min_rr_20200101_20251231_03987.txt")


def load_dwd_precip(path=None):
    """Load DWD 10-min precipitation data -> dict[datetime_utc] = rain_mmh.

    RWS_10 is mm per 10 minutes; convert to mm/h by *6.
    Timestamps in DWD are local (CET/CEST); convert to UTC.
    """
    if path is None:
        path = DWD_FILE
    precip = {}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        header = f.readline()  # skip header
        for line in f:
            parts = line.strip().split(";")
            if len(parts) < 6:
                continue
            try:
                ts_str = parts[1].strip()
                # Format: YYYYMMDDHHmm
                dt_local = datetime.strptime(ts_str, "%Y%m%d%H%M")
                # DWD timestamps are in UTC (MESS_DATUM is UTC since 2005).
                dt_utc = dt_local.replace(tzinfo=timezone.utc)
                rws_10 = float(parts[4].strip())  # mm per 10 min
                rain_mmh = rws_10 * 6.0           # convert to mm/h
                precip[dt_utc] = rain_mmh
            except (ValueError, IndexError):
                continue
    return precip


def align_rain(timestamps_utc, precip_data):
    """For each timestamp, find the nearest DWD observation (within 10 min).

    Returns list of rain_mmh values (0.0 if no rain or no observation).
    """
    # Sort DWD timestamps for binary search.
    sorted_ts = sorted(precip_data.keys())
    if not sorted_ts:
        return [0.0] * len(timestamps_utc)

    import bisect
    result = []
    for ts in timestamps_utc:
        # Find nearest DWD observation.
        idx = bisect.bisect_left(sorted_ts, ts)
        best_rain = 0.0
        best_dt = timedelta(minutes=11)  # max acceptable gap
        for candidate_idx in (idx - 1, idx):
            if 0 <= candidate_idx < len(sorted_ts):
                dt = abs(sorted_ts[candidate_idx] - ts)
                if dt < best_dt:
                    best_dt = dt
                    best_rain = precip_data[sorted_ts[candidate_idx]]
        result.append(best_rain)
    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Rain validation: clear vs rain split (P0.5 Stage 3)")
    parser.add_argument("--data-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "data", "starlink_measurements"))
    parser.add_argument("--dwd-file", default=DWD_FILE,
                        help="DWD precipitation file")
    parser.add_argument("--geometry", choices=["synthetic", "real"],
                        default="synthetic")
    parser.add_argument("--tle-file", default=None)
    parser.add_argument("--elev-mask", type=float, default=ELEV_MASK_DEG)
    parser.add_argument("--util-fraction", type=float, default=UTIL_FRACTION)
    parser.add_argument("--plot", default=None,
                        help="Output plot path (PDF)")
    parser.add_argument("--json", default=None,
                        help="Output results JSON")
    args = parser.parse_args()

    data_dir = os.path.abspath(args.data_dir)
    print("Rain Validation (P0.5 Stage 3)")
    print("  data dir : %s" % data_dir)
    print("  dwd file : %s" % os.path.abspath(args.dwd_file))
    print("  geometry : %s" % args.geometry)
    print()

    # Load measurements.
    pings = load_ping(os.path.join(data_dir, "ping.csv"))
    iperfs = load_iperf(os.path.join(data_dir, "iperf.csv"))
    print("  ping samples : %d" % len(pings))
    print("  iperf samples: %d" % len(iperfs))

    # Load DWD precipitation.
    precip = load_dwd_precip(args.dwd_file)
    print("  dwd records  : %d" % len(precip))

    # Align rain to each measurement.
    ping_ts = [p[0] for p in pings]
    iperf_ts = [i[0] for i in iperfs]
    ping_rain = align_rain(ping_ts, precip)
    iperf_rain = align_rain(iperf_ts, precip)

    # Statistics.
    ping_rainy = sum(1 for r in ping_rain if r > 0)
    iperf_rainy = sum(1 for r in iperf_rain if r > 0)
    print("  ping rainy   : %d / %d (%.1f%%)" %
          (ping_rainy, len(pings), 100 * ping_rainy / max(1, len(pings))))
    print("  iperf rainy  : %d / %d (%.1f%%)" %
          (iperf_rainy, len(iperfs), 100 * iperf_rainy / max(1, len(iperfs))))
    if iperf_rainy > 0:
        rain_vals = [r for r in iperf_rain if r > 0]
        print("  rain rate    : median %.1f, p90 %.1f, max %.1f mm/h" %
              (sorted(rain_vals)[len(rain_vals)//2],
               sorted(rain_vals)[int(len(rain_vals)*0.9)],
               max(rain_vals)))
    print()

    # --- Prepare simulation ---
    all_ts = ping_ts + iperf_ts
    epoch = min(all_ts)
    constellation = None
    real_prov = None
    if args.geometry == "synthetic":
        constellation = generate_walker_delta()
    else:
        from real_geometry import RealGeometryProvider
        tle_file = os.path.abspath(args.tle_file) if args.tle_file else None
        if not tle_file:
            parser.error("--tle-file required for --geometry real")
        real_prov = RealGeometryProvider(
            tle_file, GS_LAT_DEG, GS_LON_DEG, GS_ALT_M / 1000.0,
            elev_mask_deg=args.elev_mask)

    def run_sim(timestamps, rain_rates):
        """Run simulation with per-sample rain rate."""
        # For the synthetic path, simulate_epoch uses a single rain_mmh.
        # We need per-sample rain, so we run with rain=0 to get geometry,
        # then recompute capacity per-sample with the actual rain rate.
        if args.geometry == "real":
            elevs, rtts_clear, caps_clear = simulate_epoch_real(
                args.tle_file, timestamps,
                rain_mmh=0.0, elev_mask=args.elev_mask,
                capacity_model="physical",
                util_fraction=args.util_fraction,
                provider=real_prov)
        else:
            elevs, rtts_clear, caps_clear = simulate_epoch(
                constellation, epoch, timestamps,
                rain_mmh=0.0, elev_mask=args.elev_mask,
                capacity_model="physical",
                util_fraction=args.util_fraction)

        # Recompute capacity with per-sample rain.
        from starlink_validation import compute_capacity_mbps
        caps = []
        for i in range(len(timestamps)):
            if elevs[i] is None:
                caps.append(None)
            else:
                caps.append(compute_capacity_mbps(
                    elevs[i], rain_mmh=rain_rates[i],
                    capacity_model="physical",
                    util_fraction=args.util_fraction))
        return elevs, rtts_clear, caps

    # --- Split into clear / rain groups ---
    # Iperf throughput analysis (primary metric).
    print("=== Throughput: Clear vs Rain ===")
    meas_dl = [i[1] for i in iperfs]
    elevs_all, _, caps_all = run_sim(iperf_ts, iperf_rain)

    # Split indices.
    clear_idx = [i for i in range(len(iperfs)) if iperf_rain[i] == 0.0]
    rain_idx = [i for i in range(len(iperfs)) if iperf_rain[i] > 0.0]

    def metrics_for_group(indices, label):
        m = [meas_dl[i] for i in indices]
        s = [caps_all[i] for i in indices]
        valid = [(mm, ss) for mm, ss in zip(m, s)
                 if mm is not None and ss is not None and mm > 1.0]
        if not valid:
            print("  [%s] no valid samples" % label)
            return {}
        mm_arr = [v[0] for v in valid]
        ss_arr = [v[1] for v in valid]
        metrics = throughput_errors(mm_arr, ss_arr)
        print("  [%s] n=%d" % (label, len(valid)))
        print("    measured median : %.1f Mbps" % metrics.get("measured_median_mbps", 0))
        print("    sim median      : %.1f Mbps" % metrics.get("sim_median_mbps", 0))
        print("    abs err median  : %.1f%%" % (metrics.get("abs_rel_error_median", 0) * 100))
        print("    within-20%%      : %.1f%%" % (metrics.get("within_20pct_frac", 0) * 100))
        print("    signed median   : %+.1f%%" % (metrics.get("rel_error_median", 0) * 100))
        return metrics

    clear_metrics = metrics_for_group(clear_idx, "CLEAR")
    rain_metrics = metrics_for_group(rain_idx, "RAIN")

    # Measured throughput degradation under rain.
    if clear_idx and rain_idx:
        clear_meas = sorted(meas_dl[i] for i in clear_idx if meas_dl[i] and meas_dl[i] > 1)
        rain_meas = sorted(meas_dl[i] for i in rain_idx if meas_dl[i] and meas_dl[i] > 1)
        if clear_meas and rain_meas:
            clear_med = clear_meas[len(clear_meas)//2]
            rain_med = rain_meas[len(rain_meas)//2]
            degradation = (rain_med - clear_med) / clear_med * 100
            print()
            print("  measured rain degradation: %.1f%% (clear %.1f -> rain %.1f Mbps)" %
                  (degradation, clear_med, rain_med))

            # Simulated degradation.
            clear_sim = sorted(caps_all[i] for i in clear_idx
                              if caps_all[i] is not None)
            rain_sim = sorted(caps_all[i] for i in rain_idx
                             if caps_all[i] is not None)
            if clear_sim and rain_sim:
                cs_med = clear_sim[len(clear_sim)//2]
                rs_med = rain_sim[len(rain_sim)//2]
                sim_degradation = (rs_med - cs_med) / cs_med * 100
                print("  simulated rain degradation: %.1f%% (clear %.1f -> rain %.1f Mbps)" %
                      (sim_degradation, cs_med, rs_med))

    # --- Latency split (secondary) ---
    print()
    print("=== Latency: Clear vs Rain ===")
    meas_rtt = [p[1] for p in pings]
    _, sim_rtt_all, _ = run_sim(ping_ts, ping_rain)
    clear_ping = [i for i in range(len(pings)) if ping_rain[i] == 0.0]
    rain_ping = [i for i in range(len(pings)) if ping_rain[i] > 0.0]

    for indices, label in [(clear_ping, "CLEAR"), (rain_ping, "RAIN")]:
        m = [meas_rtt[i] for i in indices]
        s = [sim_rtt_all[i] for i in indices]
        lat = latency_errors(m, s)
        if lat:
            print("  [%s] n=%d, diff_median=%.1f ms, ratio_median=%.3f" %
                  (label, lat["n"], lat["diff_median_ms"], lat["ratio_median"]))

    # --- Results ---
    results = {
        "stage": "P0.5-3 rain validation",
        "dwd_station": "03987 Osnabrueck",
        "geometry": args.geometry,
        "iperf_clear_n": len(clear_idx),
        "iperf_rain_n": len(rain_idx),
        "clear_throughput": clear_metrics,
        "rain_throughput": rain_metrics,
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, indent=2)
        print("\n  results -> %s" % args.json)

    # --- Plot ---
    if args.plot:
        _make_plot(iperf_rain, meas_dl, caps_all, args.plot)

    print("\nDONE")


def _make_plot(rain_rates, meas_dl, sim_caps, output_path):
    """Generate rain validation figure: throughput vs rain rate scatter."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    fig, axes = plt.subplots(1, 2, figsize=(12, 5))

    # Panel (a): measured throughput vs rain rate.
    rain_arr = np.array(rain_rates)
    meas_arr = np.array([m if m and m > 1 else np.nan for m in meas_dl])
    sim_arr = np.array([s if s is not None else np.nan for s in sim_caps])

    ax = axes[0]
    valid = ~np.isnan(meas_arr) & (rain_arr >= 0)
    ax.scatter(rain_arr[valid], meas_arr[valid], s=3, alpha=0.3, c="steelblue",
               label="measured")
    ax.scatter(rain_arr[valid], sim_arr[valid], s=3, alpha=0.3, c="darkorange",
               label="simulated")
    ax.set_xlabel("Rain rate (mm/h)")
    ax.set_ylabel("Throughput (Mbps)")
    ax.set_title("(a) Throughput vs Rain Rate")
    ax.legend(markerscale=4)
    ax.set_xlim(-0.5, max(rain_arr[valid].max() + 1, 10))
    ax.set_ylim(0, None)

    # Panel (b): relative error vs rain rate.
    ax = axes[1]
    rel_err = np.where(meas_arr > 1, (sim_arr - meas_arr) / meas_arr, np.nan)
    valid2 = ~np.isnan(rel_err) & (rain_arr >= 0)
    ax.scatter(rain_arr[valid2], rel_err[valid2] * 100, s=3, alpha=0.3, c="gray")
    ax.axhline(0, color="black", linewidth=0.5, linestyle="--")
    ax.axhspan(-20, 20, color="green", alpha=0.05)
    ax.set_xlabel("Rain rate (mm/h)")
    ax.set_ylabel("Relative error (%)")
    ax.set_title("(b) Model Error vs Rain Rate")
    ax.set_xlim(-0.5, max(rain_arr[valid].max() + 1, 10))

    plt.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    plt.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close()
    print("  plot -> %s" % output_path)


if __name__ == "__main__":
    main()
