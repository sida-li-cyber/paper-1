"""Real TLE geometry provider for Starlink validation (P0.5 Stage 2).

Replaces the synthetic Walker-delta circular orbit with SGP4 propagation
of real historical TLEs from Space-Track. Provides the same interface as
the synthetic path in starlink_validation.py: given a timestamp and ground
station, returns (best_elevation, slant_range, sat_alt_km) for the
highest-elevation visible satellite.

Architecture:
  - TLEs are grouped by NORAD ID and sorted by epoch.
  - The measurement period is divided into weekly windows.
  - For each window, the best TLE per satellite (nearest epoch to window
    centre, within +/-14 days validity) is selected.
  - SatrecArray batch propagation gives all satellite ECI positions at
    each query time in one vectorised call.
  - Elevation is computed in ECEF (WGS84) for accuracy.

Usage (standalone test):
    python tools/real_geometry.py --tle data/tle_archive/starlink_2024-01_2024-03.tle
"""
from __future__ import annotations

import math
import os
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

# Ensure satviz modules are importable.
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "hypatia-master", "satviz")))

from sgp4.api import Satrec, SatrecArray, WGS72
from ephemeris import (
    eci_to_geodetic, geodetic_to_ecef, gmst_rad, datetime_to_jd,
    load_tle_file, WGS84_A, WGS84_E2,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EARTH_R_KM = 6371.0
LIGHT_KM_S = 299792.458
SGP4_VALIDITY_DAYS = 14.0   # max age of TLE for acceptable accuracy
WINDOW_DAYS = 7             # weekly grouping for TLE selection


# ---------------------------------------------------------------------------
# TLE archive management
# ---------------------------------------------------------------------------

class TLEArchive:
    """Indexed collection of historical TLEs grouped by satellite."""

    def __init__(self, tle_path: str):
        """Load a three-line (or two-line) TLE file and index by NORAD ID."""
        entries = load_tle_file(tle_path)
        # Group: norad_id -> list of (epoch_jd, satrec), sorted by epoch.
        self._by_id: dict[int, list[tuple[float, Satrec]]] = {}
        for name, satrec in entries:
            nid = satrec.satnum
            epoch_jd = satrec.jdsatepoch + satrec.jdsatepochF
            self._by_id.setdefault(nid, []).append((epoch_jd, satrec))

        # Sort each satellite's TLEs by epoch.
        for nid in self._by_id:
            self._by_id[nid].sort(key=lambda x: x[0])

        self.n_sats = len(self._by_id)
        self.n_records = sum(len(v) for v in self._by_id.values())

        # Global epoch range.
        all_epochs = [e for v in self._by_id.values() for e, _ in v]
        self.epoch_min = min(all_epochs) if all_epochs else 0.0
        self.epoch_max = max(all_epochs) if all_epochs else 0.0

    def best_satrec(self, norad_id: int, jd: float) -> Satrec | None:
        """Return the Satrec with epoch nearest to jd, within validity."""
        entries = self._by_id.get(norad_id)
        if not entries:
            return None
        # Binary search for nearest epoch.
        lo, hi = 0, len(entries) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if entries[mid][0] < jd:
                lo = mid + 1
            else:
                hi = mid
        # Check neighbours lo and lo-1.
        best = None
        best_dist = SGP4_VALIDITY_DAYS + 1.0
        for idx in (lo - 1, lo, lo + 1):
            if 0 <= idx < len(entries):
                dist = abs(entries[idx][0] - jd)
                if dist < best_dist:
                    best_dist = dist
                    best = entries[idx][1]
        if best_dist > SGP4_VALIDITY_DAYS:
            return None
        return best

    def active_satrecs(self, jd: float) -> list[Satrec]:
        """All satellites with a valid TLE near jd."""
        out = []
        for nid in self._by_id:
            sr = self.best_satrec(nid, jd)
            if sr is not None:
                out.append(sr)
        return out


# ---------------------------------------------------------------------------
# Geometry computation
# ---------------------------------------------------------------------------

def _elevation_from_ecef(sat_ecef_km, gs_lat_deg, gs_lon_deg, gs_alt_km):
    """Elevation (deg) of satellite from ground station, both in ECEF."""
    gs_ecef = np.array(geodetic_to_ecef(gs_lat_deg, gs_lon_deg, gs_alt_km))
    sat_ecef = np.asarray(sat_ecef_km)

    # Range vector.
    rho = sat_ecef - gs_ecef  # (..., 3)
    rho_norm = np.linalg.norm(rho, axis=-1)

    # Local ENU frame at ground station.
    lat_r = math.radians(gs_lat_deg)
    lon_r = math.radians(gs_lon_deg)
    sin_lat, cos_lat = math.sin(lat_r), math.cos(lat_r)
    sin_lon, cos_lon = math.sin(lon_r), math.cos(lon_r)

    # Up unit vector (WGS84 normal).
    up = np.array([cos_lat * cos_lon, cos_lat * sin_lon, sin_lat])

    # Elevation = arcsin(dot(rho_hat, up)).
    cos_zenith = np.sum(rho * up, axis=-1) / np.maximum(rho_norm, 1e-10)
    elev_rad = np.arcsin(np.clip(cos_zenith, -1.0, 1.0))
    return np.degrees(elev_rad)


def _eci_to_ecef_batch(r_eci_km, jd):
    """Rotate ECI positions (N,3) to ECEF at Julian date jd."""
    th = gmst_rad(jd)
    c, s = math.cos(th), math.sin(th)
    # Rotation matrix (z-axis only).
    x = c * r_eci_km[..., 0] + s * r_eci_km[..., 1]
    y = -s * r_eci_km[..., 0] + c * r_eci_km[..., 1]
    z = r_eci_km[..., 2]
    return np.stack([x, y, z], axis=-1)


class RealGeometryProvider:
    """SGP4-based real geometry for validation.

    Divides the timeline into weekly windows. For each window, selects the
    best TLE per satellite and builds a SatrecArray for batch propagation.
    """

    def __init__(self, tle_path: str, gs_lat_deg: float, gs_lon_deg: float,
                 gs_alt_km: float = 0.064, elev_mask_deg: float = 25.0):
        self.archive = TLEArchive(tle_path)
        self.gs_lat = gs_lat_deg
        self.gs_lon = gs_lon_deg
        self.gs_alt_km = gs_alt_km
        self.elev_mask = elev_mask_deg

        # Cache: window_start_jd -> (SatrecArray, sat_altitudes_km)
        self._window_cache: dict[float, tuple] = {}

        print("[real_geometry] loaded %d records, %d unique sats" %
              (self.archive.n_records, self.archive.n_sats))

    def _get_window(self, jd: float):
        """Get or build the SatrecArray for the window containing jd."""
        # Window start = floor to WINDOW_DAYS grid.
        w_start = math.floor(jd / WINDOW_DAYS) * WINDOW_DAYS
        if w_start in self._window_cache:
            return self._window_cache[w_start]

        w_center = w_start + WINDOW_DAYS / 2.0
        satrecs = self.archive.active_satrecs(w_center)
        if not satrecs:
            self._window_cache[w_start] = (None, None)
            return None, None

        sa = SatrecArray(satrecs)
        # Nominal altitudes (for reporting).
        alts = []
        for sr in satrecs:
            n_rad_s = sr.no_kozai / 60.0
            a = (398600.4418 / (n_rad_s ** 2)) ** (1.0 / 3.0)
            alts.append(a - EARTH_R_KM)
        alts = np.array(alts)

        self._window_cache[w_start] = (sa, alts)
        return sa, alts

    def query(self, dt_utc: datetime):
        """Compute best visible satellite geometry at a UTC datetime.

        Returns (best_elev_deg, slant_km, sat_alt_km) or (None, None, None)
        if no satellite is above the elevation mask.
        """
        jd = datetime_to_jd(dt_utc)
        sa, alts = self._get_window(jd)
        if sa is None:
            return None, None, None

        # Propagate all sats at this instant.
        jd_i = math.floor(jd - 0.5) + 0.5
        fr = jd - jd_i
        e, r, v = sa.sgp4(np.array([jd_i]), np.array([fr]))
        # SatrecArray returns (n_sats, n_times[, 3]); extract time index 0.
        e = np.array(e)[:, 0]       # (n_sats,)
        r = np.array(r)[:, 0, :]    # (n_sats, 3) km ECI/TEME

        # Filter out propagation errors.
        valid = (e == 0)
        if not np.any(valid):
            return None, None, None

        r_valid = r[valid]
        alts_valid = alts[valid]

        # ECI -> ECEF.
        r_ecef = _eci_to_ecef_batch(r_valid, jd)

        # Elevation from ground station.
        elevs = _elevation_from_ecef(
            r_ecef, self.gs_lat, self.gs_lon, self.gs_alt_km)

        # Best satellite above mask.
        above = elevs >= self.elev_mask
        if not np.any(above):
            return None, None, None

        # Among those above mask, pick highest elevation.
        elevs_masked = np.where(above, elevs, -999.0)
        best_idx = int(np.argmax(elevs_masked))
        best_elev = float(elevs[best_idx])

        # Slant range.
        gs_ecef = np.array(
            geodetic_to_ecef(self.gs_lat, self.gs_lon, self.gs_alt_km))
        slant = float(np.linalg.norm(r_ecef[best_idx] - gs_ecef))

        sat_alt = float(alts_valid[best_idx])
        return best_elev, slant, sat_alt

    def query_batch(self, timestamps_utc: list[datetime]):
        """Batch query for a list of UTC datetimes.

        Returns (elevs, slants, alts) as parallel lists (None where no vis).
        Fully vectorised: SGP4 batch + numpy broadcasting for geometry.
        """
        n = len(timestamps_utc)
        elevs = [None] * n
        slants = [None] * n
        sat_alts = [None] * n

        # Group indices by window.
        windows: dict[float, list[int]] = {}
        jds = np.empty(n)
        for i, dt in enumerate(timestamps_utc):
            jd = datetime_to_jd(dt)
            jds[i] = jd
            w = math.floor(jd / WINDOW_DAYS) * WINDOW_DAYS
            windows.setdefault(w, []).append(i)

        # Ground station ECEF and up vector (constant).
        gs_ecef = np.array(
            geodetic_to_ecef(self.gs_lat, self.gs_lon, self.gs_alt_km))
        lat_r = math.radians(self.gs_lat)
        lon_r = math.radians(self.gs_lon)
        up = np.array([math.cos(lat_r) * math.cos(lon_r),
                       math.cos(lat_r) * math.sin(lon_r),
                       math.sin(lat_r)])

        SUB_BATCH = 256  # timestamps per SGP4 call

        for w_start, indices in windows.items():
            sa, alts = self._get_window(jds[indices[0]])
            if sa is None:
                continue

            n_sats = len(alts)

            for batch_start in range(0, len(indices), SUB_BATCH):
                batch_idx = indices[batch_start:batch_start + SUB_BATCH]
                batch_jds = jds[batch_idx]
                nt = len(batch_jds)

                # SGP4 batch propagation.
                jd_i_arr = np.floor(batch_jds - 0.5) + 0.5
                fr_arr = batch_jds - jd_i_arr
                e, r, v = sa.sgp4(jd_i_arr, fr_arr)
                e = np.array(e)    # (n_sats, nt)
                r = np.array(r)    # (n_sats, nt, 3) ECI/TEME

                # --- Fully vectorised geometry ---

                # GMST for each timestamp (radians).
                d = batch_jds - 2451545.0
                gmst = np.radians((280.46061837 + 360.98564736629 * d) % 360.0)
                cos_g = np.cos(gmst)  # (nt,)
                sin_g = np.sin(gmst)  # (nt,)

                # ECI -> ECEF via z-rotation (broadcasting).
                # r shape: (n_sats, nt, 3)
                x_eci = r[:, :, 0]   # (n_sats, nt)
                y_eci = r[:, :, 1]
                z_eci = r[:, :, 2]
                x_ecef = cos_g[np.newaxis, :] * x_eci + sin_g[np.newaxis, :] * y_eci
                y_ecef = -sin_g[np.newaxis, :] * x_eci + cos_g[np.newaxis, :] * y_eci
                z_ecef = z_eci  # z unchanged by z-rotation

                # Range vectors: rho = sat_ecef - gs_ecef.
                rho_x = x_ecef - gs_ecef[0]  # (n_sats, nt)
                rho_y = y_ecef - gs_ecef[1]
                rho_z = z_ecef - gs_ecef[2]
                rho_norm = np.sqrt(rho_x**2 + rho_y**2 + rho_z**2)

                # Elevation: sin(elev) = dot(rho_hat, up).
                dot_up = (rho_x * up[0] + rho_y * up[1] + rho_z * up[2])
                sin_elev = dot_up / np.maximum(rho_norm, 1e-10)
                elev_deg = np.degrees(np.arcsin(np.clip(sin_elev, -1.0, 1.0)))
                # elev_deg shape: (n_sats, nt)

                # Mask: invalid SGP4 or below elevation mask.
                valid = (e == 0) & (elev_deg >= self.elev_mask)
                elev_masked = np.where(valid, elev_deg, -999.0)

                # Best satellite per timestamp (axis=0 -> max over sats).
                best_sat = np.argmax(elev_masked, axis=0)  # (nt,)
                best_elev_val = elev_masked[best_sat, np.arange(nt)]

                # Fill results for timestamps with a visible satellite.
                for ti in range(nt):
                    if best_elev_val[ti] <= -999.0:
                        continue
                    orig_i = batch_idx[ti]
                    si = best_sat[ti]
                    elevs[orig_i] = float(elev_deg[si, ti])
                    slants[orig_i] = float(rho_norm[si, ti])
                    sat_alts[orig_i] = float(alts[si])

        return elevs, slants, sat_alts


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Real geometry test")
    parser.add_argument("--tle", required=True, help="TLE archive file")
    parser.add_argument("--time", default="2024-01-15T12:00:00",
                        help="UTC timestamp to test (ISO format)")
    parser.add_argument("--gs-lat", type=float, default=52.28)
    parser.add_argument("--gs-lon", type=float, default=8.05)
    parser.add_argument("--elev-mask", type=float, default=25.0)
    args = parser.parse_args()

    prov = RealGeometryProvider(
        args.tle, args.gs_lat, args.gs_lon,
        elev_mask_deg=args.elev_mask)

    dt = datetime.fromisoformat(args.time).replace(tzinfo=timezone.utc)
    elev, slant, alt = prov.query(dt)
    print()
    print("Query: %s" % dt.isoformat())
    if elev is not None:
        print("  best elevation : %.2f deg" % elev)
        print("  slant range    : %.1f km" % slant)
        print("  sat altitude   : %.1f km" % alt)
        rtt = 2.0 * slant / LIGHT_KM_S * 1000.0
        print("  prop RTT       : %.2f ms" % rtt)
    else:
        print("  no satellite above %.1f deg mask" % args.elev_mask)


if __name__ == "__main__":
    main()
