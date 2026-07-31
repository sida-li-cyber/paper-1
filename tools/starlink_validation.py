"""Starlink measurement validation (Academic P0-2, tasks 3.2-3.3).

Compares the platform's link-budget / propagation model against real Starlink
measurements from the *Starlink-on-the-Road* dataset (TMA 2024, Osnabrück DE).

Methodology:
  1. Generate a synthetic Walker-delta constellation matching Starlink shell-1
     parameters (550 km, 53 deg, 72 planes x 22 sats = 1584 satellites).
  2. For each measurement timestamp, propagate the constellation, compute
     look-angles from Osnabrück (52.28 N, 8.05 E), and select the highest-
     elevation satellite above a 25 deg mask.
  3. Compute simulated propagation delay (round-trip) and GSL capacity via
     the project's link_budget module.
  4. Compare with measured ping RTT and iperf throughput; report error metrics.

Usage:
    python tools/starlink_validation.py [--data-dir data/starlink_measurements]
                                        [--rain-mmh 0.0]
                                        [--elev-mask 25.0]
                                        [--json results.json]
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

import link_budget as lb

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Osnabrück, Germany (approximate city centre; exact GPS withheld in dataset).
GS_LAT_DEG = 52.28
GS_LON_DEG = 8.05
GS_ALT_M = 64.0

# Starlink shell-1 Walker-delta parameters.
SAT_ALT_KM = 550.0
INCLINATION_DEG = 53.0
NUM_PLANES = 72
SAT_PER_PLANE = 22
ELEV_MASK_DEG = 25.0

EARTH_R_KM = 6371.0
LIGHT_KM_S = 299792.458
CET = timezone(timedelta(hours=1))  # dataset timestamps are local (CET/CEST)

# Calibration constants (bridge raw physics model → user-experienced metrics).
# Latency: real RTT includes terminal processing, satellite regenerative switch,
# ground-station backhaul and terrestrial routing to the target server.
# Literature (eoverse TMA'25, Bhattacherjee IMC'19) reports ~40-60 ms overhead.
LATENCY_OVERHEAD_MS = 50.0
# Throughput capacity model.
#
# Two models are supported (selectable via --capacity-model):
#
#   "physical"   (default, recommended for paper reporting)
#       capacity = BANDWIDTH_HZ * MODCOD_eff(SNR(elev, rain)) * UTIL_FRACTION
#       The raw single-beam spectral capacity comes straight from the
#       DVB-S2-style MODCOD ladder in link_budget, so it carries the
#       physical elevation / rain dependence (high elevation -> high SNR
#       -> top MODCOD tier -> high capacity; low elevation or rain ->
#       lower tier). UTIL_FRACTION is the SINGLE calibrated parameter:
#       the fraction of the raw beam capacity a single user actually
#       realises after cell sharing, scheduling and protocol overhead.
#       This keeps the model honest -- only one transparent knob, and
#       the shape of the capacity-vs-elevation curve is pure physics.
#
#   "calibrated" (legacy control)
#       capacity = min(BASE_CAP_BPS, BANDWIDTH_HZ * MODCOD_eff)
#       BASE_CAP_BPS clamps the capacity flat at a calibrated ceiling.
#       Because the raw peak (BANDWIDTH_HZ * top_eff = 1500 Mbps) exceeds
#       BASE_CAP_BPS, the clamp binds at every elevation, so the capacity
#       is effectively constant and the elevation/rain physics is masked.
#       Retained only as a control to quantify how much the flat-clamp
#       fudge was hiding.
UTIL_FRACTION = 0.20      # per-user realised fraction of raw beam capacity
BASE_CAP_BPS = 280e6      # legacy flat clamp (calibrated control model only)


# ---------------------------------------------------------------------------
# Constellation generation
# ---------------------------------------------------------------------------

def generate_walker_delta(alt_km=SAT_ALT_KM, inc_deg=INCLINATION_DEG,
                            planes=NUM_PLANES, sats_per=NUM_PLANES and SAT_PER_PLANE):
    """Return a list of (raan_rad, mean_anomaly_rad, inc_rad) tuples."""
    inc = math.radians(inc_deg)
    sats = []
    for p in range(planes):
        raan = 2.0 * math.pi * p / planes
        for s in range(sats_per):
            # Walker-delta phasing: M = 2*pi*s/N + 2*pi*p/(N*planes) * F
            # with F=1 (standard Starlink phasing).
            ma = (2.0 * math.pi * s / sats_per +
                  2.0 * math.pi * p / (planes * sats_per))
            sats.append((raan, ma, inc))
    return sats


# ---------------------------------------------------------------------------
# Measurement loading
# ---------------------------------------------------------------------------

def load_ping(path):
    """Load ping.csv -> list of (datetime_utc, avg_rtt_ms, loss_pct, speed)."""
    out = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                ts = datetime.strptime(row["timestamp_start"],
                                       "%Y-%m-%d %H:%M:%S").replace(tzinfo=CET)
                out.append((ts.astimezone(timezone.utc),
                            float(row["ping_avg"]),
                            float(row["packet_loss"]),
                            float(row["average_speed"])))
            except (ValueError, KeyError):
                continue
    return out


def load_iperf(path):
    """Load iperf.csv -> list of (datetime_utc, dl_mbps, ul_mbps, speed)."""
    out = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                if not row["download_mbps"]:
                    continue
                ts = datetime.strptime(row["timestamp_start"],
                                       "%Y-%m-%d %H:%M:%S").replace(tzinfo=CET)
                out.append((ts.astimezone(timezone.utc),
                            float(row["download_mbps"]),
                            float(row["upload_mbps"]),
                            float(row["average_speed"])))
            except (ValueError, KeyError):
                continue
    return out


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

def compute_capacity_mbps(elev_deg, rain_mmh=0.0,
                          capacity_model="physical",
                          util_fraction=UTIL_FRACTION):
    """Per-link downlink capacity (Mbps) for one geometry.

    capacity_model="physical": raw MODCOD spectral capacity (BW x eff,
    carrying the physical elevation/rain dependence) scaled by the single
    cell-utilisation constant util_fraction.
    capacity_model="calibrated": legacy flat clamp at BASE_CAP_BPS.
    """
    if capacity_model == "calibrated":
        budget = lb.link_budget(elev_deg, SAT_ALT_KM, rain_mmh=rain_mmh,
                                base_cap_bps=BASE_CAP_BPS)
        return budget["capacity_bps"] / 1e6
    # physical: request the unclamped raw beam capacity (huge base_cap so
    # min() never binds), then apply the single utilisation fraction.
    budget = lb.link_budget(elev_deg, SAT_ALT_KM, rain_mmh=rain_mmh,
                            base_cap_bps=1e15)
    return budget["capacity_bps"] * util_fraction / 1e6


def simulate_epoch(constellation, epoch_utc, timestamps_utc,
                   rain_mmh=0.0, elev_mask=ELEV_MASK_DEG,
                   capacity_model="physical", util_fraction=UTIL_FRACTION):
    """For each timestamp, compute simulated (elev, rtt_ms, capacity_mbps).

    Vectorized over the constellation (numpy) for speed at full-sample scale.
    Returns parallel lists; entries are None when no satellite is visible.
    """
    import numpy as np

    # Pre-unpack constellation arrays.
    raans = np.array([c[0] for c in constellation])
    mas = np.array([c[1] for c in constellation])
    incs = np.array([c[2] for c in constellation])
    n_sats = len(constellation)

    omega = math.sqrt(398600.4418 / (EARTH_R_KM + SAT_ALT_KM) ** 3)
    earth_rot = 7.2921159e-5
    gs_lat_r = math.radians(GS_LAT_DEG)
    gs_lon_r = math.radians(GS_LON_DEG)

    elevs, rtts, caps = [], [], []
    for ts in timestamps_utc:
        t = (ts - epoch_utc).total_seconds()
        # All satellite positions at time t (vectorized).
        theta = (mas + omega * t) % (2.0 * math.pi)
        sat_lat_r = np.arcsin(np.sin(incs) * np.sin(theta))
        lon_offset = np.arctan2(np.cos(incs) * np.sin(theta), np.cos(theta))
        sat_lon_r = raans + lon_offset - earth_rot * t
        sat_lon_r = ((sat_lon_r + math.pi) % (2.0 * math.pi)) - math.pi

        # Elevation from ground station to each satellite.
        dlat = sat_lat_r - gs_lat_r
        dlon = sat_lon_r - gs_lon_r
        a = (np.sin(dlat / 2) ** 2 +
             math.cos(gs_lat_r) * np.cos(sat_lat_r) * np.sin(dlon / 2) ** 2)
        central = 2.0 * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))
        r = EARTH_R_KM + SAT_ALT_KM
        elev_rad = np.arctan2(r * np.cos(central) - EARTH_R_KM,
                              r * np.sin(central))
        elev_arr = np.degrees(elev_rad)

        best_idx = int(np.argmax(elev_arr))
        best_elev = float(elev_arr[best_idx])
        if best_elev < elev_mask:
            elevs.append(None)
            rtts.append(None)
            caps.append(None)
            continue

        slant = lb.slant_range_km(best_elev, SAT_ALT_KM)
        rtt_ms = 2.0 * slant / LIGHT_KM_S * 1000.0 + LATENCY_OVERHEAD_MS
        cap_mbps = compute_capacity_mbps(best_elev, rain_mmh=rain_mmh,
                                         capacity_model=capacity_model,
                                         util_fraction=util_fraction)
        elevs.append(best_elev)
        rtts.append(rtt_ms)
        caps.append(cap_mbps)
    return elevs, rtts, caps


# ---------------------------------------------------------------------------
# Real TLE geometry simulation (P0.5 Stage 2)
# ---------------------------------------------------------------------------

def simulate_epoch_real(tle_file, timestamps_utc,
                        rain_mmh=0.0, elev_mask=ELEV_MASK_DEG,
                        capacity_model="physical", util_fraction=UTIL_FRACTION,
                        provider=None):
    """Like simulate_epoch but using SGP4 propagation of real historical TLEs.

    Returns (elevs, rtts, caps) parallel lists; None where no satellite visible.
    If provider is given, reuses it (avoids reloading the TLE archive).

    Optimisation: timestamps are binned to 30-second intervals (geometry
    changes negligibly at this scale) so only unique bins are propagated.
    """
    from real_geometry import RealGeometryProvider

    if provider is None:
        provider = RealGeometryProvider(
            tle_file, GS_LAT_DEG, GS_LON_DEG, GS_ALT_M / 1000.0,
            elev_mask_deg=elev_mask)

    # Deduplicate: round to 30-second bins.
    BIN_S = 30.0
    epoch_ref = timestamps_utc[0] if timestamps_utc else datetime(2024, 1, 1, tzinfo=timezone.utc)
    bin_keys = []
    for ts in timestamps_utc:
        dt_s = (ts - epoch_ref).total_seconds()
        bin_keys.append(int(dt_s // BIN_S))

    # Unique bins -> representative timestamps.
    unique_bins = sorted(set(bin_keys))
    bin_to_ts = {}
    for b in unique_bins:
        bin_to_ts[b] = epoch_ref + timedelta(seconds=b * BIN_S + BIN_S / 2.0)

    # Propagate only unique bins.
    unique_ts_list = [bin_to_ts[b] for b in unique_bins]
    elevs_u, slants_u, alts_u = provider.query_batch(unique_ts_list)

    # Map back to original indices.
    bin_result = {}
    for i, b in enumerate(unique_bins):
        bin_result[b] = (elevs_u[i], slants_u[i], alts_u[i])

    elevs, rtts, caps = [], [], []
    for i in range(len(timestamps_utc)):
        e, s, alt = bin_result[bin_keys[i]]
        if e is None:
            elevs.append(None)
            rtts.append(None)
            caps.append(None)
            continue
        rtt_ms = 2.0 * s / LIGHT_KM_S * 1000.0 + LATENCY_OVERHEAD_MS
        cap_mbps = compute_capacity_mbps(e, rain_mmh=rain_mmh,
                                         capacity_model=capacity_model,
                                         util_fraction=util_fraction)
        elevs.append(e)
        rtts.append(rtt_ms)
        caps.append(cap_mbps)
    return elevs, rtts, caps


# ---------------------------------------------------------------------------
# Error metrics
# ---------------------------------------------------------------------------

def latency_errors(measured_rtts, sim_rtts):
    """Compute latency comparison metrics (sim is propagation-only lower bound).

    Returns dict with median/mean/p90 of (measured - sim) and ratio.
    """
    diffs = []
    ratios = []
    for m, s in zip(measured_rtts, sim_rtts):
        if m is not None and s is not None and m > 0:
            diffs.append(m - s)
            ratios.append(m / s)
    if not diffs:
        return {}
    diffs.sort()
    ratios.sort()
    n = len(diffs)
    return {
        "n": n,
        "measured_median_ms": sorted(m for m in measured_rtts if m)[n // 2]
            if n else 0,
        "sim_median_ms": sorted(s for s in sim_rtts if s)[n // 2] if n else 0,
        "diff_median_ms": diffs[n // 2],
        "diff_p90_ms": diffs[int(n * 0.9)],
        "ratio_median": ratios[n // 2],
        "ratio_p90": ratios[int(n * 0.9)],
    }


def throughput_errors(measured_mbps, sim_mbps):
    """Compute throughput relative error metrics.

    relative_error = (sim - measured) / measured.
    Reports both signed statistics (bias) and absolute statistics (accuracy)
    so a small signed median cannot hide a wide spread.
    Target: absolute median relative error <= 20% (clear sky).
    """
    errs = []
    for m, s in zip(measured_mbps, sim_mbps):
        if m is not None and s is not None and m > 1.0:
            errs.append((s - m) / m)
    if not errs:
        return {}
    errs.sort()
    n = len(errs)
    abs_errs = sorted(abs(e) for e in errs)

    def pct(arr, q):
        return arr[min(n - 1, int(n * q))]

    return {
        "n": n,
        "measured_median_mbps": sorted(m for m in measured_mbps if m and m > 1)[n // 2],
        "sim_median_mbps": sorted(s for s in sim_mbps if s)[n // 2],
        # signed (bias)
        "rel_error_median": errs[n // 2],
        "rel_error_p10": errs[int(n * 0.1)],
        "rel_error_p90": errs[int(n * 0.9)],
        "rel_error_iqr": pct(errs, 0.75) - pct(errs, 0.25),
        # absolute (accuracy)
        "abs_rel_error_median": abs_errs[n // 2],
        "abs_rel_error_p10": pct(abs_errs, 0.10),
        "abs_rel_error_p90": pct(abs_errs, 0.90),
        "abs_rel_error_mean": sum(abs_errs) / n,
        "within_10pct_frac": sum(1 for e in abs_errs if e <= 0.1) / n,
        "within_20pct_frac": sum(1 for e in abs_errs if e <= 0.2) / n,
        "within_50pct_frac": sum(1 for e in abs_errs if e <= 0.5) / n,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Starlink validation (P0-2)")
    parser.add_argument("--data-dir", default=os.path.join(
        os.path.dirname(__file__), "..", "data", "starlink_measurements"))
    parser.add_argument("--rain-mmh", type=float, default=0.0,
                        help="Rain rate (mm/h) for link budget (0=clear sky)")
    parser.add_argument("--elev-mask", type=float, default=ELEV_MASK_DEG)
    parser.add_argument("--capacity-model", choices=["physical", "calibrated"],
                        default="physical",
                        help="physical = BW x MODCOD_eff x util_fraction "
                             "(default); calibrated = legacy flat clamp")
    parser.add_argument("--util-fraction", type=float, default=UTIL_FRACTION,
                        help="per-user fraction of raw beam capacity "
                             "(physical model only)")
    parser.add_argument("--geometry", choices=["synthetic", "real"],
                        default="synthetic",
                        help="synthetic = Walker-delta circular orbit (default); "
                             "real = SGP4 propagation of historical TLEs")
    parser.add_argument("--tle-file", default=None,
                        help="TLE archive file (required for --geometry real)")
    parser.add_argument("--json", default=None, help="Write results JSON")
    parser.add_argument("--max-samples", type=int, default=0,
                        help="Limit samples for quick testing (0=all)")
    args = parser.parse_args()

    data_dir = os.path.abspath(args.data_dir)
    ping_path = os.path.join(data_dir, "ping.csv")
    iperf_path = os.path.join(data_dir, "iperf.csv")

    if args.geometry == "real" and not args.tle_file:
        parser.error("--tle-file is required when --geometry real")
    tle_file = os.path.abspath(args.tle_file) if args.tle_file else None

    print("Starlink Validation (P0-2 / P0.5)")
    print("  data dir : %s" % data_dir)
    print("  geometry : %s" % args.geometry)
    if args.geometry == "real":
        print("  tle file : %s" % tle_file)
    print("  rain     : %.1f mm/h" % args.rain_mmh)
    print("  elev mask: %.1f deg" % args.elev_mask)
    print("  cap model: %s" % args.capacity_model)
    if args.capacity_model == "physical":
        print("  util frac: %.3f" % args.util_fraction)
    print()

    # Generate constellation (synthetic mode only).
    constellation = None
    if args.geometry == "synthetic":
        constellation = generate_walker_delta()
        print("  constellation: %d sats (%d planes x %d)" %
              (len(constellation), NUM_PLANES, SAT_PER_PLANE))

    # Load measurements.
    pings = load_ping(ping_path)
    iperfs = load_iperf(iperf_path)
    if args.max_samples:
        pings = pings[:args.max_samples]
        iperfs = iperfs[:args.max_samples]
    print("  ping samples : %d" % len(pings))
    print("  iperf samples: %d" % len(iperfs))
    print()

    # Epoch = earliest measurement (for simulation time reference).
    all_ts = [p[0] for p in pings] + [i[0] for i in iperfs]
    epoch = min(all_ts)
    print("  epoch: %s" % epoch.isoformat())

    # --- Latency validation ---
    print("\n=== Latency (ping RTT vs propagation model) ===")
    ping_ts = [p[0] for p in pings]
    meas_rtt = [p[1] for p in pings]
    real_prov = None
    if args.geometry == "real":
        from real_geometry import RealGeometryProvider
        real_prov = RealGeometryProvider(
            tle_file, GS_LAT_DEG, GS_LON_DEG, GS_ALT_M / 1000.0,
            elev_mask_deg=args.elev_mask)
        _, sim_rtt, _ = simulate_epoch_real(
            tle_file, ping_ts,
            rain_mmh=args.rain_mmh, elev_mask=args.elev_mask,
            capacity_model=args.capacity_model,
            util_fraction=args.util_fraction,
            provider=real_prov)
    else:
        _, sim_rtt, _ = simulate_epoch(
            constellation, epoch, ping_ts,
            rain_mmh=args.rain_mmh, elev_mask=args.elev_mask,
            capacity_model=args.capacity_model,
            util_fraction=args.util_fraction)
    vis = sum(1 for s in sim_rtt if s is not None)
    print("  visible: %d / %d (%.0f%%)" % (vis, len(pings), 100 * vis / max(1, len(pings))))
    lat_metrics = latency_errors(meas_rtt, sim_rtt)
    for k, v in lat_metrics.items():
        print("  %s: %.3f" % (k, v) if isinstance(v, float) else "  %s: %s" % (k, v))

    # --- Throughput validation ---
    print("\n=== Throughput (iperf DL vs link-budget capacity) ===")
    iperf_ts = [i[0] for i in iperfs]
    meas_dl = [i[1] for i in iperfs]
    if args.geometry == "real":
        _, _, sim_cap = simulate_epoch_real(
            tle_file, iperf_ts,
            rain_mmh=args.rain_mmh, elev_mask=args.elev_mask,
            capacity_model=args.capacity_model,
            util_fraction=args.util_fraction,
            provider=real_prov)
    else:
        _, _, sim_cap = simulate_epoch(
            constellation, epoch, iperf_ts,
            rain_mmh=args.rain_mmh, elev_mask=args.elev_mask,
            capacity_model=args.capacity_model,
            util_fraction=args.util_fraction)
    vis2 = sum(1 for s in sim_cap if s is not None)
    print("  visible: %d / %d (%.0f%%)" % (vis2, len(iperfs), 100 * vis2 / max(1, len(iperfs))))
    thr_metrics = throughput_errors(meas_dl, sim_cap)
    for k, v in thr_metrics.items():
        print("  %s: %.4f" % (k, v) if isinstance(v, float) else "  %s: %s" % (k, v))

    # --- Summary ---
    if args.geometry == "real":
        geo_desc = "real SGP4 TLE (%s)" % os.path.basename(tle_file)
    else:
        geo_desc = "%d sats Walker-delta 550km/53deg" % len(constellation)
    results = {
        "dataset": "Starlink-on-the-Road (TMA 2024)",
        "location": "Osnabrück DE (52.28N, 8.05E)",
        "period": "2024-01-11 to 2024-03-07",
        "geometry": args.geometry,
        "rain_mmh": args.rain_mmh,
        "elev_mask_deg": args.elev_mask,
        "capacity_model": args.capacity_model,
        "util_fraction": args.util_fraction,
        "constellation": geo_desc,
        "latency": lat_metrics,
        "throughput": thr_metrics,
    }
    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, indent=2)
        print("\n  results written to %s" % args.json)

    print("\nDONE")


if __name__ == "__main__":
    main()
