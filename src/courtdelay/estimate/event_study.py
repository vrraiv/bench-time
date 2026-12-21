"""Ontario Court of Justice criminal series around three dates (methods E5, descriptive).

Events: R. v. Jordan (8 July 2016), the COVID-19 emergency (declared in Ontario on 17 March
2020) and the federal bail reform (Bill C-48, Royal Assent 5 December 2023). For each, the
monthly series from 24 months before to 24 months after, set against the same calendar month in
the year before the event, so that the court's strong seasonal pattern drops out:

    diff[k] = value[event + k] - value[same calendar month within the 12 months before]

No causal claim: nothing here separates an event from whatever else changed in those months.

Four faults in the court's files shape what can be compared (found 2026-12-21; evidence in
docs/sources.md, S7):

1. Toronto is missing from every 2023 month (the province rows for 2023 are Ontario less
   Toronto, whatever their label) and returns in January 2024, one month after the bail-reform
   date. The series used here is therefore Ontario excluding Toronto throughout, built from
   the six other regions: counts are summed; averages and shares are weighted by each region's
   dispositions in the month.
2. The 2026 edition of the disposition-rate file reports average days, appearances and the
   over-18-month share far higher than the 2025 edition for the same months (October 2024 to
   December 2025), with case counts that agree to within two. The cause is not known. It is
   specific to that file: the court's annual offence-based file for October 2025 to September
   2026 is in line with earlier years. Duration measures therefore come from editions up to
   ``MAX_DURATION_EDITION``; ``edition_break`` tabulates the overlap.
3. In the 2021 edition of the disposition-rate file the region and courthouse sheets are
   labelled three months early (October 2019 to September 2021, while the province sheet and
   the clearance file run January 2020 to December 2021). Every value they share with the 2020
   and 2022 editions matches after adding three months and none matches before.
   ``clean_editions`` adds the three months.
4. In some editions the newest year of the regional sheets does not add up to the edition's
   own province sheet: weighting the regions' average days by their dispositions lands within
   two days of the province figure in at most five months of that year, where every other
   block does so in every month but at most one (``block_validity``). The blocks that fail are
   the 2022 months of the 2022 edition, the 2023 months of the 2023 edition and the 2025
   months of the 2025 edition; against the next edition, most of their region sheets match
   only after a one-month shift. A block that fails is not used for regions or courthouses.
   The next edition supplies 2022 and 2023. For 2025 the next edition is the 2026 one (fault
   2), so regional durations stop in December 2024.

``edition_agreement`` re-checks all of this on every build: the share of unit-months on which
consecutive editions report the same average days.

Durations are measured at disposition: when old cases are cleared the average rises, and when
only quick matters are heard (spring 2020) it falls. They are shown beside dispositions,
receipts and pending cases for that reason. The court's averages leave out cases with a bench
warrant while its disposition counts include them, so weighting regional averages by
dispositions is approximate: against the court's own province and less-Toronto rows the rebuilt
average is within about two days.
"""

from __future__ import annotations

import polars as pl

