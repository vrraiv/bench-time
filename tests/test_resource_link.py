"""Vacancy x delay linkage (estimate/resource_link.py) on synthetic series."""

from datetime import date

import numpy as np
import polars as pl

from courtdelay.estimate import resource_link as rl


def _quarters(n: int) -> list[date]:
    return [date(2010 + i // 4, 1 + 3 * (i % 4), 1) for i in range(n)]


def test_lag_correlations_find_the_planted_lag():
    rng = np.random.default_rng(1)
    n = 60
    x = rng.normal(size=n).cumsum()
    y = np.full(n, np.nan)
    y[3:] = 2.0 * x[:-3] + rng.normal(scale=0.1, size=n - 3)
    rows = rl.lag_correlations(x, y, "change", np.random.default_rng(2))
    best = max((r for r in rows if r["r"] is not None), key=lambda r: r["r"])
    assert best["lag_quarters"] == 3
    assert best["r"] > 0.95 and best["r_lo"] > 0.8
    assert best["n_pairs"] == n - 3 - 4  # lag 3, then a four-quarter difference


def test_lag_correlations_need_enough_pairs():
    x = np.arange(12, dtype=float)
    rows = rl.lag_correlations(x, x * 2, "level", np.random.default_rng(0))
    assert all(r["r"] is None for r in rows)  # 12 quarters is under MIN_PAIRS


def test_panel_blanks_small_quarters_and_stale_vacancies():
    q = _quarters(8)
    months = [date(d.year, d.month + k, 1) for d in q for k in range(3)]
    vac = pl.DataFrame(
        {
            "month": months,
            "court_code": ["FC"] * len(months),
            "in_office": [30] * len(months),
            "supernumerary": [5] * len(months),
            "vacancies": [3] * len(months),
            "vacancy_rate": [3 / 33] * len(months),
            # the last two quarters rest on a snapshot more than three months old
            "months_since_snapshot": [0] * 18 + [4, 5, 6, 7, 8, 9],
        }
    )
    meta = pl.DataFrame(
        {
            "court": ["FC"] * 45,
            "decision_date": [date(2010, 2, 1)] * 25 + [date(2010, 5, 1)] * 20,
            "file_numbers": ["IMM-1-10"] * 25 + ["T-1-10"] * 20,
            "hearing_mode": ["oral"] * 45,
            "hearing_after_decision": [False] * 45,
            "reserve_days": list(range(25)) + [200] * 20,
        }
    )
    p = rl.quarterly_panel(vac, meta, {})
    fc = p.filter(pl.col("court_series") == "FC").sort("quarter")
    assert fc.height == 8
    assert fc["reserve_p50_days"][0] == 12 and fc["reserve_n"][0] == 25
    assert fc["reserve_share_over_180d"][1] == 1.0
    assert fc["vacancy_fresh"].to_list() == [True] * 6 + [False] * 2
    imm = p.filter(pl.col("court_series") == "FC: immigration").sort("quarter")
    assert imm["reserve_n"][0] == 25 and imm["reserve_n"][1] is None
    other = p.filter(pl.col("court_series") == "FC: other").sort("quarter")
    assert other["reserve_p50_days"][1] == 200
    # a quarter with fewer than MIN_RESERVE_N decisions keeps its count but not its quantiles
    small = rl.reserve_by_quarter(meta.head(5))
    assert small["reserve_n"][0] == 5 and small["reserve_p50_days"][0] is None


def test_lag_profile_schema_and_pooled_row():
    rng = np.random.default_rng(3)
    n = 48
    frames = []
    for court in ("FC", "FCA", "TCC", "ONCA"):
        x = 0.1 + 0.02 * rng.normal(size=n).cumsum()
        y = 50 + 400 * np.roll(x, 2) + rng.normal(scale=0.5, size=n)
        frames.append(
            pl.DataFrame(
                {
                    "court": court,
                    "court_series": court,
                    "quarter": _quarters(n),
                    "vacancy_rate": x,
                    "judges_in_office": 30 + rng.normal(size=n),
                    "vacancy_fresh": True,
                    "reserve_p50_days": y,
                }
            )
        )
    prof = rl.lag_profile(pl.concat(frames))
    pooled = prof.filter(
        (pl.col("court_series") == rl.POOLED)
        & (pl.col("resource") == "vacancy_rate")
        & (pl.col("transform") == "change")
    ).sort("r", descending=True, nulls_last=True)
    assert pooled["lag_quarters"][0] == 2 and pooled["r"][0] > 0.9
    assert set(prof["transform"].unique()) == {"level", "change"}
    signs = prof.filter(pl.col("measure") == "reserve_p50_days").select(
        "resource", "expected_sign_if_vacancies_delay"
    )
    assert dict(signs.unique().iter_rows()) == {"vacancy_rate": "+", "judges_in_office": "-"}
