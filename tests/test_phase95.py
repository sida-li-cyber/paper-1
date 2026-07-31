"""
Phase 9.5 tests — digital-twin integration (wall-clock mode).

The twin mode (--mode twin) drives sim_time from elapsed wall-clock time at
1x (open-ended), propagates satellites via SGP4 on the wall clock, and is the
home of the live-AIS ship feed. These tests are fully offline (no backend, no
network); the live AIS client itself is exercised in test_phase94.

  Test T1: mode construction - twin => infinite duration + mode field; sim
           unchanged (600 s); invalid mode rejected.
  Test T2: init message - additive 'mode' field present; version stays 3.3;
           duration present in sim, omitted in twin; all pre-9.5 payload keys
           still present (protocol backward compatible).
  Test T3: wall-clock tracking - with an injected clock, twin sim_time equals
           (wall_now - anchor) * speed each tick and never drifts; sim mode
           still steps discretely.
  Test T4: command guards - in twin mode speed / timeline / stop / reset are
           ignored (clock is wall-driven); in sim mode they still apply.
  Test T5: twin pipeline offline - real Starlink TLE sample (SGP4 + geometric
           ISL) + AIS-replay ships, driven on the wall clock; SSL establishes
           and global packet conservation stays EXACT.

Run:  python tests/test_phase95.py        (~6 s)
"""

import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SATVIZ = os.path.abspath(os.path.join(HERE, "..", "hypatia-master", "satviz"))
sys.path.insert(0, SATVIZ)

from demo_sim_core import DemoSimCore

SAMPLE_TLE = os.path.join(SATVIZ, "data", "starlink_sample.tle")
SAMPLE_AIS = os.path.join(SATVIZ, "data", "ais_replay_sample.json")
EPOCH = None


def hdr(title):
    print()
    print("=" * 64)
    print(title)
    print("=" * 64)


def conservation_ok(eng):
    generated = sum(eng.n_generated.values())
    accounted = eng.total_delivered + eng.total_dropped + eng.in_flight
    return accounted == generated, generated, accounted


# Pre-9.5 payload keys that must survive unchanged (backward compatibility).
_BASE_KEYS = {"version", "update_rate_hz", "nodes", "sat_order",
              "isl_topology", "ephemeris", "link_budget", "link_types",
              "packet_model"}


# ----------------------------------------------------------------------
# Test T1: mode construction
# ----------------------------------------------------------------------

