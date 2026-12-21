"""Reserve time at other provincial courts of appeal, beside the Court of Appeal for Ontario.

The A2AJ folders taken on 2026-12-02 include four more courts of appeal: British Columbia
(BCCA), Nova Scotia (NSCA), Newfoundland and Labrador (NLCA) and Yukon (YKCA, whose decisions are
published by the British Columbia courts in the same layout). This module reads the hearing
date from each decision's header and compares time from hearing to decision with Ontario's.

``scan`` reads the decision texts (about 270 MB) and is run by hand
(``courtdelay pilot-appeal-benchmark``); it writes derived fields only (citation, dates,
flags) to data/processed/s3/appeal_courts_meta.parquet. The build reads that file.

Comparability. Courts differ in what they publish and how:

- British Columbia publishes many oral reasons given from the bench; Ontario publishes many
  short endorsements. The share of decisions released the day of the hearing is reported, and
  the comparison is among reserved decisions only (released at least one day after the
  hearing). That cut does not make the courts alike: it removes a fifth or more of British
  Columbia's decisions and about one in a hundred of Ontario's, so Ontario's endorsements
  released within days stay in and pull its quantiles down. A fairer comparison would keep
  full panel reasons only (by length, or by excluding endorsements and chambers decisions).
- A decision with no hearing date in its header (motions in writing, oral reasons whose header
  gives one date) is counted in ``n_decisions`` and in the parse rate, not in the quantiles.
- Published decisions only, and unofficial texts; hearing dates are read by rule.
"""

from __future__ import annotations

import logging
import re
from datetime import date

import numpy as np
import polars as pl

from courtdelay.common import paths
from courtdelay.estimate.reserve_time import _boot_quantile
from courtdelay.sources import s3_a2aj_decisions as s3

log = logging.getLogger(__name__)

OTHER_COURTS = ["BCCA", "NSCA", "NLCA", "YKCA"]
COURT_NAMES = {
    "ONCA": "Ontario",
    "BCCA": "British Columbia",
    "NSCA": "Nova Scotia",
    "NLCA": "Newfoundland and Labrador",
    "YKCA": "Yukon",
}
HEAD = 5000
# British Columbia and Yukon: the label, the place on the next line, then the date(s)
BC_HEARING_RE = re.compile(
    r"place\s+and\s+dates?\s+of\s+hearing\s*:?(.{0,400}?)"
    # stop at the next header label: the judgment line, the reasons line, or any other short
    # line that ends in a colon ("Written Submissions Received:", "Date of Judgment:")
    r"(?:place\s+and\s+dates?\s+of\s+judgment|written\s+reasons|reasons\s+for\s+judgment|"
    r"\n[^\n:]{2,60}:[ \t]*(?:\n|$)|$)",
    re.I | re.S,
)
# "27 January 2005", "3 and 4 March 2008": the day-first style of older British Columbia headers,
# which the shared date pattern does not read
DAY_FIRST_RE = re.compile(
    r"\b\d{1,2}(?:\s*(?:,|and|&|-|to)\s*\d{1,2})*\s+(?:" + s3._MONTHS_EN + r")\s*,?\s+\d{4}\b", re.I
)
ORAL_REASONS_RE = re.compile(
    r"oral\s+reasons\s+for\s+judgment|judgment\s+rendered\s*\(orally\)|oral\s+judgment|"
    r"orally\s+rendered|reasons\s+for\s+judgment\s*\(orally\)",
    re.I,
)
WRITTEN_ONLY_RE = re.compile(
    r"written\s+(?:joint\s+)?(?:submissions?|statement)s?\s+(?:filed|received)|"
    r"(?:heard|decided)\s+in\s+writing|motion\s+in\s+writing",
    re.I,
)
MIN_N = 20
MIN_READ_SHARE = 0.8
MAX_MISREAD_SHARE = 0.05
BIAS = (
    "published decisions only (A2AJ, unofficial texts); hearing date read by rule from the "
    "opening of the decision, last hearing day used; matters decided in writing left out; "
    "courts differ in which decisions they publish (oral reasons "
    "in British Columbia, endorsements in Ontario), so the comparison is among decisions "
    "released at least one day after the hearing, which removes far more of British Columbia's "
    "decisions than Ontario's and leaves Ontario's short endorsements in; no adjustment for "
    "the mix of appeals"
)


def header_fields(text: str | None, court: str) -> dict:
    """Hearing date(s), whether the reasons were oral, whether decided on written material."""
    res = {"hearing_last_date": None, "hearing_dates_n": 0, "oral_reasons": False, "written": False}
    if not text:
        return res
    head = text[:HEAD]
    dates: list[date] = []
    m = BC_HEARING_RE.search(head)
    if m:
        block = m.group(1)
        for d in s3.DATE_ANY_RE.findall(block):
            dates.extend(s3._parse_date(d if isinstance(d, str) else d[0]))
        for d in DAY_FIRST_RE.findall(block):
            dates.extend(s3._parse_date(d))
    if not dates:
        # the shared rules, on the opening of the decision only: its end is not searched, since
        # a "heard" there usually refers to some other proceeding
        r = s3.parse_header(text, court, tail="")
        if r["hearing_last_date"] is not None:
            dates = [r["hearing_last_date"]]
            res["hearing_dates_n"] = r["hearing_dates_n"]
    if dates:
        res["hearing_last_date"] = max(dates)
        res["hearing_dates_n"] = max(res["hearing_dates_n"], len(set(dates)))
    res["oral_reasons"] = bool(ORAL_REASONS_RE.search(head))
    res["written"] = bool(WRITTEN_ONLY_RE.search(head)) or bool(s3.WRITTEN_RE.search(head))
    return res


