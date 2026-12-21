"""Reserve time against the deciding judge's caseload (methods E3, the workload part).

Question: when a judge has more on their desk on the day of a hearing, does the decision take
longer? Courts where one judge decides (Federal Court, Tax Court); published decisions (S3).

Three caseload measures, all fixed on the hearing day so that none can be a result of the
reserve time it is compared with:

- ``heard12m``: matters the same judge heard in the 365 days before the hearing (work coming
  in). The measure to read first.
- ``prior12m``: decisions the same judge issued in those 365 days (work going out).
- ``under_reserve``: the judge's matters heard earlier and not yet decided on that day.

None is clean. ``prior12m`` counts output: a judge in a slow spell (a long trial, leave,
illness) issues fewer decisions and takes longer on the next, which pushes its coefficient
down. ``under_reserve`` is a queue, and a queue is arrivals times time per matter: the same slow
spell lengthens it and the next reserve time together, which pushes its coefficient up.
``heard12m`` counts input and is the least affected, though hearings with no published decision
are missing from it.

Two summaries, both anonymous:

1. Bins. Decisions sorted into caseload bins; per bin the median, 75th percentile and share
   over 180 days of reserve time, with intervals from a bootstrap that resamples judges (a
   judge's decisions are not independent). A bin resting on fewer than ``MIN_JUDGES`` judges
   is withheld.
2. Within judge. Some judges are both busier and quicker, so the bins mix differences between
   judges with the effect of load. The within-judge estimate compares a judge with themself:

       log(1 + R_ij) = a_j + g_year + b * L_ij + e_ij

   R = reserve days of decision i by judge j, L = the caseload measure, a_j a judge effect,
   g_year an effect for the year of the hearing. 100 * (exp(b * u) - 1) is the per cent change
   in (1 + R) for u more units of caseload. Interval: judges resampled. Also reported: the
   spread across judges of each judge's own Spearman rank correlation between L and R.

Sample. A judge's first 365 days are dropped (the look-back is incomplete), and so are hearings
in the last ``TAIL_DAYS`` days before the court's latest decision: a recent hearing is in the
data only if it was decided quickly, and matters still waiting are invisible, so those months
would understate both reserve time and the queue.

A judge's name is used only as a grouping key in memory and never written by this module.
Limits: surname keys can merge two judges of the same name. No table for a subset of judges is
written, because the difference between it and the full table could describe a group of fewer
than ``MIN_JUDGES`` judges (a check that dropped surnames active for 20 years or more did not
change the direction of any estimate). Published decisions only, so load is undercounted where
a judge gives many oral or unpublished rulings. No causal claim: hard files may be assigned to
particular judges at busy times.
"""

from __future__ import annotations

import numpy as np
import polars as pl

from courtdelay.estimate.judges import ASSOCIATE_RE as _ASSOC
from courtdelay.estimate.judges import SINGLE_JUDGE_COURTS, judge_key

MIN_JUDGES = 5
MIN_JUDGE_DECISIONS = 30
N_BOOT = 500
SEED = 20261221
TAIL_DAYS = 365
UNDER_RESERVE_EDGES = [0, 1, 3, 6, 11]  # bins: 0, 1-2, 3-5, 6-10, 11+
UNITS = {"heard12m": 10.0, "prior12m": 10.0, "under_reserve": 5.0}
BIAS = (
    "published decisions only (A2AJ), Federal Court and Tax Court; associate judges and "
    "prothonotaries excluded; judges matched by surname from the decision header, which can "
    "merge two judges of the same name; caseload counts published decisions only; a judge's "
    "first 12 months and each court's latest 12 months of hearings are left out; decisions "
    "issued and matters awaiting decision also reflect the judge's own recent pace (the first "
    "understates, the second overstates the effect of load); no individual is identified and bins "
    "or distributions over fewer than five judges are withheld; association, not a causal "
    "estimate"
)


