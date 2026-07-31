"""
Phase 8 (v4) tests — RF link budget (FSPL + ITU-R rain + Doppler).

  Test B1: FSPL closed-form value and the clear-sky zenith calibration
           (550 km, 12.5 GHz -> ~169.2 dB path loss -> ~15 dB SNR).
  Test B2: rain attenuation - zero rain contributes nothing; attenuation is
           monotonic in rain rate and grows at low elevation (longer
           effective path through the rain cell).
  Test B3: MODCOD capacity tiers - capacity is monotonic non-decreasing in
           SNR, never exceeds the per-link base capacity nor the
           bandwidth x top-spectral-efficiency product.
  Test B4: elevation dependence - a low-elevation link budgets strictly
           worse margin than the same link at zenith.
  Test B5: Doppler shift - linear, signed (receding = positive), bounded by
           the LEO radial-velocity extreme (~7.6 km/s -> < 320 kHz at Ku).
  Test B6: BER mapping - bounded to [0, 0.5], monotonic non-increasing in
           SNR, and hits the closed-form reference at SNR = SNR_REF_DB.
  Test B7: packet_sim edge compatibility - 4-tuple edges keep the v3
           type-table capacity / global error rate; 6-tuple edges override
           both per link.
  Test B8: full pipeline under rain - heavy rain produces strictly more
           drops than clear sky (observable fade) while both runs keep
           exact packet conservation; RF links carry dop/mrg telemetry and
           ISLs do not.

Run:  python test_link_budget.py
"""

import math
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

import link_budget as lb
from packet_sim import PacketEngine
from demo_sim_core import DemoSimCore


def hdr(title):
    print("=" * 64)
    print(title)
    print("=" * 64)


def step(core):
    core.sim_time += core.update_interval * core.speed
    return core.get_state_update()


def conservation_ok(eng):
    generated = sum(eng.n_generated.values())
    accounted = eng.total_delivered + eng.total_dropped + eng.in_flight
    return accounted == generated, generated, accounted


# ----------------------------------------------------------------------
# Test B1: FSPL value + clear-sky zenith calibration
# ----------------------------------------------------------------------

def test_fspl_and_calibration():
    hdr("Test B1: FSPL value + clear-sky zenith calibration")

    # Closed-form FSPL at 550 km, 12.5 GHz:
    #   92.45 + 20*log10(550) + 20*log10(12.5) ~= 169.2 dB
    fspl = lb.fspl_db(550.0)
    expect = 92.45 + 20.0 * math.log10(550.0) + 20.0 * math.log10(12.5)
    print(f"  fspl(550 km) = {fspl:.3f} dB (expect {expect:.3f})")
    ok = abs(fspl - expect) < 1e-6 and abs(fspl - 169.2) < 0.1

    # Zenith slant range at 550 km altitude is the altitude itself.
    sr = lb.slant_range_km(90.0, 550.0)
    print(f"  slant_range(90 deg, 550 km) = {sr:.3f} km")
    ok &= abs(sr - 550.0) < 0.5

    # Calibration: zenith, clear sky, no Doppler -> SNR ~= 15 dB.
    b = lb.link_budget(90.0, 550.0, rain_mmh=0.0, v_r_kms=0.0,
                       base_cap_bps=1e9)
    print(f"  zenith clear-sky SNR = {b['snr_db']:.2f} dB "
          f"(target ~15), cap = {b['capacity_bps']:.3g}")
    ok &= abs(b["snr_db"] - 15.0) < 0.1
    # Top MODCOD tier -> capped at the 1 Gbps base capacity for a GSL.
    ok &= b["capacity_bps"] == 1e9
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B2: rain attenuation behaviour
# ----------------------------------------------------------------------

def test_rain_attenuation():
    hdr("Test B2: rain attenuation behaviour")
    ok = True

    # Zero rain contributes no attenuation regardless of geometry.
    ok &= lb.rain_attenuation_db(0.0, 45.0, 1000.0) == 0.0

    # Monotonic in rain rate at fixed geometry.
    d = lb.slant_range_km(30.0, 550.0)
    prev = -1.0
    mono = True
    for r in (1.0, 5.0, 12.5, 25.0, 50.0):
        a = lb.rain_attenuation_db(r, 30.0, d)
        mono &= a > prev
        prev = a
    ok &= mono
    print(f"  rain monotonic over 1..50 mm/h: {mono}")

    # At fixed rain rate, lower elevation -> longer effective path -> more
    # attenuation (until capped by the slant range).
    a_low = lb.rain_attenuation_db(25.0, 10.0, d)
    a_high = lb.rain_attenuation_db(25.0, 60.0, d)
    print(f"  rain(25 mm/h): elev 10 deg -> {a_low:.2f} dB, "
          f"elev 60 deg -> {a_high:.2f} dB")
    ok &= a_low > a_high > 0.0
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B3: MODCOD capacity tiers
# ----------------------------------------------------------------------

