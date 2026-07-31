"""Fetch historical Starlink TLEs from Space-Track.org (P0.5 Stage 2).

Downloads all Starlink TLE records covering the measurement period
(2024-01-11 to 2024-03-07) from Space-Track's tle_history class, then
consolidates them into a single TLE file suitable for SGP4 propagation.

Requirements:
  - A free Space-Track.org account (https://www.space-track.org/auth/login)
  - Python stdlib only (urllib, json, http.cookiejar)

Usage:
    python tools/fetch_historical_tle.py --identity EMAIL --password PASS
    python tools/fetch_historical_tle.py --identity EMAIL --password PASS --proxy http://127.0.0.1:9567

Output:
    data/tle_archive/starlink_2024-01_2024-03.tle  (three-line TLE format)

Rate limits (Space-Track API rules):
  - Max 300 queries per minute, max 1 query per 30 seconds for bulk downloads.
  - This script queries in weekly chunks with 35s sleep between requests.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASE_URL = "https://www.space-track.org"
LOGIN_URL = BASE_URL + "/ajaxauth/login"
QUERY_URL = BASE_URL + "/basicspacedata/query/class/gp_history"

# Measurement period from Starlink-on-the-Road dataset.
PERIOD_START = datetime(2024, 1, 10, tzinfo=timezone.utc)
PERIOD_END = datetime(2024, 3, 8, tzinfo=timezone.utc)

# Sampling strategy: one 1-day TLE snapshot every 14 days.
# SGP4 accuracy is good within +/-14 days of TLE epoch, so 14-day spacing
# gives continuous coverage with minimal download volume (~30K lines/sample).
SAMPLE_INTERVAL_DAYS = 14
WINDOW_DAYS = 1             # 1-day epoch window per sample

# Rate limiting: Space-Track requests <= 1 bulk query per 30s.
QUERY_SLEEP_S = 35

# Output path (relative to project root).
DEFAULT_OUTPUT = os.path.join(
    os.path.dirname(__file__), "..", "data", "tle_archive",
    "starlink_2024-01_2024-03.tle")


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------

class SpaceTrackSession:
    """Minimal Space-Track API session using urllib (no requests dep)."""

    def __init__(self, identity: str, password: str, proxy: str | None = None):
        self.identity = identity
        self.password = password
        self.cj = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.cj)]
        if proxy:
            handlers.append(urllib.request.ProxyHandler({
                "http": proxy, "https": proxy}))
        self.opener = urllib.request.build_opener(*handlers)
        self.opener.addheaders = [("User-Agent", "dayilixiang-v4/1.0")]
        self._logged_in = False

    def login(self):
        """Authenticate and store session cookies."""
        data = urllib.parse.urlencode({
            "identity": self.identity,
            "password": self.password,
        }).encode("ascii")
        req = urllib.request.Request(LOGIN_URL, data=data, method="POST")
        resp = self.opener.open(req, timeout=30)
        body = resp.read().decode("utf-8", errors="replace")
        # Space-Track returns empty or JSON on success, HTML error on failure.
        if "login" in body.lower() and "error" in body.lower():
            raise RuntimeError("Space-Track login failed: %s" % body[:200])
        self._logged_in = True
        print("[auth] login OK")

    def query_tle_chunk(self, start: datetime, end: datetime) -> str:
        """Query tle_history for Starlink objects with EPOCH in [start, end].

        Returns raw TLE text (three-line format).
        """
        if not self._logged_in:
            self.login()

        # Space-Track predicate filters:
        #   OBJECT_NAME/~~STARLINK  -> LIKE '%STARLINK%'
        #   EPOCH/start--end        -> range filter (inclusive)
        #   orderby/EPOCH           -> chronological
        #   format/tle              -> three-line TLE text
        epoch_range = "%s--%s" % (
            start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
        url = (QUERY_URL
               + "/OBJECT_NAME/~~STARLINK"
               + "/EPOCH/" + epoch_range
               + "/format/tle")

        req = urllib.request.Request(url, method="GET")
        try:
            resp = self.opener.open(req, timeout=120)
            return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                "Space-Track query failed (HTTP %d): %s" % (e.code, body))


# ---------------------------------------------------------------------------
# TLE parsing / deduplication
# ---------------------------------------------------------------------------

def parse_tle_blocks(text: str):
    """Parse three-line TLE text -> list of (name, line1, line2) tuples."""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines() if ln.strip()]
    blocks = []
    i = 0
    while i < len(lines):
        # Look for line1 (starts with "1 ") followed by line2 ("2 ").
        if (lines[i].startswith("1 ") and i + 1 < len(lines)
                and lines[i + 1].startswith("2 ")):
            # Check if preceding line is a name (not a "1 " or "2 " line).
            name = ""
            if i > 0 and not lines[i - 1].startswith(("1 ", "2 ")):
                name = lines[i - 1].strip()
            blocks.append((name, lines[i], lines[i + 1]))
            i += 2
        else:
            i += 1
    return blocks


def deduplicate_blocks(blocks):
    """Remove exact duplicate TLE entries (same line1+line2)."""
    seen = set()
    out = []
    for name, l1, l2 in blocks:
        key = (l1, l2)
        if key not in seen:
            seen.add(key)
            out.append((name, l1, l2))
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Fetch historical Starlink TLEs from Space-Track")
    parser.add_argument("--identity", required=True,
                        help="Space-Track account email")
    parser.add_argument("--password", required=True,
                        help="Space-Track account password")
    parser.add_argument("--proxy", default=None,
                        help="HTTP(S) proxy (e.g. http://127.0.0.1:9567)")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="Output TLE file path")
    parser.add_argument("--start", default=None,
                        help="Override start date (YYYY-MM-DD)")
    parser.add_argument("--end", default=None,
                        help="Override end date (YYYY-MM-DD)")
    parser.add_argument("--sleep", type=float, default=QUERY_SLEEP_S,
                        help="Seconds between queries (default 35)")
    args = parser.parse_args()

    start = (datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
             if args.start else PERIOD_START)
    end = (datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
           if args.end else PERIOD_END)

    output = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(output), exist_ok=True)

    print("Space-Track Historical TLE Fetcher")
    print("  period : %s -> %s" % (start.date(), end.date()))
    print("  output : %s" % output)
    print("  proxy  : %s" % (args.proxy or "(direct)"))
    print()

    # Build sample points: 1-day windows at 14-day intervals.
    chunks = []
    cur = start
    while cur < end:
        chunk_end = cur + timedelta(days=WINDOW_DAYS)
        chunks.append((cur, chunk_end))
        cur = cur + timedelta(days=SAMPLE_INTERVAL_DAYS)
    print("  samples: %d (every %d days, %d-day window)" %
          (len(chunks), SAMPLE_INTERVAL_DAYS, WINDOW_DAYS))
    print()

    # Connect.
    session = SpaceTrackSession(args.identity, args.password, args.proxy)
    session.login()

    # Fetch each chunk.
    all_blocks = []
    for idx, (cs, ce) in enumerate(chunks):
        print("  [%d/%d] %s -> %s ..." % (idx + 1, len(chunks),
                                          cs.date(), ce.date()), end=" ")
        sys.stdout.flush()
        text = session.query_tle_chunk(cs, ce)
        blocks = parse_tle_blocks(text)
        print("%d records" % len(blocks))
        all_blocks.extend(blocks)

        # Rate limit (skip sleep after last chunk).
        if idx < len(chunks) - 1:
            time.sleep(args.sleep)

    # Deduplicate and write.
    all_blocks = deduplicate_blocks(all_blocks)
    print()
    print("  total unique TLE records: %d" % len(all_blocks))

    # Count unique satellites.
    sat_ids = set()
    for _name, l1, _l2 in all_blocks:
        try:
            sat_ids.add(l1.split()[1])
        except (IndexError, ValueError):
            pass
    print("  unique satellites     : %d" % len(sat_ids))

    # Write three-line TLE file.
    with open(output, "w", encoding="ascii") as f:
        for name, l1, l2 in all_blocks:
            if name:
                f.write(name + "\n")
            else:
                # Synthesize name from NORAD ID.
                try:
                    nid = l1.split()[1]
                    f.write("STARLINK-%s\n" % nid)
                except (IndexError, ValueError):
                    f.write("UNKNOWN\n")
            f.write(l1 + "\n")
            f.write(l2 + "\n")

    print("  written to: %s" % output)
    size_kb = os.path.getsize(output) / 1024.0
    print("  file size : %.1f KB" % size_kb)
    print()
    print("DONE")


if __name__ == "__main__":
    main()