def decisions_with_load(meta: pl.DataFrame) -> pl.DataFrame:
    """One row per decision with a usable reserve time, with both caseload measures. Internal:
    carries the judge key; callers must not write it out."""
    d = (
        meta.filter(
            pl.col("court").is_in(SINGLE_JUDGE_COURTS) & pl.col("decision_date").is_not_null()
        )
        .with_columns(
            pl.col("judges_line").map_elements(judge_key, return_dtype=pl.String).alias("jk"),
            pl.col("judges_line").str.contains("(?i)" + _ASSOC.pattern).fill_null(False).alias("a"),
        )
        .filter(pl.col("jk").is_not_null() & ~pl.col("a"))
        .with_columns(
            (pl.col("court") + "|" + pl.col("jk")).alias("judge"),
            (
                pl.col("reserve_days").is_not_null()
                & (pl.col("reserve_days") >= 0)
                & (pl.col("hearing_mode").fill_null("unknown") != "written")
                & ~pl.col("hearing_after_decision").fill_null(False)
            ).alias("usable"),
            pl.col("decision_date").cast(pl.Int32).alias("d"),
        )
        .with_columns((pl.col("d") - pl.col("reserve_days").fill_null(0)).alias("h"))
        .sort("judge", "d")
    )
    last = dict(d.group_by("court").agg(pl.col("d").max()).iter_rows())
    out = []
    for _, g in d.group_by(["judge"], maintain_order=True):
        dd = g["d"].to_numpy().astype(np.int64)
        use = g["usable"].to_numpy()
        hh = g["h"].to_numpy().astype(np.int64)
        first = dd.min()
        # decisions issued in [h - 365, h): dd is sorted
        prior = np.searchsorted(dd, hh, side="left") - np.searchsorted(dd, hh - 365, side="left")
        h_use, d_use = np.sort(hh[use]), np.sort(dd[use])
        # matters heard in [h - 365, h)
        heard = np.searchsorted(h_use, hh, side="left") - np.searchsorted(
            h_use, hh - 365, side="left"
        )
        # matters heard before h and not decided before h (h_k < h <= d_k): strictly earlier
        # hearings, so two matters heard the same day do not count each other
        under = np.searchsorted(h_use, hh, side="left") - np.searchsorted(d_use, hh, side="left")
        eligible = use & (hh - first >= 365) & (hh <= last[g["court"][0]] - TAIL_DAYS)
        out.append(
            g.select(
                "court", "judge", "decision_date", "file_numbers", "reserve_days"
            ).with_columns(
                pl.Series("heard12m", heard.astype(np.float64)),
                pl.Series("prior12m", prior.astype(np.float64)),
                pl.Series("under_reserve", np.maximum(under, 0).astype(np.float64)),
                pl.Series("eligible", eligible),
                pl.Series(
                    "year",
                    hh.astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64) + 1970,
                ),
            )
        )
    if not out:
        return pl.DataFrame()
    r = pl.concat(out).filter(pl.col("eligible"))
    fc_split = (
        pl.when(pl.col("court") != "FC")
        .then(pl.col("court"))
        .when(pl.col("file_numbers").fill_null("").str.starts_with("IMM"))
        .then(pl.lit("FC: immigration"))
        .otherwise(pl.lit("FC: other"))
    )
    # ``year`` is the year of the hearing: the year of the decision depends on the outcome
    return r.with_columns(fc_split.alias("court_series")).drop("eligible", "file_numbers")


def _bin_edges(x: np.ndarray, measure: str) -> list[float]:
    if measure == "under_reserve":
        return [float(e) for e in UNDER_RESERVE_EDGES]
    edges = sorted(set(np.floor(np.quantile(x, [0, 0.2, 0.4, 0.6, 0.8])).tolist()))
    return [float(e) for e in edges]


def _cluster_boot(judges: np.ndarray, values: np.ndarray, stat, rng) -> tuple[float, float]:
    ids, inv = np.unique(judges, return_inverse=True)
    groups = [values[inv == i] for i in range(len(ids))]
    draws = [
        stat(np.concatenate([groups[i] for i in rng.integers(0, len(ids), len(ids))]))
        for _ in range(N_BOOT)
    ]
    return float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))


def bins_table(dec: pl.DataFrame) -> pl.DataFrame:
    rng = np.random.default_rng(SEED)
    rows = []
    for (cs,), g in dec.group_by(["court_series"], maintain_order=True):
        res = g["reserve_days"].to_numpy().astype(float)
        jud = g["judge"].to_numpy()
        for measure in UNITS:
            x = g[measure].to_numpy()
            edges = _bin_edges(x, measure)
            which = np.searchsorted(edges, x, side="right") - 1
            for b, lo in enumerate(edges):
                sel = which == b
                hi = edges[b + 1] - 1 if b + 1 < len(edges) else None
                n_j = len(np.unique(jud[sel]))
                row = {
                    "court_series": cs,
                    "load_measure": measure,
                    "bin": b + 1,
                    "load_from": lo,
                    "load_to": hi,
                    "n_decisions": int(sel.sum()),
                    "n_judges": n_j,
                    "reserve_p50_days": None,
                    "reserve_p50_lo": None,
                    "reserve_p50_hi": None,
                    "reserve_p75_days": None,
                    "reserve_share_over_180d": None,
                }
                if n_j >= MIN_JUDGES and sel.sum() >= 30:
                    row["reserve_p50_days"] = float(np.median(res[sel]))
                    row["reserve_p50_lo"], row["reserve_p50_hi"] = _cluster_boot(
                        jud[sel], res[sel], np.median, rng
                    )
                    row["reserve_p75_days"] = float(np.quantile(res[sel], 0.75))
                    row["reserve_share_over_180d"] = float((res[sel] > 180).mean())
                rows.append(row)
    schema = {
        "court_series": pl.String,
        "load_measure": pl.String,
        "bin": pl.Int64,
        "load_from": pl.Float64,
        "load_to": pl.Float64,
        "n_decisions": pl.Int64,
        "n_judges": pl.Int64,
        "reserve_p50_days": pl.Float64,
        "reserve_p50_lo": pl.Float64,
        "reserve_p50_hi": pl.Float64,
        "reserve_p75_days": pl.Float64,
        "reserve_share_over_180d": pl.Float64,
    }
    return pl.DataFrame(rows, schema=schema).with_columns(pl.lit(BIAS).alias("bias_statement"))


