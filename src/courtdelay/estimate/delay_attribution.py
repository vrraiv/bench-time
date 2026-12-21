"""Institutional-delay share in Charter s. 11(b) rulings (methods E7, pilot).

Population: Court of Appeal for Ontario decisions (S3) that deal with trial within a reasonable
time: at least ``MIN_MENTIONS`` references to s. 11(b) and a phrase such as "unreasonable
delay". Decisions whose header carries a publication-ban or sealing notice are dropped before
anything is read (project rule) and counted.

Two legal frameworks, and they do not record the same thing:

- *Morin* (to July 2016) sorts the time to trial into inherent, Crown, defence, institutional
  and neutral periods. Institutional delay (waiting for a courtroom or a judge) is itemised, so
  the institutional share = institutional months / total months is read directly.
- *Jordan* (from 8 July 2016) drops that sorting. A court computes total delay, subtracts
  defence delay (waived or caused) to get net delay, and compares net delay with a ceiling of
  18 months (provincial court) or 30 months (superior court). Net delay is everything the
  defence did not cause: the time any case needs, Crown delay, institutional delay and
  discrete exceptional events (an illness, the pandemic closures) together. Delay from
  exceptional events is then deducted before the comparison with the ceiling, which is why net
  delay can be over the ceiling without a stay. Institutional delay is not itemised, so net
  delay is only a loose upper bound on it. Cases already in the system in July 2016 are
  "transitional" and often report both.

Reading. Rules pick the candidate decisions and cut out the paragraphs that carry the delay
arithmetic (``passages``). The figures themselves are read by an AI assistant from those
paragraphs (``data/review/s11b_ai_readings.json``; one record per decision, keyed by neutral
citation, null where the decision does not state a figure). The reader saw excerpts, not whole
decisions: the outcome is "unclear" wherever the disposition paragraph was not among them, and
the few oldest decisions, which have no numbered paragraphs, gave no excerpt at all. A figure
the reader flagged as a combined Crown-and-institutional figure, or as covering one stage of
the case only, is counted but kept out of the institutional share. They have NOT been checked by a
person: ``reading_sheet`` writes a blank sheet for a hand-coded validation set, and agreement
is to be reported before any figure is used.

Selection: only cases where delay was litigated and then appealed, in one province's appeal
court. Nothing here describes delay in ordinary cases.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import polars as pl

from courtdelay.common import paths
from courtdelay.sources import s3_a2aj_decisions as s3

MIN_MENTIONS = 3
B11_RE = re.compile(r"\b11\s*\(\s*b\s*\)", re.I)
DELAY_RE = re.compile(
    r"unreasonable\s+delay|trial\s+within\s+a\s+reasonable\s+time|tried\s+within\s+a\s+reasonable",
    re.I,
)
BAN_RE = re.compile(
    r"publication\s+ban|non-publication|486\.\d|shall\s+not\s+be\s+published|WARNING|"
    r"sealing\s+order|sealed",
    re.I,
)
PARA_RE = re.compile(r"\n\s*(?=\[\d{1,3}\])")
KEY_RE = re.compile(
    r"months?\b|\bdays\b|delay|11\s*\(b\)|\bJordan\b|\bMorin\b|ceiling|\bstay(?:ed)?\b|"
    r"institutional|inherent|intake|waive|exceptional|transitional",
    re.I,
)
STRONG_RE = re.compile(
    r"(?:total|net|defence|crown|institutional|inherent|remaining|overall)\s+delay|"
    r"presumptive\s+ceiling|\d+(?:\.\d+)?\s+months",
    re.I,
)
NOT_CLEAN_RE = re.compile(
    r"combined|partial|stage\s+only|to\s+committal\s+only|intake\s+only", re.I
)
PASSAGE_CHARS = 7000
READINGS = "s11b_ai_readings.json"
FIELDS = [
    "total_delay_months",
    "defence_delay_months",
    "net_delay_months",
    "institutional_delay_months",
    "crown_delay_months",
    "inherent_delay_months",
    "exceptional_delay_months",
    "ceiling_months",
]
BIAS = (
    "Court of Appeal for Ontario decisions on s. 11(b) only: cases where delay was litigated and "
    "appealed, not ordinary cases; decisions under a publication ban or sealing notice are left "
    "out; figures read by an AI assistant from the paragraphs that state the delay, NOT yet "
    "checked against a hand-coded set; under Jordan (from July 2016) institutional delay is not "
    "itemised: net delay also holds inherent time, Crown delay and exceptional events, and is "
    "only a loose upper bound on it"
)


def candidates(courts: tuple[str, ...] = ("ONCA",)) -> pl.DataFrame:
    """Decisions that deal with s. 11(b), with the passages a reader needs. The ``passages``
    column holds decision text: internal use only, never written to a published or committed
    file."""
    rows = []
    for court in courts:
        path, _meta = s3._parquet_for(court)
        if path is None:
            continue
        df = (
            pl.scan_parquet(path)
            .select("citation_en", "document_date_en", "url_en", "unofficial_text_en")
            .collect()
        )
        for cit, d, url, text in df.iter_rows():
            if not text or d is None:
                continue
            n11 = len(B11_RE.findall(text))
            if n11 < MIN_MENTIONS or not DELAY_RE.search(text):
                continue
            rows.append(
                {
                    "court": court,
                    "citation": cit,
                    "decision_date": d.date() if hasattr(d, "date") else d,
                    "url": url,
                    "n_mentions": n11,
                    "restricted": bool(BAN_RE.search(text[:3000])),
                    "mentions_jordan": len(re.findall(r"\bJordan\b", text)),
                    "mentions_morin": len(re.findall(r"\bMorin\b", text)),
                    "says_institutional_delay": bool(
                        re.search(r"institutional\s+delay", text, re.I)
                    ),
                    "says_net_delay": bool(re.search(r"net\s+delay", text, re.I)),
                    "passages": passages(text),
                }
            )
    return pl.DataFrame(rows, infer_schema_length=None).sort("decision_date")


def passages(text: str, limit: int = PASSAGE_CHARS) -> str:
    """The numbered paragraphs that carry the delay arithmetic, in order, up to ``limit``
    characters; paragraphs that state a period or a named kind of delay are taken first."""
    paras = [p.strip() for p in PARA_RE.split(text) if p.strip()]
    body = [p for p in paras if re.match(r"\[\d{1,3}\]", p)]
    scored = [
        (2 if STRONG_RE.search(p) else 1, i, p) for i, p in enumerate(body) if KEY_RE.search(p)
    ]
    chosen, used = set(), 0
    for _score, i, p in sorted(scored, key=lambda t: (-t[0], t[1])):
        if used + len(p) > limit:
            continue
        chosen.add(i)
        used += len(p)
    return "\n".join(body[i] for i in sorted(chosen))


def load_readings(folder: Path | None = None) -> pl.DataFrame | None:
    f = (folder or paths.data_dir() / "review") / READINGS
    if not f.exists():
        return None
    recs = json.loads(f.read_text(encoding="utf-8"))
    schema = {
        "citation": pl.String,
        "is_11b_ruling": pl.Boolean,
        "framework": pl.String,
        "trial_court": pl.String,
        "outcome": pl.String,
        "confidence": pl.String,
        **dict.fromkeys(FIELDS, pl.Float64),
    }
    rows = [
        {
            **{k: r.get(k) for k in schema},
            # the reader's note says when the institutional figure is not a clean one: a single
            # Crown-and-institutional figure, or one stage of the case only. The note itself is
            # not carried into any table.
            "institutional_unclean": bool(NOT_CLEAN_RE.search(r.get("notes") or "")),
        }
        for r in recs
    ]
    return pl.DataFrame(rows, schema={**schema, "institutional_unclean": pl.Boolean})


def _q(x: np.ndarray, q: float) -> float | None:
    return float(np.quantile(x, q)) if len(x) >= 10 else None


def summary(cand: pl.DataFrame, readings: pl.DataFrame | None) -> pl.DataFrame:
    """Counts by period, and where readings exist the distribution of delay and of its shares.
    A distribution needs at least 10 decisions that state the figure."""
    c = cand.drop("passages", strict=False).with_columns(
        pl.when(pl.col("decision_date") < pl.date(2016, 7, 8))
        .then(pl.lit("to July 2016 (Morin)"))
        .when(pl.col("decision_date").dt.year() <= 2019)
        .then(pl.lit("July 2016 to 2019 (Jordan, transitional cases)"))
        .otherwise(pl.lit("2020 on (Jordan)"))
        .alias("period")
    )
    if readings is not None:
        if readings["citation"].n_unique() != readings.height:
            raise ValueError("s. 11(b) readings: a citation appears more than once")
        c = c.join(readings, on="citation", how="left")
    rows = []
    order = [
        "to July 2016 (Morin)",
        "July 2016 to 2019 (Jordan, transitional cases)",
        "2020 on (Jordan)",
    ]
    for period in order:
        g = c.filter(pl.col("period") == period)
        open_ = g.filter(~pl.col("restricted"))
        row = {
            "period": period,
            "n_decisions": g.height,
            "n_restricted_dropped": g.height - open_.height,
            "n_open": open_.height,
            "says_institutional_delay_share": float(open_["says_institutional_delay"].mean())
            if open_.height
            else None,
            "says_net_delay_share": float(open_["says_net_delay"].mean()) if open_.height else None,
        }
        stats = (
            "n_read",
            "n_rulings",
            "n_total_stated",
            "total_p25",
            "total_p50",
            "total_p75",
            "n_defence_stated",
            "defence_share_p50",
            "n_net_stated",
            "net_p50",
            "n_net_and_ceiling_stated",
            "net_over_ceiling_share",
            "n_institutional_stated",
            "n_institutional_combined_or_partial",
            "institutional_share_p25",
            "institutional_share_p50",
            "institutional_share_p75",
            "n_outcome_known",
            "stay_share",
        )
        row.update(dict.fromkeys(stats))
        if readings is not None and open_.height:
            r = open_.filter(pl.col("is_11b_ruling").is_not_null())
            rul = r.filter(pl.col("is_11b_ruling"))
            row["n_read"], row["n_rulings"] = r.height, rul.height
            tot = rul.filter(pl.col("total_delay_months") > 0)
            t = tot["total_delay_months"].to_numpy()
            row["n_total_stated"] = len(t)
            row["total_p25"], row["total_p50"], row["total_p75"] = (
                _q(t, 0.25),
                _q(t, 0.5),
                _q(t, 0.75),
            )
            d = tot.filter(pl.col("defence_delay_months").is_not_null())
            row["n_defence_stated"] = d.height
            row["defence_share_p50"] = _q(
                (d["defence_delay_months"] / d["total_delay_months"]).to_numpy(), 0.5
            )
            n = rul.filter(pl.col("net_delay_months").is_not_null())
            row["n_net_stated"] = n.height
            row["net_p50"] = _q(n["net_delay_months"].to_numpy(), 0.5)
            nc = n.filter(pl.col("ceiling_months").is_not_null())
            row["n_net_and_ceiling_stated"] = nc.height
            if nc.height >= 10:
                row["net_over_ceiling_share"] = float(
                    (nc["net_delay_months"] > nc["ceiling_months"]).mean()
                )
            stated = tot.filter(pl.col("institutional_delay_months").is_not_null())
            i = stated.filter(~pl.col("institutional_unclean"))
            row["n_institutional_combined_or_partial"] = stated.height - i.height
            s = (i["institutional_delay_months"] / i["total_delay_months"]).to_numpy()
            row["n_institutional_stated"] = len(s)
            (
                row["institutional_share_p25"],
                row["institutional_share_p50"],
                row["institutional_share_p75"],
            ) = (_q(s, 0.25), _q(s, 0.5), _q(s, 0.75))
            known = rul.filter(pl.col("outcome").is_in(["stay", "no_stay"]))
            row["n_outcome_known"] = known.height
            if known.height >= 10:
                row["stay_share"] = float((known["outcome"] == "stay").mean())
        rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None).with_columns(
        pl.lit(BIAS).alias("bias_statement")
    )


def reading_sheet(cand: pl.DataFrame, n: int = 60, seed: int = 20261221) -> pl.DataFrame:
    """A blank sheet for hand-coding: a seeded sample of unrestricted decisions, spread over the
    three periods, with the court's own link and empty columns. It carries no AI reading."""
    c = cand.filter(~pl.col("restricted")).with_columns(
        pl.when(pl.col("decision_date") < pl.date(2016, 7, 8))
        .then(0)
        .when(pl.col("decision_date").dt.year() <= 2019)
        .then(1)
        .otherwise(2)
        .alias("stratum")
    )
    per = n // 3
    parts = [
        g.sample(n=min(per, g.height), seed=seed + k, shuffle=True)
        for k, g in enumerate(c.partition_by("stratum", maintain_order=True))
    ]
    out = pl.concat(parts).sort("decision_date").select("citation", "decision_date", "url")
    blanks = ["is_11b_ruling", "framework", "trial_court", *FIELDS, "outcome", "notes"]
    return out.with_columns([pl.lit(None, dtype=pl.String).alias(b) for b in blanks])


def run_pilot() -> dict:
    """Select the decisions (no requests), write the derived candidate table without any text,
    and write the blank hand-coding sheet unless one already exists (it may be half filled)."""
    cand = candidates()
    dest = paths.processed_dir() / "s3"
    dest.mkdir(exist_ok=True)
    cand.drop("passages").write_parquet(dest / "s11b_candidates.parquet")
    review = paths.data_dir() / "review"
    review.mkdir(exist_ok=True)
    sheet = review / "s11b_reading_sheet.csv"
    wrote = False
    if not sheet.exists():
        reading_sheet(cand).write_csv(sheet)
        wrote = True
    return {
        "candidates": cand.height,
        "restricted_dropped": int(cand["restricted"].sum()),
        "reading_sheet": str(sheet),
        "reading_sheet_written": wrote,
        "ai_readings_present": (review / READINGS).exists(),
    }
