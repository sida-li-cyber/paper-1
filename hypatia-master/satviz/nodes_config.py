"""External node-definition configuration (Phase 9.1).

Loads ground-station / ship-route / UAV-formation definitions from an
optional YAML file (``--config data/nodes.yaml``). When no file is given
the simulation core falls back to its built-in constants, so default
behaviour stays byte-identical to the pre-9.1 baseline.

Each top-level section is independent: a section absent from the file
falls back to the built-in default for that section, so a config may
override only what it needs (e.g. just ``ground_stations``).

Schema
------
ground_stations:            # map: key -> {lat, lon, label}
  Beijing: {lat: 39.9042, lon: 116.4074, label: Beijing}
ship_routes:                # list of routes
  - name: Shanghai-Singapore
    speed_knots: 18
    waypoints: [[31.23, 121.47], [22.30, 114.17]]
uav:                        # formation parameters (all fields optional)
  center_lat: 18.0
  center_lon: 116.0
  period_base_s: 90.0
  period_step_s: 10.0
  speed_base_kmh: 250.0
  speed_step_kmh: 20.0
  rings:
    - {group: alpha, pattern: circle,  radius_km: 40.0, base_alt_m: 8000.0}
    - {group: bravo, pattern: figure8, radius_km: 70.0, base_alt_m: 12000.0}

The loader is dependency-light: PyYAML is imported lazily inside
``load_nodes_config`` so the default (config-less) path never requires it.
"""

_UAV_PATTERNS = ("circle", "figure8")


class ConfigError(ValueError):
    """Raised when a node-config file is malformed or fails validation."""


def _fail(section, msg):
    raise ConfigError(f"nodes.yaml [{section}]: {msg}")


