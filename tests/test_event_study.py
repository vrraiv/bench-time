"""OCJ event study (estimate/event_study.py) on synthetic editions."""

import polars as pl

from courtdelay.estimate import event_study as es

REGIONS = ["east overview", "west overview", es.TORONTO_REGION]


def _months(start: str, n: int) -> list[str]:
    return [es._add_months(start, k) for k in range(n)]


def _editions():
    dr, cr = [], []
    for month in _months("2013-01", 13 * 12):
        year = int(month[:4])
        for i, reg in enumerate(REGIONS):
            if reg == es.TORONTO_REGION and year == 2023:
                continue  # Toronto missing in 2023, as in the court's files
            disposed = 1000.0 * (i + 1)
            # after the event month every region is 10 days slower; a seasonal bump each July
            days = (
                100.0 + 20 * i + (10 if month >= "2016-07" else 0) + (5 if month[5:] == "07" else 0)
            )
            base = {"unit_type": "region", "unit_key": reg, "month": month, "case_type": "all"}
            cr.append(
                {
                    **base,
                    "source_year": year,
                    "received": disposed,
                    "disposed": disposed,
                    "pending_net_bench_warrants": 5 * disposed,
                }
            )
            dr.append(
                {
                    **base,
                    "source_year": year,
                    "avg_days_all": days,
                    "avg_appearances": 6.0,
                    "pct_over_18m": 0.03,
                }
            )
            if "2024-10" <= month < "2026-01":  # a later edition, changed definition
                dr.append(
                    {
                        **base,
                        "source_year": 2026,
                        "avg_days_all": days + 100,
                        "avg_appearances": 9.0,
                        "pct_over_18m": 0.1,
                    }
                )
    return pl.DataFrame(dr), pl.DataFrame(cr)


def test_series_excludes_toronto_and_the_2026_edition():
    dr, cr = _editions()
    m = es.consistent_monthly(dr, cr)
    assert m["n_regions"].unique().to_list() == [2]
    assert m["disposed"].unique().to_list() == [3000.0]  # east 1000 + west 2000, never Toronto
    jun = dict(zip(m["month"], m["avg_days_all"], strict=True))
    # disposal-weighted: (100 * 1000 + 120 * 2000) / 3000, plus 10 after July 2016
    assert abs(jun["2015-06"] - 113.3333) < 1e-3
    assert abs(jun["2025-06"] - 123.3333) < 1e-3  # the 2026 edition's +100 is not used
    late = m.filter(pl.col("month") >= "2026-01")
    assert late.height == 0 or late["avg_days_all"].null_count() == late.height


def test_event_table_removes_the_seasonal_pattern():
    dr, cr = _editions()
    e = es.event_table(es.consistent_monthly(dr, cr)).filter(
        (pl.col("event") == "jordan") & (pl.col("measure") == "avg_days_all")
    )
    assert e.height == 2 * es.WINDOW + 1
    d = dict(zip(e["offset_months"], e["diff_same_month"], strict=True))
    assert all(abs(d[k]) < 1e-9 for k in range(-12, 0))  # the base year compared with itself
    # the event month is July: its base is July of the year before, so the July bump drops out
    assert abs(d[0] - 10) < 1e-9 and abs(d[12] - 10) < 1e-9 and abs(d[5] - 10) < 1e-9
    assert abs(d[-24] - 0) < 1e-9


def test_edition_break_reports_the_overlap():
    dr, cr = _editions()
    # the synthetic 2025 edition holds the 2025 months; the 2026 edition starts 2024-10
    brk = es.edition_break(dr, cr).filter(pl.col("measure") == "avg_days_all")
    assert brk["month"].to_list() == _months("2025-01", 12)
    assert (brk["edition_2026"] - brk["edition_2025"]).round(6).unique().to_list() == [100.0]


def test_courthouse_spread_needs_ten_courthouses():
    dr, cr = _editions()
    ch_dr = dr.with_columns(pl.lit("courthouse").alias("unit_type"))
    ch_cr = cr.with_columns(pl.lit("courthouse").alias("unit_type"))
    s = es.courthouse_spread(ch_dr, ch_cr)
    assert s.height == 18 and s["n_courthouses"].max() <= 3
    assert s["p50"].null_count() == s.height
