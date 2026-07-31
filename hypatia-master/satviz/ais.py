"""AIS ship-data providers (Phase 9.4).

Ships can come from three sources that share one duck-typed contract
consumed by ``DemoSimCore``::

    .id            -- "Ship-NN" (prefix keeps every core/frontend filter)
    .route_name    -- human label (route name or vessel name)
    .speed_kmh     -- current speed (km/h) for the init frame
    .get_position(t) -> (lat_deg, lon_deg, alt_m, heading_deg)

  RouteShip       -- the built-in waypoint-route model (defined in
                     demo_sim_core; the baseline regression provider).
  AisReplayShip   -- replays a recorded AIS track: piecewise-linear
                     interpolation between fixes + dead-reckoning outside
                     the recorded window. Deterministic and offline.
  AisLiveShip     -- position fed by a live AISStream.io client; between
                     fixes it dead-reckons from the latest report.

Replay file format (JSON)::

    {
      "epoch": "2026-01-01T00:00:00+00:00",   # optional provenance only
      "ships": [
        {"mmsi": 412345678, "name": "EXAMPLE",
         "track": [[t, lat, lon, sog_kn, cog_deg], ...]}
      ]
    }

``t`` is seconds from replay start and maps directly onto simulation time
(sim_time starts at 0), so a replay is anchored to the run's --epoch by
construction. Real recordings and the bundled synthetic sample share this
exact schema.
"""

import json
import math
import threading
import time


def normalize_lon(lon):
    """Normalize longitude to [-180, 180]."""
    return ((lon + 180.0) % 360.0) - 180.0


def dead_reckon(lat, lon, sog_kn, cog_deg, dt_s):
    """Advance (lat, lon) by ``sog_kn`` along ``cog_deg`` for ``dt_s``.

    Equirectangular small-angle approximation (consistent with the UAV /
    route models elsewhere in the core). ``dt_s`` may be negative to run
    backwards from a fix. COG is degrees clockwise from true north.
    """
    d_km = sog_kn * 1.852 * (dt_s / 3600.0)
    cog = math.radians(cog_deg)
    dlat = (d_km * math.cos(cog)) / 111.0
    cos_lat = math.cos(math.radians(lat))
    if abs(cos_lat) < 1e-6:
        cos_lat = 1e-6  # guard at the poles
    dlon = (d_km * math.sin(cog)) / (111.0 * cos_lat)
    return lat + dlat, lon + dlon


def _segment_heading(lat1, lon1, lat2, lon2):
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    return math.degrees(math.atan2(dlon, dlat)) % 360.0


class AisReplayShip:
    """Replays a recorded AIS track with interpolation + dead reckoning."""

    def __init__(self, ship_id, name, fixes):
        self.id = ship_id
        self.route_name = name
        # fixes: [t, lat, lon, sog_kn, cog_deg], sorted by t
        self.fixes = sorted(
            ([float(f[0]), float(f[1]), float(f[2]),
              float(f[3]), float(f[4])] for f in fixes),
            key=lambda f: f[0])
        self._time_offset = 0.0

    @property
    def speed_kmh(self):
        return (self.fixes[-1][3] if self.fixes else 0.0) * 1.852

    def get_position(self, t):
        fixes = self.fixes
        if not fixes:
            return 0.0, 0.0, 0.0, 0.0

        # Before the first fix: dead-reckon backwards from it.
        if t <= fixes[0][0]:
            t0, lat, lon, sog, cog = fixes[0]
            lat, lon = dead_reckon(lat, lon, sog, cog, t - t0)
            return lat, normalize_lon(lon), 0.0, cog % 360.0

        # After the last fix: dead-reckon forwards from it.
        if t >= fixes[-1][0]:
            t0, lat, lon, sog, cog = fixes[-1]
            lat, lon = dead_reckon(lat, lon, sog, cog, t - t0)
            return lat, normalize_lon(lon), 0.0, cog % 360.0

        # Inside the recorded window: linear interpolation on the segment.
        for i in range(len(fixes) - 1):
            t1, lat1, lon1, _s1, _c1 = fixes[i]
            t2, lat2, lon2, _s2, _c2 = fixes[i + 1]
            if t1 <= t <= t2:
                frac = (t - t1) / (t2 - t1) if t2 > t1 else 0.0
                lat = lat1 + frac * (lat2 - lat1)
                lon = lon1 + frac * (lon2 - lon1)
                heading = _segment_heading(lat1, lon1, lat2, lon2)
                return lat, normalize_lon(lon), 0.0, heading

        t0, lat, lon, _s, cog = fixes[-1]
        return lat, normalize_lon(lon), 0.0, cog % 360.0


