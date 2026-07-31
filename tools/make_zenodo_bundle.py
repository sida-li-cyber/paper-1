#!/usr/bin/env python3
"""Build a Zenodo-uploadable bundle (zip) for the dayilixiang-v4 platform.

Produces two artifacts under ``dist/``:

  * ``dayilixiang-v4-software-vX.Y.Z.zip``  -- source snapshot (no data, no caches)
  * ``dayilixiang-v4-data-vX.Y.Z.zip``      -- validation datasets (TLE / DWD / measurements)

Rationale for splitting: Zenodo lets you attach multiple files to one record, but
keeping software and data as separate zips makes size review easy and lets you
(optionally) publish the dataset as its own citable record.

Usage:
    python tools/make_zenodo_bundle.py                 # version from CITATION.cff
    python tools/make_zenodo_bundle.py --version 1.0.0
    python tools/make_zenodo_bundle.py --software-only # skip the (large) data zip
    python tools/make_zenodo_bundle.py --dry-run       # list files without zipping

Only the Python standard library is used. Output is ASCII-only (Windows GBK safe).
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Directories / patterns never shipped (caches, venvs, big upstream blobs).
EXCLUDE_DIRS = {
    "__pycache__", ".git", ".venv", "venv", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build", ".idea", ".vscode",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo"}

# Software snapshot: what actually reproduces the experiments.
SOFTWARE_TOPLEVEL = [
    "hypatia-master/satviz",   # sim core + front end (js/, static_html/)
    "realtime_backend",        # FastAPI + WebSocket backend
    "tools",                   # reproduction + validation CLI
    "tests",                   # test suite
    "docs",                    # validation reports + figures
    "requirements.txt",
    "Dockerfile",
    "README.md",
    "GUIDE.md",
    "VERSIONS.md",
    "ROADMAP.md",
    "CITATION.cff",
    "LICENSE",
    "zenodo-metadata.json",
]

# Validation datasets (the citable data artifact).
DATA_TOPLEVEL = [
    "data",
]


def read_version() -> str:
    cff = ROOT / "CITATION.cff"
    if cff.exists():
        m = re.search(r"^version:\s*(\S+)", cff.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "0.0.0"


def _iter_files(base: Path):
    """Yield (abs_path, arcname) for every shippable file under base."""
    if base.is_file():
        yield base, base.name
        return
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        parts = set(rel.parts)
        if parts & EXCLUDE_DIRS:
            continue
        if p.suffix in EXCLUDE_SUFFIX:
            continue
        yield p, rel.as_posix()


def build_zip(out: Path, toplevels: list[str], dry_run: bool) -> int:
    count = 0
    total_bytes = 0
    zf = None if dry_run else zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
    try:
        for top in toplevels:
            base = ROOT / top
            if not base.exists():
                print(f"  [skip] missing: {top}")
                continue
            for abs_path, arcname in _iter_files(base):
                size = abs_path.stat().st_size
                count += 1
                total_bytes += size
                if dry_run:
                    print(f"  {arcname}  ({size:,} B)")
                else:
                    zf.write(abs_path, arcname)
    finally:
        if zf is not None:
            zf.close()
    if not dry_run:
        print(f"  -> {out.name}: {count} files, "
              f"{total_bytes / 1e6:.1f} MB raw, "
              f"{out.stat().st_size / 1e6:.1f} MB zipped")
    else:
        print(f"  [dry-run] {count} files, {total_bytes / 1e6:.1f} MB total")
    return count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default=None, help="release version (default: from CITATION.cff)")
    ap.add_argument("--software-only", action="store_true", help="skip the data zip")
    ap.add_argument("--dry-run", action="store_true", help="list files without writing zips")
    args = ap.parse_args()

    version = args.version or read_version()
    dist = ROOT / "dist"
    if not args.dry_run:
        dist.mkdir(exist_ok=True)

    print(f"=== Zenodo bundle builder  (version {version}) ===")

    sw = dist / f"dayilixiang-v4-software-v{version}.zip"
    print(f"\n[1/2] Software snapshot")
    build_zip(sw, SOFTWARE_TOPLEVEL, args.dry_run)

    if not args.software_only:
        data = dist / f"dayilixiang-v4-data-v{version}.zip"
        print(f"\n[2/2] Validation datasets")
        build_zip(data, DATA_TOPLEVEL, args.dry_run)
    else:
        print("\n[2/2] Validation datasets -- skipped (--software-only)")

    print("\nDone. Next: upload the zip(s) at https://zenodo.org "
          "(see docs/zenodo-upload-guide.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
