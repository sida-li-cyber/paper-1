"""
Phase 9.4 tests — ship AIS integration (replay + live providers).

Ships can come from three providers that share one duck-typed contract
consumed by DemoSimCore: the built-in RouteShip baseline, AisReplayShip
(recorded track replay) and AisLiveShip (AISStream.io feed + dead reckoning).
These tests are fully offline (no backend, no network):

  Test A1: replay point-by-point reconciliation - at every recorded fix time
           the replayed position matches the sample exactly; between fixes it
           is linear; outside the window it dead-reckons. Deterministic.
  Test A2: replay loader validation - rejects missing 'ships', < 2 fixes,
           and wrong fix arity; ids are Ship-01.. and speed_kmh derives from
           the last fix SOG.
  Test A3: live message parsing - a valid AISStream PositionReport frame
           parses to a fix dict; non-position / malformed / missing-coord
           frames degrade to None (skip, never crash).
  Test A4: live ship dead reckoning - update_fix anchors the ship; between
           fixes get_position advances along COG at SOG; is_stale honours the
           wall-clock timeout.
  Test A5: live fallback - DemoSimCore(ais_live=...) without an api_key or
           without a ship set degrades to route ships (logged), never raises.
  Test A6: replay pipeline offline - replay ships establish SSL uplinks and
           carry traffic; global packet conservation stays EXACT over a 60 s
           sim (replay provider is drop-in for the route baseline).

Run:  python tests/test_phase94.py        (~5 s)
"""

import json
import math
import os
import sys
import time

# Engine modules live in <root>/hypatia-master/satviz; tests in <root>/tests.
HERE = os.path.dirname(os.path.abspath(__file__))
SATVIZ = os.path.abspath(os.path.join(HERE, "..", "hypatia-master", "satviz"))
sys.path.insert(0, SATVIZ)

from ais import (AisReplayShip, AisLiveShip, load_ais_replay,
                 dead_reckon, normalize_lon, parse_aisstream_message)
import demo_sim_core as dsc
from demo_sim_core import DemoSimCore

SAMPLE = os.path.join(SATVIZ, "data", "ais_replay_sample.json")
EPOCH = None  # default epoch is fine for the offline pipeline


def hdr(title):
    print()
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
# Test A1: replay point-by-point reconciliation
# ----------------------------------------------------------------------

