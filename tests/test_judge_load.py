"""Reserve time against caseload (estimate/judge_load.py) on synthetic decisions."""

from datetime import date

import numpy as np
import polars as pl

from courtdelay.estimate import judge_load as jl


def _meta(rows):
    return pl.DataFrame(
        rows,
        schema={
            "court": pl.String,
            "judges_line": pl.String,
            "decision_date": pl.Date,
            "reserve_days": pl.Int64,
            "file_numbers": pl.String,
            "hearing_mode": pl.String,
            "hearing_after_decision": pl.Boolean,
        },
        orient="row",
    )


def test_load_measures_are_fixed_on_the_hearing_day():
    j = "The Honourable Madam Justice Testcase"
    d0 = date(2015, 1, 1)
    rows = [
        ("FC", j, d0, 0, "T-1-14", "oral", False),  # first decision: starts the clock
        ("FC", j, date(2016, 3, 1), 10, "T-2-15", "oral", False),  # heard 2016-02-20
        ("FC", j, date(2016, 6, 1), 120, "IMM-3-15", "oral", False),  # heard 2016-02-02
        ("FC", j, date(2016, 6, 15), 5, "T-4-15", "oral", False),  # heard 2016-06-10
        ("FC", j, date(2016, 6, 20), None, "T-5-15", "oral", False),  # no hearing date
        ("FC", "Associate Judge Other", date(2016, 6, 1), 3, "T-6-15", "oral", False),
        # a later decision of the court: the 2016 hearings are then more than a year old
        ("FC", j, date(2017, 12, 1), 2, "T-7-16", "oral", False),
    ]
    d = jl.decisions_with_load(_meta(rows)).sort("decision_date")
    assert "judges_line" not in d.columns
    assert d["court_series"].to_list() == ["FC: other", "FC: immigration", "FC: other"]
    # heard 2016-02-20: nothing issued in the year before; the matter heard 02-02 is waiting
    assert d["prior12m"][0] == 0 and d["under_reserve"][0] == 1 and d["heard12m"][0] == 1
    # heard 2016-02-02: nothing else waiting, nothing heard in the year before
    assert d["under_reserve"][1] == 0 and d["heard12m"][1] == 0
    # heard 2016-06-10: the two 2016 decisions were issued in the year before; none waiting
    assert d["prior12m"][2] == 2 and d["under_reserve"][2] == 0 and d["heard12m"][2] == 2
    assert d["year"].to_list() == [2016, 2016, 2016]  # the year of the hearing
    # the hearing of November 2017 is within a year of the court's last decision: left out
    assert d.height == 3


def _dec(n_judges: int, per_judge: int, slope: float, seed: int = 0) -> pl.DataFrame:
    """A decisions-with-load frame as decisions_with_load returns it, with a planted effect:
    log(1 + reserve) = judge effect + slope * prior12m + noise. Busier judges are quicker, so
    a comparison across judges would get the sign wrong."""
    rng = np.random.default_rng(seed)
    frames = []
    for j in range(n_judges):
        load = rng.integers(5, 40, per_judge) + 3 * j
        log_r = -0.08 * j + slope * load + rng.normal(scale=0.2, size=per_judge) + 3
        frames.append(
            pl.DataFrame(
                {
                    "court": "TCC",
                    "court_series": "TCC",
                    "judge": f"TCC|J{j}",
                    "reserve_days": np.round(np.expm1(log_r)).astype(np.int64),
                    "prior12m": load.astype(np.float64),
                    "heard12m": rng.integers(5, 40, per_judge).astype(np.float64),
                    "under_reserve": rng.integers(0, 12, per_judge).astype(np.float64),
                    "year": rng.integers(2015, 2020, per_judge),
                }
            )
        )
    return pl.concat(frames)


def test_within_judge_estimate_recovers_a_planted_slope():
    slope = 0.02
    w = jl.within_judge_table(_dec(12, 80, slope))
    assert "sample" not in w.columns  # no table for a subset of judges
    prior = w.filter(pl.col("load_measure") == "prior12m")
    assert prior["n_judges"][0] == 12 and prior["n_decisions"][0] == 960
    planted = 100 * (np.exp(slope * 10) - 1)  # about 22% per 10 decisions
    assert abs(prior["pct_change_per_unit"][0] - planted) < 3
    assert prior["pct_lo"][0] < planted < prior["pct_hi"][0]
    assert prior["judge_corr_share_positive"][0] == 1.0
    # the unrelated measure shows next to nothing (per 5 matters, against 22% per 10 decisions)
    other = w.filter(pl.col("load_measure") == "under_reserve")
    assert abs(other["pct_change_per_unit"][0]) < 3


def test_bins_withhold_small_judge_counts():
    b = jl.bins_table(_dec(3, 60, 0.02))
    assert b.height > 0 and b["n_judges"].max() <= 3
    assert b["reserve_p50_days"].null_count() == b.height  # fewer than five judges in every bin
    assert "judge" not in b.columns
    full = jl.bins_table(_dec(8, 60, 0.02))
    assert full.filter(pl.col("n_judges") >= 5)["reserve_p50_days"].null_count() == 0


def test_midrank_gives_ties_their_average_rank():
    r = jl._midrank(np.array([5.0, 1.0, 5.0, 5.0, 2.0]))
    assert r.tolist() == [4.0, 1.0, 4.0, 4.0, 2.0]