EVENTS = {
    "jordan": ("2016-07", "R. v. Jordan, 2016 SCC 27 (8 July 2016)"),
    "covid": ("2020-03", "COVID-19 emergency (Ontario declaration, 17 March 2020)"),
    "bail": ("2023-12", "Bail reform, Bill C-48 (Royal Assent 5 December 2023)"),
}
WINDOW = 24
MAX_DURATION_EDITION = 2025
SCOPE = "Ontario excluding Toronto"
TORONTO_REGION = "toronto overview"
TORONTO_COURTHOUSES = {
    "1000 finch",
    "1911 eglinton",
    "2201 finch",
    "311 jarvis st",
    "college park",
    "old city hall",
}
DURATION = ["avg_days_all", "avg_appearances", "pct_over_18m"]
COUNTS = ["received", "disposed", "pending_net_bench_warrants"]
LABELS = {
    "avg_days_all": "average days to disposition",
    "avg_appearances": "average appearances to disposition",
    "pct_over_18m": "share of cases disposed after more than 18 months",
    "received": "cases received",
    "disposed": "cases disposed",
    "pending": "cases pending (net of bench warrants)",
    "clearance_rate": "cases disposed per case received",
}
MIN_COURTHOUSE_DISPOSED = 30  # average a month in the year before the event
MIN_MONTHS = 10  # of 12 in each window
BIAS = (
    "court-published monthly figures (Ministry of the Attorney General data; the court "
    "disclaims accuracy); Ontario excluding Toronto, because Toronto is missing from the 2023 "
    "files; durations are averages over cases disposed in the month, not medians, and move "
    "with the mix of cases disposed; regional averages weighted by dispositions (approximate, "
    "within about two days of the court's own totals); duration measures from the 2025 and "
    "earlier editions only (the 2026 edition's figures for the same months are far higher, "
    "cause unknown), so regional durations stop in December 2024; month labels of the 2021 "
    "edition corrected by three months; regional sheets used only where they add up to the "
    "same edition's province sheet; descriptive, no causal claim"
)


LOCAL = pl.col("unit_type").is_in(["region", "courthouse"])
SHIFTED_EDITION, SHIFT_MONTHS = 2021, 3
BANDS = ["pct_under_10m", "pct_10_15m", "pct_15_18m", "pct_over_18m"]
VALID_WITHIN_DAYS = 2.0
VALID_SHARE = 0.8
PROVINCE_SHEETS = ["province", "province_ex_toronto"]


def _shift_2021(dr_editions: pl.DataFrame) -> pl.DataFrame:
    shifted = (pl.col("source_year") == SHIFTED_EDITION) & LOCAL
    return dr_editions.with_columns(
        pl.when(shifted)
        .then(
            pl.col("month")
            .str.to_date("%Y-%m")
            .dt.offset_by(f"{SHIFT_MONTHS}mo")
            .dt.strftime("%Y-%m")
        )
        .otherwise(pl.col("month"))
        .alias("month")
    )


def block_validity(dr_editions: pl.DataFrame, cr_editions: pl.DataFrame) -> pl.DataFrame:
    """Do an edition's regional sheets add up to its own province sheet? Per edition and
    calendar year: the months in which the regions' average days, weighted by dispositions,
    fall within ``VALID_WITHIN_DAYS`` of the province-level figure in the same edition (its
    less-Toronto sheet where that is what the edition has, against the regions it lists). A
    block is valid when at least ``VALID_SHARE`` of its months do. Call after the 2021 shift."""
    all_ = pl.col("case_type") == "all"
    w = _latest(cr_editions.filter(all_ & (pl.col("unit_type") == "region"))).select(
        "unit_key", "month", "disposed"
    )
    reg = (
        dr_editions.filter(all_ & (pl.col("unit_type") == "region"))
        .join(w, on=["unit_key", "month"])
        .filter(pl.col("avg_days_all").is_not_null())
        .group_by("source_year", "month")
        .agg(
            ((pl.col("avg_days_all") * pl.col("disposed")).sum() / pl.col("disposed").sum()).alias(
                "regions"
            )
        )
    )
    prov = dr_editions.filter(all_ & pl.col("unit_type").is_in(PROVINCE_SHEETS)).select(
        "source_year", "month", pl.col("avg_days_all").alias("province")
    )
    return (
        reg.join(prov, on=["source_year", "month"])
        .with_columns(
            ((pl.col("regions") - pl.col("province")).abs() <= VALID_WITHIN_DAYS).alias("ok"),
            pl.col("month").str.slice(0, 4).cast(pl.Int64).alias("year"),
        )
        .group_by(pl.col("source_year").alias("edition"), "year")
        .agg(pl.len().alias("months"), pl.col("ok").sum().alias("months_within_2_days"))
        .with_columns(
            (pl.col("months_within_2_days") >= VALID_SHARE * pl.col("months")).alias("valid")
        )
        .sort("edition", "year")
    )


