"""Decision-to-docket linkage: join published decisions (S3) to court files (S10, later S4/S12).

A decision cites one or more court file numbers; a court file may produce many decisions (motions,
costs, the final judgment). The link is therefore kept at the grain *decision x file number*, and
each linked pair is then matched to the docket's own recorded entries:

* ``entry_match``    is there a judgment or order entry on (or within 7 days of) the decision date?
* ``decision_is_final``  the Registry's final-decision marker falls within 7 days of the decision
  date: the decision ended the file (otherwise it is interlocutory or a later costs ruling)
* ``hearing_match``  is there a recorded hearing entry on the decision's stated hearing dates?

Neither source overwrites the other: the output records agreement categories. Match rates are
reported against the docket *frame* (census strata only); a decision citing a file outside the
frame is ``out_of_frame``, never a miss. Sampled strata (FC immigration) are ``sample_frame``.

Per-decision rows stay in data/processed/links/ (never published); only aggregate match rates are
written as a derived table. No judge names and no party names are carried.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import polars as pl

FC_KEY_RE = re.compile(r"^(\d{2}-)?([A-Z]{1,4})-0*(\d{1,6})-(\d{2})$")

# hearing entries that are not a hearing of the proceeding itself
CONFERENCE_RE = r"conference|mediation|meeting|neutral evaluation|next steps"


def normalise_fc_key(raw: str | None) -> str | None:
    """'t-0123-19 ' -> 'T-123-19'. Returns None for truncated or malformed numbers. Numbers in the
    FCA's 'yy-A-n' form (motions before an appeal exists) have no docket in the census."""
    if not raw:
        return None
    m = FC_KEY_RE.match(raw.strip().upper().replace(" ", ""))
    if not m or m.group(1):
        return None
    return f"{m.group(2)}-{int(m.group(3))}-{m.group(4)}"


def key_year(key: str) -> int:
    yy = int(key.rsplit("-", 1)[1])
    return 2000 + yy if yy <= 40 else 1900 + yy


def decision_keys(
    meta: pl.DataFrame, courts: list[str], normalise: Callable[[str | None], str | None]
) -> pl.DataFrame:
    """One row per decision x cited file number, with a normalised key (null when malformed)."""
    d = (
        meta.filter(pl.col("court").is_in(courts))
        .with_columns(pl.coalesce("citation_en", "citation_fr").alias("decision_id"))
        .filter(pl.col("decision_id").is_not_null())
        .unique("decision_id", keep="first", maintain_order=True)
        .select(
            "decision_id",
            "court",
            "decision_date",
            "hearing_date",
            "hearing_last_date",
            "hearing_mode",
            "file_numbers",
        )
    )
    out = (
        d.with_columns(pl.col("file_numbers").str.split(";").alias("file_raw"))
        .with_columns(pl.col("file_raw").list.len().fill_null(0).alias("n_files_cited"))
        .explode("file_raw")
        .with_columns(
            pl.col("file_raw").map_elements(normalise, return_dtype=pl.String).alias("key")
        )
        .unique(["decision_id", "key"], keep="first", maintain_order=True)
        .drop("file_numbers")
    )
    return out


def fc_key_parts(key: str) -> tuple[str, int]:
    """'T-123-19' -> ('T', 2019)."""
    return key.split("-", 1)[0], key_year(key)


TCC_KEY_RE = re.compile(r"^(\d{4}|\d{2})-(\d{1,6})\(([A-Z]{2,4})\)(G|I|APP)?$")


def normalise_tcc_key(raw: str | None) -> str | None:
    """'2019-0123 (it) g' -> '2019-123(IT)G'. None when malformed."""
    if not raw:
        return None
    m = TCC_KEY_RE.match(raw.strip().upper().replace(" ", ""))
    if not m:
        return None
    year = m.group(1) if len(m.group(1)) == 4 else f"19{m.group(1)}"  # two digits: 1990s
    return f"{year}-{int(m.group(2))}({m.group(3)}){m.group(4) or ''}"


def tcc_key_parts(key: str) -> tuple[str, int]:
    """'2019-123(IT)G' -> ('TCC', 2019): Tax Court numbers carry the year first."""
    return "TCC", int(key[:4])


def _frame_status(key: str | None, census: dict, sample: dict, key_parts) -> str:
    if key is None:
        return "bad_key"
    prefix, year = key_parts(key)
    if prefix in census and census[prefix][0] <= year <= census[prefix][1]:
        return "in_frame"
    if prefix in sample and sample[prefix][0] <= year <= sample[prefix][1]:
        return "sample_frame"
    return "out_of_frame"