def load_ais_replay(path, id_prefix="Ship"):
    """Load a replay JSON -> list of AisReplayShip (ids Ship-01, Ship-02, ...)."""
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    ships_raw = doc.get("ships")
    if not isinstance(ships_raw, list) or not ships_raw:
        raise ValueError(f"AIS replay {path!r} has no 'ships' list")
    ships = []
    for i, entry in enumerate(ships_raw):
        name = entry.get("name") or str(entry.get("mmsi", i + 1))
        track = entry.get("track")
        if not isinstance(track, list) or len(track) < 2:
            raise ValueError(
                f"AIS replay ship #{i} ({name}) needs >= 2 track fixes")
        for f in track:
            if not isinstance(f, (list, tuple)) or len(f) != 5:
                raise ValueError(
                    f"AIS replay ship ({name}) fix must be "
                    f"[t, lat, lon, sog_kn, cog_deg], got {f!r}")
        ships.append(AisReplayShip(f"{id_prefix}-{i+1:02d}", name, track))
    return ships


class AisLiveShip:
    """A ship whose position is fed by live AIS reports.

    Between reports it dead-reckons from the latest fix, so motion stays
    plausible across report gaps. ``update_fix`` is called from the client
    thread; ``get_position`` from the simulation thread (attribute writes
    are GIL-atomic, adequate for this use).
    """

    def __init__(self, ship_id, name, mmsi, lat0, lon0,
                 sog_kn=0.0, cog_deg=0.0):
        self.id = ship_id
        self.route_name = name
        self.mmsi = mmsi
        self._lat, self._lon = float(lat0), float(lon0)
        self._sog, self._cog = float(sog_kn), float(cog_deg)
        self._fix_t = 0.0
        self._last_update_wall = None
        self._time_offset = 0.0

    @property
    def speed_kmh(self):
        return self._sog * 1.852

    def update_fix(self, lat, lon, sog_kn, cog_deg, sim_t):
        self._lat, self._lon = float(lat), float(lon)
        self._sog, self._cog = float(sog_kn), float(cog_deg)
        self._fix_t = sim_t
        self._last_update_wall = time.time()

    def get_position(self, t):
        lat, lon = dead_reckon(self._lat, self._lon, self._sog, self._cog,
                               t - self._fix_t)
        return lat, normalize_lon(lon), 0.0, self._cog % 360.0

    def is_stale(self, wall_now, timeout_s):
        return (self._last_update_wall is not None
                and wall_now - self._last_update_wall > timeout_s)


def parse_aisstream_message(raw):
    """Parse an AISStream.io v0 PositionReport frame.

    Returns a dict {mmsi, name, lat, lon, sog_kn, cog_deg} or None for
    non-position / malformed frames. Defensive about the exact schema so
    minor upstream field changes degrade to "skip" rather than crash.
    """
    try:
        msg = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict) or msg.get("MessageType") != "PositionReport":
        return None
    meta = msg.get("Meta") or {}
    report = (msg.get("Message") or {}).get("PositionReport") or {}
    lat = report.get("Latitude", meta.get("latitude"))
    lon = report.get("Longitude", meta.get("longitude"))
    if lat is None or lon is None:
        return None
    try:
        return {
            "mmsi": meta.get("mmsi"),
            "name": meta.get("ship_name") or str(meta.get("mmsi") or ""),
            "lat": float(lat),
            "lon": float(lon),
            "sog_kn": float(report.get("Sog") or 0.0),
            "cog_deg": float(report.get("Cog") or 0.0),
        }
    except (ValueError, TypeError):
        return None


class AisLiveClient:
    """Best-effort AISStream.io WebSocket client on a background thread.

    Subscribes to PositionReport frames within a bounding box and invokes
    ``on_fix(fix_dict)`` for each (optionally filtered to a fixed MMSI set).
    Connection errors are swallowed and reported via ``on_error``; the
    simulation degrades to dead reckoning from the last fix.
    """

    URL = "wss://stream.aisstream.io/v0/ws"

    def __init__(self, api_key, bbox, on_fix, filter_mmsis=None,
                 on_error=None):
        # bbox: [[lon_min, lat_min], [lon_max, lat_max]]
        self.api_key = api_key
        self.bbox = bbox
        self.on_fix = on_fix
        self.filter_mmsis = set(filter_mmsis) if filter_mmsis else None
        self.on_error = on_error or (lambda e: None)
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        import asyncio
        try:
            asyncio.run(self._stream())
        except Exception as exc:  # noqa: BLE001 - report and degrade
            self.on_error(exc)

    async def _stream(self):
        import websockets
        url = f"{self.URL}?apikey={self.api_key}"
        async with websockets.connect(url, ping_interval=20) as ws:
            sub = {
                "APIKey": self.api_key,
                "BoundingBoxes": [self.bbox],
                "FilterMessageTypes": ["PositionReport"],
            }
            await ws.send(json.dumps(sub))
            while not self._stop.is_set():
                raw = await ws.recv()
                fix = parse_aisstream_message(raw)
                if fix is None:
                    continue
                if self.filter_mmsis is not None \
                        and fix["mmsi"] not in self.filter_mmsis:
                    continue
                self.on_fix(fix)
