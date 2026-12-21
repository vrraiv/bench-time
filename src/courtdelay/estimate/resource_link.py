"""Resource linkage (methods E6): does delay move with judicial vacancies?

A court x quarter panel joins the vacancy panel (S9) to two kinds of delay measure: the court's
own quarterly workload figures (S8: filings, dispositions, pending, Little's-law time in the
system) and reserve time read from published decisions (S3, by quarter of decision). A lag
profile then reports, for each court and measure, the correlation between the vacancy measure k
quarters earlier and the delay measure now, in levels and in year-over-year changes.

This is co-movement, not a causal estimate. Vacancies are not assigned at random: appointments
may follow backlogs (reverse causality), filings surge for outside reasons (the Federal Court's
immigration filings from 2024), and both series trend. The lag profile is descriptive.

Estimator. For a court, a resource series x and a delay series y on a quarterly grid, and a lag k:

    r_k = corr(x[t-k], y[t])              over quarters t where both are observed

In the "change" transform x and y are first replaced by their four-quarter differences
(x[t] - x[t-4]), which removes level trends and seasonality. The interval is a moving-block
bootstrap of the (x[t-k], y[t]) pairs in time order (block length ``BLOCK``), because quarterly
series are autocorrelated and a pairs bootstrap would be too narrow. The blocks are cut from the
list of usable pairs, so a block can bridge a stretch of quarters with no snapshot. With about
25 to 40 usable pairs per court in changes the intervals are wide; a profile is not reported
below ``MIN_PAIRS`` pairs. Filings and dispositions are in logs.
"""

from __future__ import annotations

import numpy as np
import polars as pl

MIN_RESERVE_N = 20
MIN_PAIRS = 16
MAX_LAG = 8
BLOCK = 4
N_BOOT = 500
SEED = 20261221

RESOURCES = {
    "vacancy_rate": "vacant positions as a share of judges in office plus vacancies",
    "judges_in_office": "judges in office (excluding supernumerary judges)",
}
#: delay measure -> (label, sign expected if vacancies cause delay, with x = vacancy_rate)
MEASURES = {
    "reserve_p50_days": ("median days from hearing to decision", "+"),
    "reserve_p75_days": ("75th percentile of days from hearing to decision", "+"),
    "reserve_share_over_180d": ("share of decisions more than 180 days after the hearing", "+"),
    "w_days": ("implied days in the system (Little's law, steady quarters only)", "+"),
    "dispositions": ("proceedings disposed of in the quarter", "-"),
    "commenced": ("proceedings commenced in the quarter (placebo)", "0"),
}
BIAS = (
    "co-movement only: vacancies are not randomly assigned (appointments may follow backlogs), "
    "filings move for outside reasons, and both series trend; vacancy snapshots are irregular "
    "and carried forward; reserve time covers published decisions with a parsed hearing date"
)


def reserve_by_quarter(meta: pl.DataFrame) -> pl.DataFrame:
    """Reserve time by court series and quarter of decision. The Federal Court is also split
    into immigration and other files (first file number), since the mix has shifted."""
    d = (
        meta.filter(
            pl.col("reserve_days").is_not_null()
            & (pl.col("reserve_days") >= 0)
            & (pl.col("hearing_mode").fill_null("unknown") != "written")
            & ~pl.col("hearing_after_decision").fill_null(False)
            & pl.col("decision_date").is_not_null()
        )
        .with_columns(
            pl.col("decision_date").dt.truncate("1q").alias("quarter"),
            pl.col("court").alias("court_series"),
        )
        .select("court", "court_series", "quarter", "decision_date", "file_numbers", "reserve_days")
    )
    # the quarter in progress when the decisions were fetched is incomplete: leave it out
    last = d["decision_date"].max()
    if last is not None:
        d = d.filter(pl.col("quarter") < pl.lit(last).dt.truncate("1q"))
    fc = d.filter(pl.col("court") == "FC").with_columns(
        pl.when(pl.col("file_numbers").fill_null("").str.starts_with("IMM"))
        .then(pl.lit("FC: immigration"))
        .otherwise(pl.lit("FC: other"))
        .alias("court_series")
    )
    d = pl.concat([d, fc])
    return (
        d.group_by("court", "court_series", "quarter")
        .agg(
            pl.len().alias("reserve_n"),
            pl.col("reserve_days").median().alias("reserve_p50_days"),
            pl.col("reserve_days").quantile(0.75, "linear").alias("reserve_p75_days"),
            (pl.col("reserve_days") > 180).mean().alias("reserve_share_over_180d"),
            (pl.col("reserve_days") == 0).mean().alias("reserve_same_day_share"),
        )
        .with_columns(
            [
                pl.when(pl.col("reserve_n") >= MIN_RESERVE_N).then(pl.col(c)).alias(c)
                for c in (
                    "reserve_p50_days",
                    "reserve_p75_days",
                    "reserve_share_over_180d",
                    "reserve_same_day_share",
                )
            ]
        )
    )