def test_mode_construction():
    hdr("Test T1: mode construction")
    ok = True
    twin = DemoSimCore(scale=72, mode="twin")
    if twin.mode != "twin" or twin.duration != float("inf"):
        print(f"  FAIL twin: mode={twin.mode} duration={twin.duration}")
        ok = False
    sim = DemoSimCore(scale=72)
    if sim.mode != "sim" or sim.duration != 600.0:
        print(f"  FAIL sim default: mode={sim.mode} duration={sim.duration}")
        ok = False
    try:
        DemoSimCore(scale=72, mode="bogus")
        print("  FAIL invalid mode accepted")
        ok = False
    except ValueError:
        pass
    print(f"  twin=>inf duration, sim=>600s default, invalid rejected "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test T2: init message backward compatibility
# ----------------------------------------------------------------------

def test_init_message():
    hdr("Test T2: init message (additive mode, version stable)")
    ok = True
    sim = DemoSimCore(scale=72)
    sim_init = sim.get_init_message()["payload"]
    if sim_init.get("version") != "3.3":
        print(f"  FAIL version bumped: {sim_init.get('version')}")
        ok = False
    if sim_init.get("mode") != "sim":
        print(f"  FAIL sim mode field: {sim_init.get('mode')}")
        ok = False
    if sim_init.get("duration") != 600.0:
        print(f"  FAIL sim duration missing/changed: "
              f"{sim_init.get('duration')}")
        ok = False
    missing = _BASE_KEYS - set(sim_init)
    if missing:
        print(f"  FAIL sim payload lost keys: {missing}")
        ok = False

    twin = DemoSimCore(scale=72, mode="twin")
    twin_init = twin.get_init_message()["payload"]
    if twin_init.get("mode") != "twin":
        print(f"  FAIL twin mode field: {twin_init.get('mode')}")
        ok = False
    if "duration" in twin_init:
        print(f"  FAIL twin should omit duration, got "
              f"{twin_init.get('duration')}")
        ok = False
    missing_t = _BASE_KEYS - set(twin_init)
    if missing_t:
        print(f"  FAIL twin payload lost keys: {missing_t}")
        ok = False
    print(f"  version=3.3 stable; mode additive; sim keeps duration, twin "
          f"omits it; base keys intact -> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test T3: wall-clock tracking (injected clock)
# ----------------------------------------------------------------------

class FakeClock:
    def __init__(self, t0=1_000_000.0):
        self.now = t0

    def __call__(self):
        return self.now


def test_wall_clock_tracking():
    hdr("Test T3: wall-clock tracking (injected clock)")
    ok = True
    clk = FakeClock()
    twin = DemoSimCore(scale=72, mode="twin")
    twin._wall_now = clk
    twin._wall_anchor = clk()          # session start (run() does this)

    # sim_time must equal elapsed wall-clock each tick (no drift).
    for i in range(1, 6):
        clk.now += 0.2                  # one 5 Hz tick of real time
        twin._advance_time()
        want = i * 0.2
        if abs(twin.sim_time - want) > 1e-9:
            print(f"  FAIL tick {i}: sim_time={twin.sim_time} want {want}")
            ok = False
    # A long gap (e.g. reconnect) re-derives from the wall clock, not steps.
    clk.now += 30.0
    twin._advance_time()
    if abs(twin.sim_time - (5 * 0.2 + 30.0)) > 1e-9:
        print(f"  FAIL gap re-derive: {twin.sim_time}")
        ok = False

    # sim mode still steps discretely and ignores the wall clock.
    sim = DemoSimCore(scale=72)
    sim._wall_now = clk
    before = sim.sim_time
    clk.now += 999.0
    sim._advance_time()
    if abs(sim.sim_time - (before + sim.update_interval * sim.speed)) > 1e-9:
        print(f"  FAIL sim stepped wrong: {sim.sim_time}")
        ok = False
    print(f"  twin tracks wall clock exactly (incl. gap); sim steps "
          f"discretely -> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test T4: command guards
# ----------------------------------------------------------------------

def test_command_guards():
    hdr("Test T4: twin command guards")
    import asyncio
    ok = True
    twin = DemoSimCore(scale=72, mode="twin")
    twin.sim_time = 42.0
    asyncio.run(twin.handle_command(
        {"payload": {"action": "speed", "params": {"multiplier": 5}}}))
    asyncio.run(twin.handle_command(
        {"payload": {"action": "timeline", "params": {"timestamp": 100}}}))
    asyncio.run(twin.handle_command({"payload": {"action": "reset"}}))
    asyncio.run(twin.handle_command({"payload": {"action": "stop"}}))
    if twin.speed != 1.0 or twin.sim_time != 42.0 or not twin.is_playing:
        print(f"  FAIL twin mutated: speed={twin.speed} t={twin.sim_time} "
              f"playing={twin.is_playing}")
        ok = False

    sim = DemoSimCore(scale=72)
    asyncio.run(sim.handle_command(
        {"payload": {"action": "speed", "params": {"multiplier": 4}}}))
    asyncio.run(sim.handle_command(
        {"payload": {"action": "timeline", "params": {"timestamp": 100}}}))
    if sim.speed != 4.0 or sim.sim_time != 100.0:
        print(f"  FAIL sim commands ignored: speed={sim.speed} "
              f"t={sim.sim_time}")
        ok = False
    print(f"  twin ignores speed/timeline/reset/stop; sim honours them "
          f"-> {'PASS' if ok else 'FAIL'}")
    return ok


# ----------------------------------------------------------------------
# Test T5: twin pipeline offline (real TLE + replay ships + conservation)
# ----------------------------------------------------------------------

def test_twin_pipeline():
    hdr("Test T5: twin pipeline offline (real TLE + replay, conservation)")
    core = DemoSimCore(tle_file=SAMPLE_TLE, epoch=EPOCH, mode="twin",
                       ais_replay=SAMPLE_AIS)
    eng = core.engine
    if not core._isl_geometric:
        print("  FAIL real TLE should use geometric ISL")
        return False

    saw_ssl = False
    t0 = time.perf_counter()
    ticks = 0
    # Drive the wall clock offline: advance sim_time as the twin would, then
    # build a state frame (which steps the DES). 60 s of wall-clock sim time.
    while core.sim_time < 60.0:
        core.sim_time += core.update_interval   # 1x wall-clock equivalent
        st = core.get_state_update()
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
    results = {
        "T1 mode construction": test_mode_construction(),
        "T2 init message": test_init_message(),
        "T3 wall-clock tracking": test_wall_clock_tracking(),
        "T4 command guards": test_command_guards(),
        "T5 twin pipeline": test_twin_pipeline(),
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