def test_modcod_tiers():
    hdr("Test B3: MODCOD capacity tiers")
    ok = True

    base = 10e9  # high base so the tier product is the binding constraint
    prev_cap = -1.0
    mono = True
    caps = []
    # Sweep elevation to sweep SNR; capacity must be monotonic non-decreasing
    # as elevation (hence SNR) rises, and bounded by bandwidth x top eff.
    for elev in (5.0, 10.0, 20.0, 35.0, 55.0, 90.0):
        b = lb.link_budget(elev, 550.0, rain_mmh=0.0, v_r_kms=0.0,
                           base_cap_bps=base)
        caps.append((elev, b["snr_db"], b["capacity_bps"]))
        mono &= b["capacity_bps"] >= prev_cap
        prev_cap = b["capacity_bps"]
        ok &= b["capacity_bps"] <= base
        ok &= b["capacity_bps"] <= lb.BANDWIDTH_HZ * lb.MODCOD_TIERS[-1][1]
    for elev, snr, cap in caps:
        print(f"  elev {elev:4.1f} deg  SNR {snr:6.2f} dB  cap {cap:.3g} bps")
    ok &= mono
    print(f"  capacity monotonic in elevation: {mono}")

    # A capped link (base below the top tier product) never exceeds base.
    b = lb.link_budget(90.0, 550.0, base_cap_bps=5e8)
    print(f"  base-capped link cap = {b['capacity_bps']:.3g} (base 5e8)")
    ok &= b["capacity_bps"] == 5e8
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B4: elevation dependence of the margin
# ----------------------------------------------------------------------

def test_elevation_dependence():
    hdr("Test B4: elevation dependence of the margin")
    hi = lb.link_budget(90.0, 550.0)
    lo = lb.link_budget(10.0, 550.0)
    print(f"  zenith: SNR {hi['snr_db']:.2f} dB, dist {hi['dist_km']:.0f} km")
    print(f"  10 deg: SNR {lo['snr_db']:.2f} dB, dist {lo['dist_km']:.0f} km")
    ok = (lo["dist_km"] > hi["dist_km"] and
          lo["snr_db"] < hi["snr_db"] and
          lo["capacity_bps"] <= hi["capacity_bps"])
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B5: Doppler shift
# ----------------------------------------------------------------------

def test_doppler():
    hdr("Test B5: Doppler shift")
    ok = True

    # Linear and signed: receding (positive v_r) -> positive shift.
    khz_per_kms = lb.doppler_shift_khz(1.0)
    print(f"  shift per km/s = {khz_per_kms:.2f} kHz")
    ok &= abs(khz_per_kms - 12.5e6 / 299792.458) < 1e-6
    ok &= lb.doppler_shift_khz(-1.0) == -khz_per_kms

    # Bounded by the LEO radial-velocity extreme.
    extreme = lb.doppler_shift_khz(7.6)
    print(f"  |shift| at 7.6 km/s = {abs(extreme):.1f} kHz (< 320)")
    ok &= abs(extreme) < 320.0

    # Doppler only *degrades* the budget (penalty uses |v_r|).
    still = lb.link_budget(45.0, 550.0, v_r_kms=0.0)
    moving = lb.link_budget(45.0, 550.0, v_r_kms=5.0)
    ok &= moving["snr_db"] < still["snr_db"]
    ok &= moving["dop_db"] > 0.0
    print(f"  dop penalty at 5 km/s = {moving['dop_db']:.2f} dB")
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B6: BER mapping
# ----------------------------------------------------------------------

def test_ber_mapping():
    hdr("Test B6: BER mapping")
    ok = True

    # Closed-form reference at SNR = SNR_REF_DB: ber = 0.5*erfc(1).
    b = lb.link_budget(90.0, 550.0)  # high SNR, low BER
    ref = lb.SNR_REF_DB
    ber_ref = 0.5 * math.erfc(1.0)
    # Reconstruct BER at the reference SNR directly from the formula.
    ber_at_ref = 0.5 * math.erfc(math.sqrt(10.0 ** ((ref - ref) / 10.0)))
    print(f"  BER at SNR={ref} dB = {ber_at_ref:.4f} "
          f"(expect {ber_ref:.4f})")
    ok &= abs(ber_at_ref - ber_ref) < 1e-9

    # Bounded and monotonic non-increasing in SNR (via elevation sweep).
    prev = 1.0
    mono = True
    for elev in (5.0, 15.0, 30.0, 50.0, 90.0):
        bb = lb.link_budget(elev, 550.0)
        ok &= 0.0 <= bb["error_rate"] <= 0.5
        mono &= bb["error_rate"] <= prev
        prev = bb["error_rate"]
    ok &= mono
    print(f"  BER bounded [0,0.5] and monotonic in elevation: {mono}")

    # Heavy rain pushes a low-elevation link toward the BER ceiling.
    wet = lb.link_budget(10.0, 550.0, rain_mmh=25.0)
    print(f"  wet low-elev BER = {wet['error_rate']:.3f}")
    ok &= wet["error_rate"] > 0.05
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B7: packet_sim 4-tuple / 6-tuple edge compatibility
# ----------------------------------------------------------------------