def vacancy_by_quarter(vacancy_panel: pl.DataFrame) -> pl.DataFrame:
    return (
        vacancy_panel.with_columns(pl.col("month").dt.truncate("1q").alias("quarter"))
        .group_by(pl.col("court_code").alias("court"), "quarter")
        .agg(
            pl.col("in_office").mean().alias("judges_in_office"),
            pl.col("supernumerary").mean().alias("supernumerary"),
            pl.col("vacancies").mean().alias("vacancies"),
            pl.col("vacancy_rate").mean().alias("vacancy_rate"),
            pl.col("months_since_snapshot").max().alias("max_months_since_snapshot"),
            pl.col("months_since_snapshot").min().alias("min_months_since_snapshot"),
            pl.len().alias("months_in_quarter"),
        )
        .with_columns(
            # fresh = a snapshot taken in the quarter itself, in a quarter with all three months
            ((pl.col("min_months_since_snapshot") == 0) & (pl.col("months_in_quarter") == 3)).alias(
                "vacancy_fresh"
            )
        )
        .drop("min_months_since_snapshot", "months_in_quarter")
    )


def workload_by_quarter(littles: dict[str, pl.DataFrame]) -> pl.DataFrame:
    """S8 quarterly totals. ``w_days`` is kept only where the quarter is near steady state, the
    stock-flow identity holds and the quarter does not span a gap in the court's tables."""
    frames = []
    for court, w in littles.items():
        usable = (
            pl.col("steady_state_ok").fill_null(False)
            & pl.col("identity_ok").fill_null(False)
            & ~pl.col("spans_gap").fill_null(True)
        )
        frames.append(
            w.select(
                pl.lit(court).alias("court"),
                pl.col("period_end")
                .cast(pl.String)
                .str.to_date()
                .dt.truncate("1q")
                .alias("quarter"),
                # a row that spans a gap in the court's tables holds two quarters of filings
                pl.when(~pl.col("spans_gap").fill_null(True))
                .then(pl.col("commenced_q").cast(pl.Float64))
                .alias("commenced"),
                pl.when(~pl.col("spans_gap").fill_null(True))
                .then(pl.col("dispositions_q").cast(pl.Float64))
                .alias("dispositions"),
                pl.col("pending").cast(pl.Float64),
                pl.when(usable).then(pl.col("W_days_disposal_rate")).alias("w_days"),
                usable.alias("w_usable"),
            )
        )
    if not frames:
        return pl.DataFrame(
            schema={
                "court": pl.String,
                "quarter": pl.Date,
                "commenced": pl.Float64,
                "dispositions": pl.Float64,
                "pending": pl.Float64,
                "w_days": pl.Float64,
                "w_usable": pl.Boolean,
            }
        )
    return pl.concat(frames)


def quarterly_panel(
    vacancy_panel: pl.DataFrame, meta: pl.DataFrame | None, littles: dict[str, pl.DataFrame]
) -> pl.DataFrame:
    """One row per court series and quarter from the first vacancy snapshot on."""
    v = vacancy_by_quarter(vacancy_panel)
    # courts with at least one delay measure: those with workload tables or decisions
    series = pl.DataFrame({"court": list(littles), "court_series": list(littles)}).cast(pl.String)
    if meta is not None:
        r = reserve_by_quarter(meta)
        series = pl.concat([series, r.select("court", "court_series").unique()]).unique()
    else:
        r = None
    out = series.join(v, on="court", how="inner")
    out = out.join(workload_by_quarter(littles), on=["court", "quarter"], how="left")
    # the court's workload totals describe the whole court, not the immigration/other split
    whole = pl.col("court_series") == pl.col("court")
    out = out.with_columns(
        [
            pl.when(whole).then(pl.col(c)).alias(c)
            for c in ("commenced", "dispositions", "pending", "w_days", "w_usable")
        ]
    )
    if r is not None:
        out = out.join(r.drop("court"), on=["court_series", "quarter"], how="left")
    return out.with_columns(pl.lit(BIAS).alias("bias_statement")).sort("court_series", "quarter")