def _nearest(pairs: pl.DataFrame, events: pl.DataFrame, on: str, name: str) -> pl.DataFrame:
    """For each (decision_id, key) the event on the same docket nearest to date ``on``.
    Returns decision_id, key, <name>_date, <name>_gap_days (event minus ``on``), extra columns."""
    j = (
        pairs.select("decision_id", "key", on)
        .filter(pl.col(on).is_not_null())
        .join(events, left_on="key", right_on="docket", how="inner")
        .with_columns((pl.col("entry_date") - pl.col(on)).dt.total_days().alias("gap"))
        .with_columns(pl.col("gap").abs().alias("absgap"))
        .sort(["decision_id", "key", "absgap", "gap"])
        .unique(["decision_id", "key"], keep="first", maintain_order=True)
    )
    extra = [c for c in events.columns if c not in ("docket", "entry_date")]
    return j.select(
        "decision_id",
        "key",
        pl.col("entry_date").alias(f"{name}_date"),
        pl.col("gap").alias(f"{name}_gap_days"),
        *[pl.col(c).alias(f"{name}_{c}") for c in extra],
    )


def _match_cat(gap: str) -> pl.Expr:
    return (
        pl.when(pl.col(gap).is_null())
        .then(pl.lit("none"))
        .when(pl.col(gap) == 0)
        .then(pl.lit("exact"))
        .when(pl.col(gap).abs() <= 7)
        .then(pl.lit("within_7d"))
        .otherwise(pl.lit("none"))
    )


def link_decisions(
    keys: pl.DataFrame,
    dockets: pl.DataFrame,
    entries: pl.DataFrame,
    *,
    census: dict[str, tuple[int, int]],
    sample: dict[str, tuple[int, int]] | None = None,
    dropped: pl.DataFrame | None = None,
    key_parts: Callable[[str], tuple[str, int]] = fc_key_parts,
) -> pl.DataFrame:
    """Left-join decision keys to dockets and match each linked pair to docket entries.

    ``status``: linked | sealed_dropped (file exists but we drop it) | in_frame_no_docket |
    sample_frame (file in a sampled stratum, not drawn) | out_of_frame | bad_key.
    """
    assert dockets["docket"].n_unique() == dockets.height, "docket ids must be unique"
    n0 = keys.height
    dk = dockets.select(
        pl.col("docket").alias("key"),
        pl.lit(True).alias("_has_docket"),
        "date_filed",
        "proceeding_type",
        "nature",
        "final_disposition_date",
        pl.col("hearing_date").alias("docket_first_hearing_date"),
        pl.col("judgment_date").alias("docket_first_judgment_date"),
    )
    sealed = set(dropped["docket"]) if dropped is not None else set()
    out = keys.join(dk, on="key", how="left")
    assert out.height == n0, "join must not duplicate decision rows"
    frame = [_frame_status(k, census, sample or {}, key_parts) for k in out["key"]]
    prefix = [key_parts(k)[0] if k is not None else None for k in out["key"]]
    out = out.with_columns(
        pl.Series("_frame", frame), pl.Series("prefix", prefix, dtype=pl.String)
    ).with_columns(
        pl.when(pl.col("_has_docket").fill_null(False))
        .then(pl.lit("linked"))
        .when(pl.col("key").is_in(list(sealed)))
        .then(pl.lit("sealed_dropped"))
        .when(pl.col("_frame") == "in_frame")
        .then(pl.lit("in_frame_no_docket"))
        .otherwise(pl.col("_frame"))
        .alias("status"),
        (pl.col("_frame") == "in_frame").alias("in_census_frame"),
    )

    linked = out.filter(pl.col("status") == "linked")
    # judgment or order entry nearest the decision date
    jo = entries.filter(pl.col("entry_type").is_in(["judgment", "order"])).select(
        "docket", "entry_date", "entry_type"
    )
    m_entry = _nearest(linked, jo, "decision_date", "entry")
    # the Registry's final-decision marker nearest the decision date (sources without the marker,
    # such as the Tax Court, leave decision_is_final null)
    if "is_final" in entries.columns:
        fin = entries.filter(pl.col("is_final")).select("docket", "entry_date")
    else:
        fin = entries.clear().select("docket", "entry_date")
    m_final = _nearest(linked, fin, "decision_date", "final")
    # recorded hearing entries: nearest to the decision's (last) hearing date
    he = entries.filter(pl.col("entry_type") == "hearing").select(
        "docket",
        "entry_date",
        pl.col("hearing_subject").fill_null("unspecified").alias("subject"),
    )
    m_hear = _nearest(linked, he, "hearing_last_date", "hearing")
    out = (
        out.join(m_entry, on=["decision_id", "key"], how="left")
        .join(m_final, on=["decision_id", "key"], how="left")
        .join(m_hear, on=["decision_id", "key"], how="left")
    )
    assert out.height == n0
    is_linked = pl.col("status") == "linked"
    out = out.with_columns(
        pl.when(is_linked).then(_match_cat("entry_gap_days")).alias("entry_match"),
        pl.when(is_linked & pl.col("hearing_last_date").is_not_null())
        .then(_match_cat("hearing_gap_days"))
        .alias("hearing_match"),
        pl.when(is_linked & pl.lit("is_final" in entries.columns))
        .then(pl.col("final_gap_days").abs().le(7).fill_null(False))
        .alias("decision_is_final"),
        pl.when(is_linked)
        .then(pl.col("hearing_subject").str.contains(CONFERENCE_RE).fill_null(False))
        .alias("hearing_entry_is_conference"),
        # the decision header's own dates are suspect when they precede the file
        (pl.col("hearing_date") < pl.col("date_filed")).alias("s3_hearing_before_filing"),
        (pl.col("hearing_last_date") < pl.col("date_filed")).alias("s3_last_hearing_before_filing"),
        (pl.col("decision_date") - pl.col("date_filed"))
        .dt.total_days()
        .alias("filing_to_decision_days"),
    )
    return out.drop("_has_docket", "_frame")


