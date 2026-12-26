"""Size of the local data folder by source, for the preview site's "Data storage" page.

    uv run --no-sync python scripts/storage_inventory.py

Writes site/src/review-data/storage_inventory.csv. The preview is built on GitHub, which cannot
see data/, so the page shows this snapshot; scripts/push_review_data.sh
reruns this script before it uploads. Only folder totals are written: no file names or contents.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
from collections import defaultdict
from pathlib import Path

from courtdelay.common import paths

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "src" / "review-data" / "storage_inventory.csv"

# folder prefix under data/raw and data/processed -> label (names as on the Sources page)
SOURCES = {
    "s1": "S1 StatCan criminal court survey",
    "s2": "S2 StatCan civil court survey",
    "s3": "S3 A2AJ decisions",
    "s4": "S4 Refugee Law Lab dockets",
    "s5": "S5 Supreme Court statistics",
    "s6": "S6 ONCA Annual Report",
    "s7": "S7 Ontario Court of Justice statistics",
    "s8": "S8 Federal court workload tables",
    "s9": "S9 Judges and vacancies",
    "s10": "S10 and S11 Federal Court and FCA dockets",
    "s12": "S12 Tax Court dockets",
    "s13": "S13 Supreme Court case information",
}
# everything else under data/, so that the rows add up to the whole folder
OTHER = {
    "manifest.jsonl": "Request log",
    "manifest.d": "Request log",
    ".last_backup": "Backup marker",
    "raw/refresh_log.jsonl": "Refresh logs",
    "raw/refresh_logs": "Refresh logs",
    "raw/verify": "Source verification responses",
    "processed/derived": "Derived tables (across sources)",
    "processed/links": "Linked records (across sources)",
    "review": "Review working files",
}


def classify(relative: Path) -> tuple[str, str, str]:
    """(kind, label, stage) for a file path relative to data/."""
    parts = relative.parts
    stage = parts[0] if len(parts) > 1 and parts[0] in ("raw", "processed") else "other"
    if stage != "other":
        prefix = parts[1].split("_", 1)[0]
        if prefix in SOURCES:
            return "source", SOURCES[prefix], stage
    for key in ("/".join(parts[:2]), parts[0]):
        if key in OTHER:
            return "other", OTHER[key], stage
    return "other", "Unclassified", stage


def inventory(data: Path) -> list[dict]:
    totals: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for folder, _, names in os.walk(data):
        for name in names:
            path = Path(folder) / name
            kind, label, stage = classify(path.relative_to(data))
            row = totals[(kind, label)]
            row[f"{stage}_files"] += 1
            row[f"{stage}_bytes"] += path.stat().st_size
    measured = dt.date.today().isoformat()
    columns = [f"{s}_{m}" for s in ("raw", "processed", "other") for m in ("files", "bytes")]
    rows = [
        {"kind": kind, "label": label, **{c: row[c] for c in columns}, "measured_on": measured}
        for (kind, label), row in totals.items()
    ]
    return sorted(rows, key=lambda r: -sum(r[c] for c in columns if c.endswith("_bytes")))


def main() -> None:
    data = paths.data_dir()
    if not (data / "raw").is_dir():  # e.g. the automation worktree, which has no data of its own
        raise SystemExit(f"no raw data under {data}; set COURTDELAY_DATA_DIR")
    rows = inventory(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    total = sum(v for r in rows for k, v in r.items() if k.endswith("_bytes"))
    print(f"{OUT.relative_to(ROOT)}: {len(rows)} rows, {total / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