def _as_number(section, key, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(section, f"{key} must be a number, got {value!r}")
    return float(value)


def _parse_ground_stations(raw):
    """Return {name: (lat, lon, label)} matching the built-in tuple shape."""
    if not isinstance(raw, dict):
        _fail("ground_stations", "must be a mapping of name -> {lat, lon, label}")
    if not raw:
        _fail("ground_stations", "must define at least one station")
    out = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            _fail("ground_stations", f"{name!r} must be a mapping {{lat, lon, label}}")
        for key in ("lat", "lon"):
            if key not in entry:
                _fail("ground_stations", f"{name!r} missing '{key}'")
        lat = _as_number("ground_stations", f"{name}.lat", entry["lat"])
        lon = _as_number("ground_stations", f"{name}.lon", entry["lon"])
        if not -90.0 <= lat <= 90.0:
            _fail("ground_stations", f"{name!r} lat {lat} out of range [-90, 90]")
        if not -180.0 <= lon <= 180.0:
            _fail("ground_stations", f"{name!r} lon {lon} out of range [-180, 180]")
        label = entry.get("label", name)
        out[str(name)] = (lat, lon, str(label))
    return out


def _parse_ship_routes(raw):
    """Return a list of route dicts matching the built-in SHIP_ROUTES shape."""
    if not isinstance(raw, list):
        _fail("ship_routes", "must be a list of routes")
    if not raw:
        _fail("ship_routes", "must define at least one route")
    out = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            _fail("ship_routes", f"route #{idx} must be a mapping")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            _fail("ship_routes", f"route #{idx} missing string 'name'")
        speed = entry.get("speed_knots")
        if speed is None:
            _fail("ship_routes", f"{name!r} missing 'speed_knots'")
        speed = _as_number("ship_routes", f"{name}.speed_knots", speed)
        if speed <= 0:
            _fail("ship_routes", f"{name!r} speed_knots must be > 0")
        wps_raw = entry.get("waypoints")
        if not isinstance(wps_raw, list) or len(wps_raw) < 2:
            _fail("ship_routes", f"{name!r} needs >= 2 waypoints")
        waypoints = []
        for widx, wp in enumerate(wps_raw):
            if not isinstance(wp, (list, tuple)) or len(wp) != 2:
                _fail("ship_routes", f"{name!r} waypoint #{widx} must be [lat, lon]")
            wlat = _as_number("ship_routes", f"{name}.wp{widx}.lat", wp[0])
            wlon = _as_number("ship_routes", f"{name}.wp{widx}.lon", wp[1])
            if not -90.0 <= wlat <= 90.0:
                _fail("ship_routes", f"{name!r} wp #{widx} lat out of range")
            if not -180.0 <= wlon <= 180.0:
                _fail("ship_routes", f"{name!r} wp #{widx} lon out of range")
            waypoints.append((wlat, wlon))
        out.append({"name": name, "waypoints": waypoints, "speed_knots": speed})
    return out


def _parse_uav(raw):
    """Return a validated UAV-formation parameter dict (defaults filled)."""
    if not isinstance(raw, dict):
        _fail("uav", "must be a mapping of formation parameters")
    out = {}
    for key in ("center_lat", "center_lon", "period_base_s", "period_step_s",
                "speed_base_kmh", "speed_step_kmh"):
        if key in raw:
            out[key] = _as_number("uav", key, raw[key])
    if "rings" in raw:
        rings_raw = raw["rings"]
        if not isinstance(rings_raw, list) or not rings_raw:
            _fail("uav", "'rings' must be a non-empty list")
        rings = []
        for ridx, ring in enumerate(rings_raw):
            if not isinstance(ring, dict):
                _fail("uav", f"ring #{ridx} must be a mapping")
            pattern = ring.get("pattern", "circle")
            if pattern not in _UAV_PATTERNS:
                _fail("uav", f"ring #{ridx} pattern must be one of {_UAV_PATTERNS}")
            radius = ring.get("radius_km")
            alt = ring.get("base_alt_m")
            if radius is None or alt is None:
                _fail("uav", f"ring #{ridx} needs 'radius_km' and 'base_alt_m'")
            rings.append({
                "group": str(ring.get("group", f"ring{ridx}")),
                "pattern": pattern,
                "radius_km": _as_number("uav", f"ring{ridx}.radius_km", radius),
                "base_alt_m": _as_number("uav", f"ring{ridx}.base_alt_m", alt),
            })
        out["rings"] = rings
    return out


def _parse_ais_live(raw):
    """Validate the live-AIS section: a bounding box + a fixed ship set.

    The API key is deliberately not stored here (it comes from --ais-live)
    so no secret is committed to the repo.
    """
    if not isinstance(raw, dict):
        _fail("ais_live", "must be a mapping")
    out = {}
    if "bbox" in raw:
        bb = raw["bbox"]
        if not isinstance(bb, list) or len(bb) != 4:
            _fail("ais_live", "bbox must be [lon1, lat1, lon2, lat2]")
        nums = [_as_number("ais_live", f"bbox[{i}]", v)
                for i, v in enumerate(bb)]
        out["bbox"] = [[nums[0], nums[1]], [nums[2], nums[3]]]
    if "ships" in raw:
        ships_raw = raw["ships"]
        if not isinstance(ships_raw, list) or not ships_raw:
            _fail("ais_live", "'ships' must be a non-empty list")
        ships = []
        for i, s in enumerate(ships_raw):
            if not isinstance(s, dict):
                _fail("ais_live", f"ship #{i} must be a mapping")
            if "lat" not in s or "lon" not in s:
                _fail("ais_live", f"ship #{i} needs 'lat' and 'lon'")
            ships.append({
                "mmsi": s.get("mmsi"),
                "name": str(s.get("name", s.get("mmsi", f"ship{i}"))),
                "lat": _as_number("ais_live", f"ship{i}.lat", s["lat"]),
                "lon": _as_number("ais_live", f"ship{i}.lon", s["lon"]),
                "sog_kn": _as_number("ais_live", f"ship{i}.sog_kn",
                                     s.get("sog_kn", 0.0)),
                "cog_deg": _as_number("ais_live", f"ship{i}.cog_deg",
                                      s.get("cog_deg", 0.0)),
            })
        out["ships"] = ships
    return out


def load_nodes_config(path):
    """Load and validate a node-config YAML file.

    Returns a dict with keys ``ground_stations`` / ``ship_routes`` / ``uav`` /
    ``ais_live``; a key is ``None`` when its section is absent so the caller can
    fall back to the corresponding built-in default independently.
    """
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise ConfigError(
            "PyYAML is required for --config; install it or omit --config") from exc

    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path!r}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path!r}: {exc}") from exc

    if doc is None:
        doc = {}
    if not isinstance(doc, dict):
        raise ConfigError(f"top level of {path!r} must be a mapping")

    return {
        "ground_stations": (_parse_ground_stations(doc["ground_stations"])
                            if "ground_stations" in doc else None),
        "ship_routes": (_parse_ship_routes(doc["ship_routes"])
                        if "ship_routes" in doc else None),
        "uav": _parse_uav(doc["uav"]) if "uav" in doc else None,
        "ais_live": (_parse_ais_live(doc["ais_live"])
                     if "ais_live" in doc else None),
    }