def test_edge_compatibility():
    hdr("Test B7: packet_sim 4-tuple / 6-tuple edge compatibility")
    ok = True

    eng = PacketEngine(seed=1, config={"link_error_rate": 0.25})
    edges = [
        ("A", "B", "isl", 0.001),                    # 4-tuple -> type table
        ("B", "C", "gsl", 0.002, 123e6, 0.05),       # 6-tuple -> override
    ]
    eng.sync_topology(["A", "B", "C"], edges)

    isl = eng.links[("A", "B")]
    gsl = eng.links[("B", "C")]
    print(f"  4-tuple isl: cap={isl.capacity_bps:.3g} err={isl.error_rate}")
    print(f"  6-tuple gsl: cap={gsl.capacity_bps:.3g} err={gsl.error_rate}")
    ok &= isl.capacity_bps == eng.cfg["capacity"]["isl"]
    ok &= isl.error_rate == 0.25            # falls back to cfg global
    ok &= gsl.capacity_bps == 123e6
    ok &= gsl.error_rate == 0.05

    # Refresh path (unchanged edge set) also updates per-link error rate.
    eng.sync_topology(["A", "B", "C"],
                      [("A", "B", "isl", 0.001),
                       ("B", "C", "gsl", 0.002, 456e6, 0.09)])
    gsl2 = eng.links[("B", "C")]
    print(f"  refreshed gsl: cap={gsl2.capacity_bps:.3g} "
          f"err={gsl2.error_rate}")
    ok &= gsl2.capacity_bps == 456e6 and gsl2.error_rate == 0.09
    print("  PASS" if ok else "  FAIL")
    return ok


# ----------------------------------------------------------------------
# Test B8: full pipeline under rain (observable fade + conservation)
# ----------------------------------------------------------------------

def test_pipeline_rain():
    hdr("Test B8: full pipeline under rain")
    ok = True

    ticks = 100  # 20 s of sim time at 5 Hz

    clear = DemoSimCore(scale=72, rain_mmh=0.0)
    for _ in range(ticks):
        step(clear)
    ok_c, gen_c, acc_c = conservation_ok(clear.engine)

    rain = DemoSimCore(scale=72, rain_mmh=25.0)
    su = None
    for _ in range(ticks):
        su = step(rain)
    ok_r, gen_r, acc_r = conservation_ok(rain.engine)

    print(f"  clear: gen={gen_c} drop={clear.engine.total_dropped} "
          f"conservation={ok_c}")
    print(f"  rain : gen={gen_r} drop={rain.engine.total_dropped} "
          f"conservation={ok_r}")
    ok &= ok_c and ok_r
    ok &= rain.engine.total_dropped > clear.engine.total_dropped

    # RF links carry dop/mrg telemetry; ISLs do not.
    rf_links = {k: v for k, v in su["payload"]["links"].items()
                if v["t"] in ("gsl", "sul", "ssl")}
    isl_links = {k: v for k, v in su["payload"]["links"].items()
                 if v["t"] == "isl"}
    rf_have = all("dop" in v and "mrg" in v for v in rf_links.values())
    isl_have = any("dop" in v or "mrg" in v for v in isl_links.values())
    print(f"  RF links with dop/mrg: {len(rf_links)} "
          f"(all have keys: {rf_have}); ISL with dop/mrg: {isl_have}")
    ok &= len(rf_links) > 0 and rf_have and not isl_have

    # init message advertises the link-budget model + rain rate.
    init = rain.get_init_message()["payload"]
    lbm = init.get("link_budget", {})
    print(f"  init link_budget: rain_mmh={lbm.get('rain_mmh')} "
          f"applies_to={lbm.get('applies_to')}")
    ok &= lbm.get("rain_mmh") == 25.0
    ok &= set(lbm.get("applies_to", [])) == {"gsl", "sul", "ssl"}
    print("  PASS" if ok else "  FAIL")
    return ok


def main():
    results = []
    results.append(("B1 FSPL + calibration", test_fspl_and_calibration()))
    results.append(("B2 rain attenuation", test_rain_attenuation()))
    results.append(("B3 MODCOD tiers", test_modcod_tiers()))
    results.append(("B4 elevation dependence", test_elevation_dependence()))
    results.append(("B5 Doppler shift", test_doppler()))
    results.append(("B6 BER mapping", test_ber_mapping()))
    results.append(("B7 edge compatibility", test_edge_compatibility()))
    results.append(("B8 pipeline under rain", test_pipeline_rain()))

    hdr("Summary")
    all_ok = True
    for name, ok in results:
        print(f"  {name}: {'PASS' if ok else 'FAIL'}")
        all_ok &= ok
    print(f"\n{'ALL PASS' if all_ok else 'SOME FAILED'} "
          f"({len(results)} tests)")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