def _block_boot_ci(x: np.ndarray, y: np.ndarray, rng: np.random.Generator) -> tuple[float, float]:
    n = len(x)
    n_blocks = int(np.ceil(n / BLOCK))
    starts_max = max(n - BLOCK + 1, 1)
    draws = []
    for _ in range(N_BOOT):
        idx = np.concatenate(
            [np.arange(s, min(s + BLOCK, n)) for s in rng.integers(0, starts_max, n_blocks)]
        )[:n]
        xs, ys = x[idx], y[idx]
        if xs.std() == 0 or ys.std() == 0:
            continue
        draws.append(np.corrcoef(xs, ys)[0, 1])
    if len(draws) < N_BOOT // 2:
        return float("nan"), float("nan")
    return float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))


def _transform(a: np.ndarray, how: str) -> np.ndarray:
    if how == "level":
        return a
    out = np.full_like(a, np.nan)
    out[4:] = a[4:] - a[:-4]
    return out


def lag_correlations(
    x: np.ndarray, y: np.ndarray, how: str, rng: np.random.Generator
) -> list[dict]:
    """x, y: equal-length arrays on a gap-free quarterly grid (NaN where unobserved)."""
    tx, ty = _transform(x, how), _transform(y, how)
    rows = []
    for k in range(MAX_LAG + 1):
        xs = tx[: len(tx) - k] if k else tx
        ys = ty[k:]
        ok = ~np.isnan(xs) & ~np.isnan(ys)
        n = int(ok.sum())
        row = {"lag_quarters": k, "n_pairs": n, "r": None, "r_lo": None, "r_hi": None}
        if n >= MIN_PAIRS and xs[ok].std() > 0 and ys[ok].std() > 0:
            row["r"] = float(np.corrcoef(xs[ok], ys[ok])[0, 1])
            lo, hi = _block_boot_ci(xs[ok], ys[ok], rng)
            if not np.isnan(lo):
                row["r_lo"], row["r_hi"] = lo, hi
        rows.append(row)
    return rows


POOLED = "Pooled: FC, FCA, TCC, ONCA (within court)"
POOL_COURTS = ("FC", "FCA", "TCC", "ONCA")
POOL_MEASURES = ("reserve_p50_days", "reserve_p75_days", "reserve_share_over_180d")


def _pairs(x: np.ndarray, y: np.ndarray, how: str, k: int) -> tuple[np.ndarray, np.ndarray]:
    tx, ty = _transform(x, how), _transform(y, how)
    xs = tx[: len(tx) - k] if k else tx
    ys = ty[k:]
    ok = ~np.isnan(xs) & ~np.isnan(ys)
    return xs[ok], ys[ok]


def _sign(resource: str, sign: str) -> str:
    """MEASURES gives the sign for the vacancy rate; more judges in office is the reverse."""
    if resource == "judges_in_office":
        return {"+": "-", "-": "+"}.get(sign, sign)
    return sign


def _z(a: np.ndarray) -> np.ndarray:
    return (a - a.mean()) / a.std()