def clean_editions(dr_editions: pl.DataFrame, cr_editions: pl.DataFrame) -> pl.DataFrame:
    """The disposition-rate editions with the repairs the module docstring describes: the 2021
    edition's region and courthouse months moved three months later; region and courthouse
    rows dropped for every edition-year block whose regions do not add up to the edition's own
    province sheet; and a blank over-18-month share read as zero where the other three bands
    already sum to one (the 2024 edition leaves zeros blank)."""
    out = _shift_2021(dr_editions)
    bad = (
        block_validity(out, cr_editions)
        .filter(~pl.col("valid"))
        .select(pl.col("edition").alias("source_year"), pl.col("year").alias("_year"))
    )
    out = (
        out.with_columns(pl.col("month").str.slice(0, 4).cast(pl.Int64).alias("_year"))
        .join(bad.with_columns(pl.lit(True).alias("_bad")), on=["source_year", "_year"], how="left")
        .filter(~(LOCAL & pl.col("_bad").fill_null(False)))
        .drop("_year", "_bad")
    )
    if all(c in out.columns for c in BANDS):
        others = pl.sum_horizontal([pl.col(c).fill_null(0) for c in BANDS[:3]])
        out = out.with_columns(
            pl.when(
                pl.col("pct_over_18m").is_null()
                & pl.col("avg_days_all").is_not_null()
                & (others >= 0.99)
            )
            .then(0.0)
            .otherwise(pl.col("pct_over_18m"))
            .alias("pct_over_18m")
        )
    return out


def edition_agreement(dr_editions: pl.DataFrame) -> pl.DataFrame:
    """For each pair of consecutive editions and each kind of sheet: the unit-months both
    report and the share on which average days are identical. After ``clean_editions`` every
    pair should agree except 2025 against 2026."""
    a = dr_editions.filter(pl.col("case_type") == "all").select(
        "unit_type", "unit_key", "month", "source_year", "avg_days_all"
    )
    j = a.join(a, on=["unit_type", "unit_key", "month"], suffix="_later").filter(
        (pl.col("source_year_later") == pl.col("source_year") + 1)
        & pl.col("avg_days_all").is_not_null()
        & pl.col("avg_days_all_later").is_not_null()
    )
    return (
        j.group_by(
            pl.col("source_year").alias("edition"),
            pl.col("source_year_later").alias("next_edition"),
            "unit_type",
        )
        .agg(
            pl.len().alias("unit_months_shared"),
            (pl.col("avg_days_all") == pl.col("avg_days_all_later"))
            .mean()
            .alias("share_identical"),
            (pl.col("avg_days_all_later") - pl.col("avg_days_all"))
            .mean()
            .alias("mean_difference_days"),
        )
        .sort("edition", "unit_type")
    )


def _latest(df: pl.DataFrame, max_edition: int | None = None) -> pl.DataFrame:
    if max_edition is not None:
        df = df.filter(pl.col("source_year") <= max_edition)
    return df.sort("source_year", descending=True).unique(
        subset=["unit_key", "month", "case_type"], keep="first"
    )