def _demean(a: np.ndarray, inv: np.ndarray, n: int) -> np.ndarray:
    if a.ndim == 1:
        return a - (np.bincount(inv, a, n) / np.bincount(inv, minlength=n))[inv]
    return np.column_stack([_demean(a[:, k], inv, n) for k in range(a.shape[1])])


def _within_beta(y: np.ndarray, x: np.ndarray, years: np.ndarray, inv: np.ndarray, n: int):
    """b from y ~ judge effects + year effects + b x; returns (b, demeaned design, demeaned y)."""
    yr = np.unique(years)[1:]  # first year is the base
    dummies = (years[:, None] == yr[None, :]).astype(float)
    X = _demean(np.column_stack([x, dummies]), inv, n)
    yd = _demean(y, inv, n)
    b = np.linalg.lstsq(X, yd, rcond=None)[0][0]
    return float(b), X, yd


def _midrank(a: np.ndarray) -> np.ndarray:
    """Ranks with ties given their average rank (Spearman's convention)."""
    return pl.Series(a).rank("average").to_numpy()


def _pct(b: float, unit: float) -> float:
    return float(100 * (np.exp(b * unit) - 1))


def within_judge_table(dec: pl.DataFrame) -> pl.DataFrame:
    rng = np.random.default_rng(SEED + 1)
    rows = []
    for (cs,), g in dec.group_by(["court_series"], maintain_order=True):
        # judges with enough decisions to carry a within-judge comparison
        keep = g.group_by("judge").len().filter(pl.col("len") >= MIN_JUDGE_DECISIONS)["judge"]
        g = g.filter(pl.col("judge").is_in(keep.implode()))
        ids, inv = np.unique(g["judge"].to_numpy(), return_inverse=True)
        n_j = len(ids)
        y = np.log1p(g["reserve_days"].to_numpy().astype(float))
        years = g["year"].to_numpy()
        for measure, unit in UNITS.items():
            row = {
                "court_series": cs,
                "load_measure": measure,
                "unit": unit,
                "n_decisions": g.height,
                "n_judges": n_j,
            }
            keys = (
                "pct_change_per_unit",
                "pct_lo",
                "pct_hi",
                "judge_corr_p10",
                "judge_corr_p50",
                "judge_corr_p90",
                "judge_corr_share_positive",
            )
            row.update(dict.fromkeys(keys))
            if n_j >= MIN_JUDGES:
                x = g[measure].to_numpy()
                b, X, yd = _within_beta(y, x, years, inv, n_j)
                members = [np.flatnonzero(inv == i) for i in range(n_j)]
                draws = []
                for _ in range(N_BOOT):
                    idx = np.concatenate([members[i] for i in rng.integers(0, n_j, n_j)])
                    draws.append(np.linalg.lstsq(X[idx], yd[idx], rcond=None)[0][0])
                lo, hi = np.quantile(draws, [0.025, 0.975])
                row["pct_change_per_unit"] = _pct(b, unit)
                row["pct_lo"], row["pct_hi"] = _pct(lo, unit), _pct(hi, unit)
                res = g["reserve_days"].to_numpy().astype(float)
                cors = []
                for m in members:
                    if np.ptp(x[m]) > 0 and np.ptp(res[m]) > 0:
                        cors.append(np.corrcoef(_midrank(x[m]), _midrank(res[m]))[0, 1])
                if len(cors) >= MIN_JUDGES:
                    row["judge_corr_p10"] = float(np.quantile(cors, 0.1))
                    row["judge_corr_p50"] = float(np.median(cors))
                    row["judge_corr_p90"] = float(np.quantile(cors, 0.9))
                    row["judge_corr_share_positive"] = float(np.mean(np.array(cors) > 0))
            rows.append(row)
    schema = {
        "court_series": pl.String,
        "load_measure": pl.String,
        "unit": pl.Float64,
        "n_decisions": pl.Int64,
        "n_judges": pl.Int64,
        "pct_change_per_unit": pl.Float64,
        "pct_lo": pl.Float64,
        "pct_hi": pl.Float64,
        "judge_corr_p10": pl.Float64,
        "judge_corr_p50": pl.Float64,
        "judge_corr_p90": pl.Float64,
        "judge_corr_share_positive": pl.Float64,
    }
    return pl.DataFrame(rows, schema=schema).with_columns(
        pl.lit(
            "per cent change in (1 + reserve days) for `unit` more units of caseload, from a "
            "regression of log(1 + reserve days) on caseload with judge and hearing-year "
            f"effects; judges with at least {MIN_JUDGE_DECISIONS} decisions; 95% interval from "
            f"{N_BOOT} resamples of judges. " + BIAS
        ).alias("bias_statement")
    )