def pooled_lag_correlations(
    series: list[tuple[np.ndarray, np.ndarray]], how: str, rng: np.random.Generator
) -> list[dict]:
    """Within-court correlation pooled over courts: each court's pairs are standardised (mean
    0, sd 1) before stacking, so differences in level and scale between courts do not count.
    The bootstrap resamples blocks within each court."""
    rows = []
    for k in range(MAX_LAG + 1):
        parts = []
        for x, y in series:
            xs, ys = _pairs(x, y, how, k)
            if len(xs) >= MIN_PAIRS and xs.std() > 0 and ys.std() > 0:
                parts.append((_z(xs), _z(ys)))
        n = sum(len(a) for a, _ in parts)
        row = {"lag_quarters": k, "n_pairs": n, "r": None, "r_lo": None, "r_hi": None}
        if len(parts) >= 2:
            row["r"] = float(
                np.corrcoef(
                    np.concatenate([a for a, _ in parts]), np.concatenate([b for _, b in parts])
                )[0, 1]
            )
            draws = []
            for _ in range(N_BOOT):
                bx, by = [], []
                for a, b in parts:
                    m = len(a)
                    starts = rng.integers(0, max(m - BLOCK + 1, 1), int(np.ceil(m / BLOCK)))
                    idx = np.concatenate([np.arange(s, min(s + BLOCK, m)) for s in starts])[:m]
                    bx.append(a[idx])
                    by.append(b[idx])
                bx, by = np.concatenate(bx), np.concatenate(by)
                if bx.std() > 0 and by.std() > 0:
                    draws.append(np.corrcoef(bx, by)[0, 1])
            if len(draws) >= N_BOOT // 2:
                row["r_lo"] = float(np.quantile(draws, 0.025))
                row["r_hi"] = float(np.quantile(draws, 0.975))
        rows.append(row)
    return rows


def lag_profile(panel: pl.DataFrame) -> pl.DataFrame:
    """Correlation of each resource measure k quarters earlier with each delay measure, per
    court series, in levels and in four-quarter changes, plus a within-court pooled row for the
    reserve-time measures. A quarter with no vacancy snapshot of its own is treated as
    unobserved. Filings and dispositions enter in logs, as does the count of judges in office.
    The pooled interval resamples each court's blocks separately, which treats the courts as
    independent; they share appointment cycles, so it is likely too narrow."""
    rng = np.random.default_rng(SEED)
    rows = []
    pool: dict[tuple[str, str, str], list] = {}
    for (cs,), sub in panel.group_by(["court_series"], maintain_order=True):
        grid = pl.DataFrame(
            {
                "quarter": pl.date_range(
                    sub["quarter"].min(), sub["quarter"].max(), interval="1q", eager=True
                )
            }
        )
        g = grid.join(sub, on="quarter", how="left").sort("quarter")
        fresh = g["vacancy_fresh"].fill_null(False).to_numpy()
        for res in RESOURCES:
            x = g[res].cast(pl.Float64).to_numpy().copy()
            x[~fresh] = np.nan
            if res == "judges_in_office":
                x = np.log(x)
            for meas, (label, sign) in MEASURES.items():
                if meas not in g.columns or g[meas].null_count() == g.height:
                    continue
                y = g[meas].cast(pl.Float64).to_numpy()
                if meas in ("dispositions", "commenced"):
                    y = np.log(y)
                for how in ("level", "change"):
                    if cs in POOL_COURTS and meas in POOL_MEASURES:
                        pool.setdefault((res, meas, how), []).append((x, y))
                    for row in lag_correlations(x, y, how, rng):
                        rows.append(
                            {
                                "court_series": cs,
                                "resource": res,
                                "measure": meas,
                                "measure_label": label,
                                "expected_sign_if_vacancies_delay": _sign(res, sign),
                                "transform": how,
                                **row,
                            }
                        )
    for (res, meas, how), series in pool.items():
        for row in pooled_lag_correlations(series, how, rng):
            rows.append(
                {
                    "court_series": POOLED,
                    "resource": res,
                    "measure": meas,
                    "measure_label": MEASURES[meas][0],
                    "expected_sign_if_vacancies_delay": _sign(res, MEASURES[meas][1]),
                    "transform": how,
                    **row,
                }
            )
    schema = {
        "court_series": pl.String,
        "resource": pl.String,
        "measure": pl.String,
        "measure_label": pl.String,
        "expected_sign_if_vacancies_delay": pl.String,
        "transform": pl.String,
        "lag_quarters": pl.Int64,
        "n_pairs": pl.Int64,
        "r": pl.Float64,
        "r_lo": pl.Float64,
        "r_hi": pl.Float64,
    }
    out = pl.DataFrame(rows, schema=schema)
    return out.with_columns(
        pl.lit(
            "Pearson correlation of the resource measure k quarters earlier with the delay "
            f"measure; change = four-quarter difference; 95% moving-block bootstrap (block "
            f"{BLOCK} quarters, {N_BOOT} draws); not reported under {MIN_PAIRS} pairs. " + BIAS
        ).alias("bias_statement")
    )