def consistent_monthly(dr_editions: pl.DataFrame, cr_editions: pl.DataFrame) -> pl.DataFrame:
    """One row per month for Ontario excluding Toronto, adult and youth cases together
    (``case_type`` "all")."""
    reg = (pl.col("unit_type") == "region") & (pl.col("unit_key") != TORONTO_REGION)
    cr = _latest(cr_editions.filter((pl.col("case_type") == "all") & reg))
    dr = _latest(
        clean_editions(dr_editions, cr_editions).filter((pl.col("case_type") == "all") & reg),
        MAX_DURATION_EDITION,
    )
    counts = cr.group_by("month").agg(
        pl.len().alias("n_regions"), *[pl.col(c).sum().alias(c) for c in COUNTS]
    )
    w = dr.join(cr.select("unit_key", "month", "disposed"), on=["unit_key", "month"], how="inner")
    dur = w.group_by("month").agg(
        *[
            (
                (pl.col(c) * pl.col("disposed")).filter(pl.col(c).is_not_null()).sum()
                / pl.col("disposed").filter(pl.col(c).is_not_null()).sum()
            ).alias(c)
            for c in DURATION
        ]
    )
    # a measure absent from every region that month (the 18-month band before 2015) is 0 / 0
    dur = dur.with_columns([pl.col(c).fill_nan(None) for c in DURATION])
    out = counts.join(dur, on="month", how="left").sort("month")
    return out.with_columns(
        (pl.col("disposed") / pl.col("received")).alias("clearance_rate"),
        pl.col("pending_net_bench_warrants").alias("pending"),
    ).drop("pending_net_bench_warrants")


