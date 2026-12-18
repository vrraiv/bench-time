"""Compare a restore test's parsed tables with the working copy (scripts/backup.sh restore-test).

    uv run python scripts/compare_processed.py <working data/processed> <restored data/processed>

For every Parquet file under the working folder that `courtdelay fetch <source> --no-fetch` writes,
compares the row count with the restored copy. Skipped: `derived/` and `links/` (written by
`courtdelay build`) and the pilot tables (`*_pilot.parquet`, `s12/cost_entries.parquet`, written
by `courtdelay pilot-costs` and `pilot-representation`).

Fails (exit 1) when a restored table has fewer rows than the working copy, or a current table is
missing: the backup could not rebuild the data. Only warns when the restored table has more rows
(the working copy was parsed before the latest fetches, e.g. dockets between monthly re-parses)
or when the missing working table is older than the rest of its folder (a leftover the current
code no longer writes).
"""

from __future__ import annotations

import sys
from pathlib import Path

import polars as pl

SKIP = {"derived", "links"}
SKIP_FILES = {"s12/cost_entries.parquet"}


def rows(path: Path) -> int:
    return pl.scan_parquet(path).select(pl.len()).collect().item()


def main(working: Path, restored: Path) -> int:
    checked = bad = warned = 0
    for f in sorted(working.rglob("*.parquet")):
        rel = f.relative_to(working)
        if rel.parts[0] in SKIP or f.stem.endswith("_pilot") or rel.as_posix() in SKIP_FILES:
            continue
        checked += 1
        want = rows(f)
        other = restored / rel
        if not other.exists():
            newest = max(p.stat().st_mtime for p in f.parent.glob("*.parquet"))
            if f.stat().st_mtime < newest - 86400:
                print(f"note     {rel}: not rebuilt; a leftover in the working copy")
                warned += 1
            else:
                print(f"MISSING  {rel}  (working copy: {want} rows)")
                bad += 1
            continue
        got = rows(other)
        if got < want:
            print(f"FEWER    {rel}  working {want} rows, restored {got}")
            bad += 1
        elif got > want:
            print(f"note     {rel}: restored {got} rows, working {want} (parsed earlier)")
            warned += 1
    print(f"{checked} tables compared: {bad} failed, {warned} notes")
    return 1 if bad or not checked else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