def test_replay_reconciliation():
    hdr("Test A1: replay point-by-point reconciliation")
    ships = load_ais_replay(SAMPLE)
    ok = True
    for ship in ships:
        # At each recorded fix time the replay must reproduce it exactly.
        for fx in ship.fixes:
            t, lat, lon = fx[0], fx[1], fx[2]
            glat, glon, galt, ghdg = ship.get_position(t)
            if abs(glat - lat) > 1e-9 or abs(glon - normalize_lon(lon)) > 1e-9:
                print(f"  FAIL {ship.id} t={t}: got ({glat:.6f},{glon:.6f}) "
                      f"want ({lat:.6f},{normalize_lon(lon):.6f})")
                ok = False
        # Mid-segment linearity: halfway between fix 0 and fix 1.
        f0, f1 = ship.fixes[0], ship.fixes[1]
        tm = (f0[0] + f1[0]) / 2.0
        glat, glon, _, _ = ship.get_position(tm)
        want_lat = (f0[1] + f1[1]) / 2.0
        want_lon = normalize_lon((f0[2] + f1[2]) / 2.0)
        if abs(glat - want_lat) > 1e-9 or abs(glon - want_lon) > 1e-6:
            print(f"  FAIL {ship.id} midpoint: got ({glat:.6f},{glon:.6f}) "
                  f"want ({want_lat:.6f},{want_lon:.6f})")
            ok = False
    # Dead reckoning before the first fix: one step backwards along COG.
    s0 = ships[0]
    t0, lat, lon, sog, cog = s0.fixes[0]
    blat, blon = dead_reckon(lat, lon, sog, cog, -10.0)
    glat, glon, _, _ = s0.get_position(t0 - 10.0)
    if abs(glat - blat) > 1e-9 or abs(glon - normalize_lon(blon)) > 1e-9:
        print(f"  FAIL backwards DR mismatch")
        ok = False
    print(f"  {len(ships)} ships, all fix times + midpoints + DR reconcile "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test A2: replay loader validation
# ----------------------------------------------------------------------

def test_replay_validation(tmpdir):
    hdr("Test A2: replay loader validation")
    ok = True

    def expect_fail(doc, label):
        nonlocal ok
        p = os.path.join(tmpdir, "bad.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        try:
            load_ais_replay(p)
            print(f"  FAIL {label}: expected ValueError")
            ok = False
        except ValueError:
            pass

    expect_fail({}, "no ships key")
    expect_fail({"ships": []}, "empty ships")
    expect_fail({"ships": [{"name": "X", "track": [[0, 1, 2, 3, 4]]}]},
                "single fix (< 2)")
    expect_fail({"ships": [{"name": "X",
                            "track": [[0, 1, 2, 3], [10, 1, 2, 3]]}]},
                "wrong fix arity")

    # Valid two-fix ship: id assignment + speed derivation from last SOG.
    p = os.path.join(tmpdir, "ok.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"ships": [{"mmsi": 1, "name": "A",
                              "track": [[0, 10, 110, 5, 0],
                                        [60, 10.1, 110, 10, 90]]},
                             {"mmsi": 2, "name": "B",
                              "track": [[0, 20, 120, 0, 0],
                                        [60, 20, 120.1, 20, 45]]}]}, fh)
    ships = load_ais_replay(p)
    if [s.id for s in ships] != ["Ship-01", "Ship-02"]:
        print(f"  FAIL ids: {[s.id for s in ships]}")
        ok = False
    if abs(ships[0].speed_kmh - 10 * 1.852) > 1e-9:
        print(f"  FAIL speed_kmh: {ships[0].speed_kmh}")
        ok = False
    print(f"  validation rejects 4 bad shapes; ids + speed correct "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test A3: live message parsing
# ----------------------------------------------------------------------

def test_live_parsing():
    hdr("Test A3: live AISStream message parsing")
    ok = True
    good = json.dumps({
        "MessageType": "PositionReport",
        "Meta": {"mmsi": 412345678, "ship_name": "COSCO HARMONY",
                 "latitude": 22.3, "longitude": 114.2},
        "Message": {"PositionReport": {
            "Latitude": 22.31, "Longitude": 114.21, "Sog": 12.5, "Cog": 45.0}},
    })
    fix = parse_aisstream_message(good)
    if not (fix and fix["mmsi"] == 412345678 and abs(fix["lat"] - 22.31) < 1e-9
            and abs(fix["lon"] - 114.21) < 1e-9
            and abs(fix["sog_kn"] - 12.5) < 1e-9
            and abs(fix["cog_deg"] - 45.0) < 1e-9
            and fix["name"] == "COSCO HARMONY"):
        print(f"  FAIL good frame parsed wrong: {fix}")
        ok = False

    # Non-position frame -> None.
    if parse_aisstream_message(json.dumps(
            {"MessageType": "StaticDataReport"})) is not None:
        print("  FAIL non-position frame not skipped")
        ok = False
    # Malformed JSON -> None.
    if parse_aisstream_message("{not json") is not None:
        print("  FAIL malformed JSON not skipped")
        ok = False
    # Position report without coordinates -> None.
    if parse_aisstream_message(json.dumps(
            {"MessageType": "PositionReport",
             "Message": {"PositionReport": {}}})) is not None:
        print("  FAIL coord-less frame not skipped")
        ok = False
    print(f"  valid frame parsed; 3 bad frames skipped "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test A4: live ship dead reckoning + staleness
# ----------------------------------------------------------------------

def test_live_ship_dr():
    hdr("Test A4: live ship dead reckoning + staleness")
    ok = True
    ship = AisLiveShip("Ship-99", "TEST", 123, 22.0, 114.0,
                       sog_kn=10.0, cog_deg=90.0)
    # At the anchor fix time the position is the fix itself.
    lat, lon, _, hdg = ship.get_position(0.0)
    if abs(lat - 22.0) > 1e-9 or abs(lon - 114.0) > 1e-9:
        print(f"  FAIL anchor position ({lat},{lon})")
        ok = False
    # One hour later at 10 kn due east: ~18.52 km east => dlon ~ 18.52/(111*cos).
    lat1, lon1, _, _ = ship.get_position(3600.0)
    exp_lat, exp_lon = dead_reckon(22.0, 114.0, 10.0, 90.0, 3600.0)
    if abs(lat1 - exp_lat) > 1e-9 or abs(lon1 - normalize_lon(exp_lon)) > 1e-9:
        print(f"  FAIL DR after 1h ({lat1},{lon1}) want ({exp_lat},{exp_lon})")
        ok = False
    if abs(hdg - 90.0) > 1e-9:
        print(f"  FAIL heading {hdg}")
        ok = False
    # A new fix re-anchors; staleness reflects the wall-clock timeout.
    ship.update_fix(23.0, 115.0, 5.0, 0.0, sim_t=3600.0)
    lat2, lon2, _, _ = ship.get_position(3600.0)
    if abs(lat2 - 23.0) > 1e-9 or abs(lon2 - 115.0) > 1e-9:
        print(f"  FAIL re-anchor ({lat2},{lon2})")
        ok = False
    now = time.time()
    if ship.is_stale(now, timeout_s=60.0):
        print("  FAIL fresh fix reported stale")
        ok = False
    if not ship.is_stale(now + 120.0, timeout_s=60.0):
        print("  FAIL old fix not reported stale")
        ok = False
    print(f"  anchor / DR / re-anchor / staleness correct "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test A5: live fallback to route ships
# ----------------------------------------------------------------------

def test_live_fallback():
    hdr("Test A5: live fallback to route ships")
    ok = True
    # No api_key -> route ships.
    c1 = DemoSimCore(scale=72, epoch=EPOCH,
                     ais_live={"ships": [{"mmsi": 1, "lat": 22, "lon": 114}]})
    if "fallback" not in c1.ship_source or len(c1.ships) != 10:
        print(f"  FAIL no-key fallback: source={c1.ship_source!r} "
              f"n={len(c1.ships)}")
        ok = False
    # api_key but no ship set -> route ships.
    c2 = DemoSimCore(scale=72, epoch=EPOCH,
                     ais_live={"api_key": "K", "ships": None})
    if "fallback" not in c2.ship_source or len(c2.ships) != 10:
        print(f"  FAIL no-ships fallback: source={c2.ship_source!r} "
              f"n={len(c2.ships)}")
        ok = False
    # Valid live config -> live ships, no client started until run().
    c3 = DemoSimCore(scale=72, epoch=EPOCH,
                     ais_live={"api_key": "K",
                               "ships": [{"mmsi": 1, "name": "A",
                                          "lat": 22, "lon": 114}]})
    if c3.ship_source != "ais-live" or len(c3.ships) != 1 \
            or c3._ais_live_client is not None:
        print(f"  FAIL live build: source={c3.ship_source!r} "
              f"n={len(c3.ships)} client={c3._ais_live_client}")
        ok = False
    print(f"  no-key / no-ships fall back to routes; valid config builds "
          f"live fleet -> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test A6: replay pipeline offline (SSL + exact conservation)
# ----------------------------------------------------------------------

def test_replay_pipeline():
    hdr("Test A6: replay pipeline offline (SSL + exact conservation)")
    core = DemoSimCore(scale=72, ephemeris="sgp4", epoch=EPOCH,
                       ais_replay=SAMPLE)
    eng = core.engine
    if not core.ship_source.startswith("ais-replay"):
        print(f"  FAIL ship_source={core.ship_source!r}")
        return False
    if len(core.ships) != 5:
        print(f"  FAIL expected 5 replay ships, got {len(core.ships)}")
        return False

    saw_ssl = False
    t0 = time.perf_counter()
    ticks = 0
    while core.sim_time < 60.0:
        st = step(core)
        ticks += 1
        if not saw_ssl:
            links = (st.get("payload") or {}).get("links") or {}
            if any(v.get("t") == "ssl" for v in links.values()):
                saw_ssl = True
    elapsed = time.perf_counter() - t0

    cons_ok, generated, accounted = conservation_ok(eng)
    delivered = eng.total_delivered
    ok = cons_ok and delivered > 0 and saw_ssl
    print(f"  {ticks} ticks in {elapsed:.2f} s ({ticks/elapsed:.1f} ticks/s), "
          f"delivered={delivered}, dropped={eng.total_dropped}, "
          f"in_flight={eng.in_flight}")
    print(f"  SSL observed={saw_ssl}; conservation generated={generated} == "
          f"accounted={accounted} -> {'PASS' if ok else 'FAIL'}")
    return ok


def main():
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix="ais94_")
    results = {
        "A1 reconciliation": test_replay_reconciliation(),
        "A2 validation": test_replay_validation(tmpdir),
        "A3 live parsing": test_live_parsing(),
        "A4 live DR": test_live_ship_dr(),
        "A5 live fallback": test_live_fallback(),
        "A6 replay pipeline": test_replay_pipeline(),
    }
    print()
    print("=" * 64)
    print("SUMMARY")
    print("=" * 64)
    for name, ok in results.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    failed = [n for n, ok in results.items() if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