def scan(courts: list[str] | None = None) -> pl.DataFrame:
    """Read the cached decision texts of the other courts of appeal; derived fields only."""
    frames = []
    for court in courts or OTHER_COURTS:
        path, meta = s3._parquet_for(court)
        if path is None:
            log.warning("appeal benchmark: %s not cached; skipped", court)
            continue
        df = (
            pl.scan_parquet(path)
            .select("citation_en", "document_date_en", "unofficial_text_en")
            .collect()
        )
        rows = []
        for cit, d, text in df.iter_rows():
            if d is None:
                continue
            f = header_fields(text, court)
            rows.append(
                {
                    "court": court,
                    "citation": cit,
                    "decision_date": d.date() if hasattr(d, "date") else d,
                    "has_text": bool(text),
                    **f,
                }
            )
        out = pl.DataFrame(
            rows,
            schema={
                "court": pl.String,
                "citation": pl.String,
                "decision_date": pl.Date,
                "has_text": pl.Boolean,
                "hearing_last_date": pl.Date,
                "hearing_dates_n": pl.Int64,
                "oral_reasons": pl.Boolean,
                "written": pl.Boolean,
            },
        ).with_columns(pl.lit(meta["fetched_at"][:10]).alias("fetched_at"))
        log.info(
            "appeal benchmark %s: %d decisions, hearing date read in %.1f%%",
            court,
            out.height,
            100 * out["hearing_last_date"].is_not_null().mean(),
        )
        frames.append(out)
    if not frames:
        return pl.DataFrame()
    all_ = pl.concat(frames).with_columns(
        (pl.col("decision_date") - pl.col("hearing_last_date"))
        .dt.total_days()
        .alias("reserve_days")
    )
    dest = paths.processed_dir() / "s3"
    dest.mkdir(exist_ok=True)
    all_.write_parquet(dest / "appeal_courts_meta.parquet")
    return all_


def onca_rows(meta: pl.DataFrame) -> pl.DataFrame:
    """Ontario's decisions from the main S3 table, in the same shape."""
    o = meta.filter((pl.col("court") == "ONCA") & pl.col("decision_date").is_not_null())
    return o.select(
        "court",
        pl.col("decision_date"),
        pl.col("hearing_last_date"),
        (pl.col("hearing_mode").fill_null("") == "written").alias("written"),
        # recomputed from the dates: the main table blanks a negative gap, which would hide
        # Ontario's misread dates from the rejected-date count
        (pl.col("decision_date") - pl.col("hearing_last_date"))
        .dt.total_days()
        .alias("reserve_days"),
    )


def by_court_year(other: pl.DataFrame, onca: pl.DataFrame, *, seed: int = 20261221) -> pl.DataFrame:
    d = pl.concat(
        [
            other.select("court", "decision_date", "hearing_last_date", "written", "reserve_days"),
            onca,
        ]
    ).with_columns(pl.col("decision_date").dt.year().alias("year"))
    rng = np.random.default_rng(seed)
    rows = []
    for (court, year), g in d.sort("court", "year").group_by(
        ["court", "year"], maintain_order=True
    ):
        # a matter decided on written material has no hearing-to-decision interval
        raw = g.filter(~pl.col("written"))["reserve_days"].drop_nulls().to_numpy().astype(float)
        r = raw[(raw >= 0) & (raw <= 3650)]  # a negative or ten-year gap is a misread date
        reserved = r[r >= 1]
        row = {
            "court": court,
            "court_name": COURT_NAMES.get(court, court),
            "year": int(year),
            "n_decisions": g.height,
            "hearing_date_read_share": float(g["hearing_last_date"].is_not_null().mean()),
            "written_share": float(g["written"].mean()),
            # read dates that cannot be right (after the decision, or ten years before it)
            "misread_share": float(1 - len(r) / len(raw)) if len(raw) else None,
            "n_with_reserve": int(len(r)),
            "same_day_share": float((r == 0).mean()) if len(r) >= MIN_N else None,
            "n_reserved": int(len(reserved)),
        }
        for q, name in ((0.5, "p50"), (0.75, "p75"), (0.9, "p90")):
            row[f"reserved_{name}_days"] = (
                float(np.quantile(reserved, q)) if len(reserved) >= MIN_N else None
            )
        row["reserved_p50_lo"] = row["reserved_p50_hi"] = None
        row["reserved_share_over_180d"] = None
        if len(reserved) >= MIN_N:
            row["reserved_p50_lo"], row["reserved_p50_hi"] = _boot_quantile(reserved, 0.5, rng, 300)
            row["reserved_share_over_180d"] = float((reserved > 180).mean())
        rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None).with_columns(
        # a court-year is shown only where most headers gave a hearing date (British Columbia
        # before 2009 used a layout the rules read in about a third of decisions)
        (
            (pl.col("hearing_date_read_share") >= MIN_READ_SHARE)
            & (pl.col("misread_share").fill_null(0) <= MAX_MISREAD_SHARE)
        ).alias("usable"),
        pl.lit(BIAS).alias("bias_statement"),
    )