def match_rates(links: pl.DataFrame, min_n: int = 0) -> pl.DataFrame:
    """Aggregate match rates by court, file prefix and decision year (census frame only)."""
    f = links.filter(pl.col("in_census_frame")).with_columns(
        pl.col("decision_date").dt.year().alias("decision_year"),
    )
    lk = pl.col("status") == "linked"
    return (
        f.group_by("court", "prefix", "decision_year")
        .agg(
            pl.len().alias("n_decision_files"),
            lk.mean().alias("linked_share"),
            (pl.col("status") == "sealed_dropped").mean().alias("sealed_dropped_share"),
            (pl.col("status") == "in_frame_no_docket").mean().alias("no_docket_share"),
            (pl.col("entry_match") == "exact").sum().alias("_e0"),
            (pl.col("entry_match") != "none").sum().alias("_e7"),
            pl.col("hearing_match").is_not_null().sum().alias("n_with_hearing_date"),
            (pl.col("hearing_match") == "exact").sum().alias("_h0"),
            (pl.col("hearing_match").is_in(["exact", "within_7d"])).sum().alias("_h7"),
            lk.sum().alias("n_linked"),
        )
        .with_columns(
            (pl.col("_e0") / pl.col("n_linked")).alias("entry_exact_share"),
            (pl.col("_e7") / pl.col("n_linked")).alias("entry_within_7d_share"),
            (pl.col("_h0") / pl.col("n_with_hearing_date")).alias("hearing_exact_share"),
            (pl.col("_h7") / pl.col("n_with_hearing_date")).alias("hearing_within_7d_share"),
        )
        .drop("_e0", "_e7", "_h0", "_h7")
        .filter(pl.col("n_decision_files") >= min_n)  # published tables: no tiny cells
        .sort("court", "prefix", "decision_year")
    )


# -- Supreme Court leg of appeal chains ---------------------------------------------------------

SCC_FROM_FCA_RE = re.compile(r"on\s+appeal\s+from\s+the\s+federal\s+court\s+of\s+appeal", re.I)
SCC_APPEALED_JUDGMENT_RE = re.compile(
    r"(?:APPEALS?|POURVOIS?)\s+(?:from|contre)\s+.{0,80}?(?:judgments?|arr[êe]ts?)\s+(?:of|de)\s+"
    r"(?:the|la)\s+(?:Federal\s+Court\s+of\s+Appeal|Cour\s+d['’]appel\s+f[ée]d[ée]rale)"
    r".{0,400}?\b(\d{4})\s+(?:FCA|CAF)\s+(\d+)\b",
    re.I | re.S,
)
FCA_CITATION_RE = re.compile(r"^(\d{4}) FCA (\d+)$")