def _add_months(month: str, k: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    t = y * 12 + (m - 1) + k
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def event_table(monthly: pl.DataFrame) -> pl.DataFrame:
    values = {
        c: dict(zip(monthly["month"], monthly[c], strict=True))
        for c in monthly.columns
        if c in LABELS
    }
    rows = []
    for event, (m0, label) in EVENTS.items():
        for measure, series in values.items():
            pre = [series.get(_add_months(m0, k)) for k in range(-12, 0)]
            pre = [v for v in pre if v is not None]
            pre_mean = sum(pre) / len(pre) if len(pre) >= MIN_MONTHS else None
            for k in range(-WINDOW, WINDOW + 1):
                month = _add_months(m0, k)
                v = series.get(month)
                # the same calendar month inside the 12 months before the event
                j = ((k % 12) - 12) if k % 12 else -12
                base = series.get(_add_months(m0, j))
                rows.append(
                    {
                        "event": event,
                        "event_label": label,
                        "event_month": m0,
                        "scope": SCOPE,
                        "measure": measure,
                        "measure_label": LABELS[measure],
                        "offset_months": k,
                        "month": month,
                        "value": v,
                        "same_month_base": base,
                        "diff_same_month": None if v is None or base is None else v - base,
                        "ratio_to_pre_year": None if v is None or not pre_mean else v / pre_mean,
                    }
                )
    schema = {
        "event": pl.String,
        "event_label": pl.String,
        "event_month": pl.String,
        "scope": pl.String,
        "measure": pl.String,
        "measure_label": pl.String,
        "offset_months": pl.Int64,
        "month": pl.String,
        "value": pl.Float64,
        "same_month_base": pl.Float64,
        "diff_same_month": pl.Float64,
        "ratio_to_pre_year": pl.Float64,
    }
    return pl.DataFrame(rows, schema=schema).with_columns(pl.lit(BIAS).alias("bias_statement"))


def courthouse_spread(dr_editions: pl.DataFrame, cr_editions: pl.DataFrame) -> pl.DataFrame:
    """How widely the change differs across courthouses: for each event, the distribution over
    courthouses (outside Toronto, at least ``MIN_COURTHOUSE_DISPOSED`` dispositions a month) of
    the change from the 12 months before to months 1-12 and 13-24 after."""
    keep = (
        (pl.col("case_type") == "all")
        & (pl.col("unit_type") == "courthouse")
        & ~pl.col("unit_key").is_in(list(TORONTO_COURTHOUSES))
    )
    cr = _latest(cr_editions.filter(keep)).select("unit_key", "month", "disposed")
    dr = _latest(
        clean_editions(dr_editions, cr_editions).filter(keep), MAX_DURATION_EDITION
    ).select("unit_key", "month", "avg_days_all", "pct_over_18m")
    d = cr.join(dr, on=["unit_key", "month"], how="left")
    rows = []
    for event, (m0, _label) in EVENTS.items():
        windows = {
            "pre": [_add_months(m0, k) for k in range(-12, 0)],
            "months 1-12 after": [_add_months(m0, k) for k in range(1, 13)],
            "months 13-24 after": [_add_months(m0, k) for k in range(13, 25)],
        }
        means = {}
        for name, months in windows.items():
            means[name] = (
                d.filter(pl.col("month").is_in(months))
                .group_by("unit_key")
                .agg(
                    *[
                        pl.when(pl.col(c).is_not_null().sum() >= MIN_MONTHS)
                        .then(pl.col(c).mean())
                        .alias(c)
                        for c in ("disposed", "avg_days_all", "pct_over_18m")
                    ]
                )
            )
        big = means["pre"].filter(pl.col("disposed") >= MIN_COURTHOUSE_DISPOSED)
        for name in ("months 1-12 after", "months 13-24 after"):
            j = big.join(means[name], on="unit_key", suffix="_post")
            for measure, how in (
                ("avg_days_all", "difference in days"),
                ("pct_over_18m", "difference in share"),
                ("disposed", "ratio"),
            ):
                a, b = pl.col(measure), pl.col(f"{measure}_post")
                ch = j.select((b / a if how == "ratio" else b - a).alias("ch")).drop_nulls()["ch"]
                row = {
                    "event": event,
                    "event_month": m0,
                    "window": name,
                    "measure": measure,
                    "measure_label": LABELS[measure],
                    "change": how,
                    "n_courthouses": ch.len(),
                }
                for q, nm in (
                    (0.1, "p10"),
                    (0.25, "p25"),
                    (0.5, "p50"),
                    (0.75, "p75"),
                    (0.9, "p90"),
                ):
                    row[nm] = ch.quantile(q, "linear") if ch.len() >= 10 else None
                up = (ch > (1 if how == "ratio" else 0)).mean() if ch.len() >= 10 else None
                row["share_of_courthouses_up"] = up
                rows.append(row)
    schema = {
        "event": pl.String,
        "event_month": pl.String,
        "window": pl.String,
        "measure": pl.String,
        "measure_label": pl.String,
        "change": pl.String,
        "n_courthouses": pl.Int64,
        "p10": pl.Float64,
        "p25": pl.Float64,
        "p50": pl.Float64,
        "p75": pl.Float64,
        "p90": pl.Float64,
        "share_of_courthouses_up": pl.Float64,
    }
    return pl.DataFrame(rows, schema=schema).with_columns(
        pl.lit(
            "change in each courthouse's 12-month mean of monthly figures (unweighted across "
            "months), from the year before the event; courthouses outside Toronto with at "
            f"least {MIN_COURTHOUSE_DISPOSED} dispositions a month before the event. " + BIAS
        ).alias("bias_statement")
    )


def edition_break(
    dr_editions: pl.DataFrame, cr_editions: pl.DataFrame | None = None
) -> pl.DataFrame:
    """The same months in the 2025 and 2026 editions of the disposition-rate file, from each
    edition's province sheet: the evidence that the 2026 edition is not comparable."""
    prov = dr_editions.filter((pl.col("case_type") == "all") & (pl.col("unit_type") == "province"))
    frames = [
        prov.filter(pl.col("source_year") == ed)
        .select("month", *DURATION)
        .unpivot(index="month", variable_name="measure", value_name=f"edition_{ed}")
        for ed in (2025, 2026)
    ]
    out = frames[0].join(frames[1], on=["month", "measure"], how="inner").sort("measure", "month")
    return out.with_columns(
        pl.col("measure").replace_strict(LABELS).alias("measure_label"),
        pl.lit("Ontario (the province sheet of each edition)").alias("scope"),
        (pl.col("edition_2026") / pl.col("edition_2025")).alias("ratio_2026_to_2025"),
        pl.lit(BIAS).alias("bias_statement"),
    )
