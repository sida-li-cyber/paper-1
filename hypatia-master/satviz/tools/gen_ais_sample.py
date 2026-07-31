#!/usr/bin/env python3
"""Generate a deterministic synthetic AIS replay sample (Phase 9.4).

Writes ``data/ais_replay_sample.json`` in the exact schema consumed by
``ais.load_ais_replay``::

    {"epoch": "...", "ships": [{"mmsi", "name",
       "track": [[t, lat, lon, sog_kn, cog_deg], ...]}]}

The tracks are fully deterministic (fixed seed) so the sample is
reproducible byte-for-byte and can serve as a regression fixture. Vessels
sit in the South China Sea / Pearl River Delta area and drift on gentle
courses over the 600 s default simulation window, with a fix every 30 s.

Usage (from the satviz directory)::

    python tools/gen_ais_sample.py [--out data/ais_replay_sample.json]
"""

import argparse
import json
import math
import os
import random

# t is seconds from replay start; cover the 600 s default window with margin.
DURATION_S = 720.0
FIX_INTERVAL_S = 30.0
SEED = 20260101

# (name, mmsi, start_lat, start_lon, base_sog_kn, base_cog_deg)
VESSELS = [
    ("COSCO HARMONY", 412345678, 22.30, 114.20, 12.0, 45.0),
    ("EVER GIVEN",    477553000, 21.80, 113.60, 15.0, 90.0),
    ("PACIFIC TRADER", 636018000, 20.50, 112.00, 10.0, 20.0),
    ("NANHAI STAR",   412987654, 18.20, 111.00, 8.0, 350.0),
    ("YUEHAI FERRY",  412111222, 20.10, 110.40, 18.0, 120.0),
]


def normalize_lon(lon):
    return ((lon + 180.0) % 360.0) - 180.0


def advance(lat, lon, sog_kn, cog_deg, dt_s):
    """Equirectangular dead-reckoning step (mirrors ais.dead_reckon)."""
    d_km = sog_kn * 1.852 * (dt_s / 3600.0)
    cog = math.radians(cog_deg)
    dlat = (d_km * math.cos(cog)) / 111.0
    cos_lat = math.cos(math.radians(lat))
    if abs(cos_lat) < 1e-6:
        cos_lat = 1e-6
    dlon = (d_km * math.sin(cog)) / (111.0 * cos_lat)
    return lat + dlat, lon + dlon


def build_track(rng, name, mmsi, lat, lon, base_sog, base_cog):
    """Produce a fix list with mild deterministic speed/heading jitter."""
    fixes = []
    t = 0.0
    cur_lat, cur_lon = lat, lon
    sog, cog = base_sog, base_cog
    while t <= DURATION_S + 1e-6:
        fixes.append([round(t, 1), round(cur_lat, 5),
                      round(normalize_lon(cur_lon), 5),
                      round(sog, 2), round(cog % 360.0, 1)])
        # Perturb motion for the next step (bounded, deterministic).
        sog = max(0.0, base_sog + rng.uniform(-2.0, 2.0))
        cog = base_cog + rng.uniform(-15.0, 15.0)
        cur_lat, cur_lon = advance(cur_lat, cur_lon, sog, cog, FIX_INTERVAL_S)
        t += FIX_INTERVAL_S
    return {"mmsi": mmsi, "name": name, "track": fixes}


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    default_out = os.path.join(here, "..", "data", "ais_replay_sample.json")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=default_out,
                        help="output JSON path (default data/ais_replay_sample.json)")
    args = parser.parse_args()

    rng = random.Random(SEED)
    ships = [build_track(rng, *v) for v in VESSELS]
    doc = {
        "epoch": "2026-01-01T00:00:00+00:00",
        "source": "synthetic (tools/gen_ais_sample.py, seed=%d)" % SEED,
        "ships": ships,
    }
    out = os.path.abspath(args.out)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    print("wrote %s (%d ships, %d fixes each)"
          % (out, len(ships), len(ships[0]["track"])))


if __name__ == "__main__":
    main()