def scc_appeal_from_fca(
    text: str | None, cited: list[str] | None, decision_year: int
) -> tuple[str | None, str | None]:
    """For a Supreme Court decision on appeal from the Federal Court of Appeal, the neutral
    citation of the judgment appealed and how it was found: ``stated`` (the decision's own
    "APPEAL from a judgment of the Federal Court of Appeal ... 2019 FCA 123") or ``latest_cited``
    (the most recent FCA decision it cites; agrees with ``stated`` in 34 of 35 checked cases).
    (None, None) when the decision is not from the FCA or names no FCA judgment."""
    if not text or not SCC_FROM_FCA_RE.search(text):
        return None, None
    m = SCC_APPEALED_JUDGMENT_RE.search(text)
    if m:
        return f"{m.group(1)} FCA {int(m.group(2))}", "stated"
    best = None
    for c in cited or []:
        fm = FCA_CITATION_RE.match(c or "")
        if fm and int(fm.group(1)) <= decision_year:
            key = (int(fm.group(1)), int(fm.group(2)))
            best = max(best, key) if best else key
    return (f"{best[0]} FCA {best[1]}", "latest_cited") if best else (None, None)


# -- tribunal decision -> Federal Court immigration file (IRB file number in registry entries) --

#: an application for leave and judicial review must be filed within 15 days of notice of the
#: decision (60 days if the decision was made outside Canada; IRPA s. 72(2)(b)), and extensions
#: are granted; a filing up to this many days after the tribunal decision counts as plausible
IRB_PLAUSIBLE_MAX_DAYS = 75


def irb_links(dockets: pl.DataFrame, tribunals: pl.DataFrame) -> pl.DataFrame:
    """One row per Federal Court file x published IRB decision sharing an IRB file number.

    ``dockets``: docket, date_filed, irb_file_numbers (';'-joined). ``tribunals``: tribunal,
    citation_en, decision_date, file_numbers (';'-joined). ``gap_days`` = court filing date minus
    tribunal decision date; ``status`` is ``plausible`` (0 to IRB_PLAUSIBLE_MAX_DAYS days),
    ``filed_before_decision`` (the number names another stage or a related file) or
    ``filed_late`` (more than IRB_PLAUSIBLE_MAX_DAYS days)."""
    d = (
        dockets.select("docket", "date_filed", pl.col("irb_file_numbers").str.split(";").alias("k"))
        .explode("k")
        .drop_nulls("k")
    )
    t = (
        tribunals.select(
            "tribunal",
            pl.col("citation_en").alias("tribunal_citation"),
            pl.col("decision_date").alias("tribunal_decision_date"),
            pl.col("file_numbers").str.split(";").alias("k"),
        )
        .explode("k")
        .drop_nulls("k")
        .unique(["tribunal", "tribunal_citation", "k"])
    )
    j = d.join(t, on="k", how="inner").rename({"k": "irb_file"})
    return (
        j.with_columns(
            (pl.col("date_filed") - pl.col("tribunal_decision_date"))
            .dt.total_days()
            .alias("gap_days")
        )
        .with_columns(
            pl.when(pl.col("gap_days") < 0)
            .then(pl.lit("filed_before_decision"))
            .when(pl.col("gap_days") <= IRB_PLAUSIBLE_MAX_DAYS)
            .then(pl.lit("plausible"))
            .otherwise(pl.lit("filed_late"))
            .alias("status")
        )
        .unique(["docket", "tribunal", "tribunal_citation"])
        .sort("docket", "tribunal_decision_date")
    )


def irb_link_rates(dockets: pl.DataFrame, links: pl.DataFrame, year_col: str) -> pl.DataFrame:
    """Per filing year: files, share naming an IRB file, share linked to a published IRB decision
    (any status, and plausible only), by tribunal."""
    best = links.group_by("docket").agg(
        (pl.col("status") == "plausible").any().alias("plausible"),
        (pl.col("tribunal") == "RAD").any().alias("rad"),
        (pl.col("tribunal") != "RAD").any().alias("rpd"),
    )
    d = dockets.select("docket", year_col, "irb_file_numbers").join(best, on="docket", how="left")
    return (
        d.group_by(pl.col(year_col).alias("filing_year"))
        .agg(
            pl.len().alias("n_files"),
            pl.col("irb_file_numbers").is_not_null().mean().alias("names_irb_file_share"),
            pl.col("plausible").is_not_null().mean().alias("linked_share"),
            pl.col("plausible").fill_null(False).mean().alias("linked_plausible_share"),
            pl.col("rad").fill_null(False).sum().alias("n_linked_rad"),
            pl.col("rpd").fill_null(False).sum().alias("n_linked_rpd"),
        )
        .sort("filing_year")
    )


# -- Supreme Court decision -> Supreme Court case file (S13) --------------------------------


def scc_decision_case_links(meta: pl.DataFrame, cases: pl.DataFrame) -> pl.DataFrame:
    """One row per SCC decision x case number it states, joined to the S13 case file.

    ``date_agrees``: the decision date equals the case's judgment date or written-reasons date
    (reasons given after a judgment from the bench). ``status``: ``linked``, ``out_of_frame``
    (case numbered before the S13 frame) or ``no_case_page``."""
    lo = int(cases["case_no"].min())
    k = (
        meta.filter(pl.col("court") == "SCC")
        .select(
            pl.col("citation_en").alias("decision_id"),
            "decision_date",
            pl.col("file_numbers").str.extract_all(r"\b\d{5}\b").alias("case_no"),
        )
        .explode("case_no")
        .drop_nulls("case_no")
        .with_columns(pl.col("case_no").cast(pl.Int64))
        .unique(["decision_id", "case_no"])
    )
    c = cases.select(
        "case_no", "judgment_date", "written_reasons_date", "hearing_date"
    ).with_columns(pl.lit(True).alias("_in"))
    j = k.join(c, on="case_no", how="left")
    return j.with_columns(
        pl.when(pl.col("_in"))
        .then(pl.lit("linked"))
        .when(pl.col("case_no") < lo)
        .then(pl.lit("out_of_frame"))
        .otherwise(pl.lit("no_case_page"))
        .alias("status"),
        (
            (pl.col("decision_date") == pl.col("judgment_date"))
            | (pl.col("decision_date") == pl.col("written_reasons_date"))
        )
        .fill_null(False)
        .alias("date_agrees"),
    ).drop("_in")


# -- recovering links the file-number join misses (2026-12-02) -----------------------------

RECOVER_WINDOW_DAYS = 3


def recover_links(
    dockets: pl.DataFrame,
    keys: pl.DataFrame,
    meta: pl.DataFrame,
    linked: set[str],
    window: int = RECOVER_WINDOW_DAYS,
) -> pl.DataFrame:
    """Decisions for files that end in a judgment but have no decision citing their number in
    the header. Two rules, each requiring the decision date to fall within ``window`` days of
    the file's end date:

    * ``lead_file``: a decision on a file named in this file's last judgment entry (reasons for
      consolidated appeals are issued on the lead file);
    * ``body_text``: a decision that names this file anywhere in its text.

    ``dockets``: docket, final_disposition_type, final_disposition_date, judgment_named_files.
    ``keys``: decision_keys() output. ``meta``: decision_id-able S3 rows with text_file_numbers.
    ``linked``: dockets already linked by the header join (skipped)."""
    gap = dockets.filter(
        (pl.col("final_disposition_type") == "judgment") & ~pl.col("docket").is_in(list(linked))
    ).select("docket", "final_disposition_date", "judgment_named_files")
    lead = (
        gap.with_columns(pl.col("judgment_named_files").str.split(";").alias("key"))
        .explode("key")
        .drop_nulls("key")
        .join(keys.select("key", "decision_id", "decision_date"), on="key", how="inner")
        .with_columns(pl.lit("lead_file").alias("basis"))
        .drop("key")
    )
    body = (
        meta.filter(pl.col("court").is_in(["FC", "FCA"]))
        .with_columns(pl.coalesce("citation_en", "citation_fr").alias("decision_id"))
        .select(
            "decision_id",
            "decision_date",
            pl.col("text_file_numbers").str.split(";").alias("docket"),
        )
        .explode("docket")
        .join(gap, on="docket", how="inner")
        .with_columns(pl.lit("body_text").alias("basis"))
    )
    both = pl.concat(
        [
            x.select("docket", "decision_id", "decision_date", "final_disposition_date", "basis")
            for x in (lead, body)
        ]
    )
    return (
        both.with_columns(
            (pl.col("decision_date") - pl.col("final_disposition_date"))
            .dt.total_days()
            .alias("gap_days")
        )
        .filter(pl.col("gap_days").abs() <= window)
        # a decision found by both rules keeps both, e.g. "body_text;lead_file"
        .group_by("docket", "decision_id", "decision_date", "final_disposition_date", "gap_days")
        .agg(pl.col("basis").unique().sort().str.join(";"))
        .sort("docket", "decision_id")
    )
