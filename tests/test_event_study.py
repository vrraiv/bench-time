"""OCJ event study (estimate/event_study.py) on synthetic editions."""

import polars as pl

from courtdelay.estimate import event_study as es

REGIONS = ["east overview", "west overview", es.TORONTO_REGION]


def _months(start: str, n: int) -> list[str]:
    return [es._add_months(start, k) for k in range(n)]


def _editions(bad_block: tuple[int, int] | None = None):
    """Yearly editions, each holding its own year, with a province sheet that is the
    disposal-weighted average of the regions. ``bad_block`` = (edition, year) whose region
    sheets are off by 30 days, as a mislabelled block would be."""
    dr, cr = [], []
    for month in _months("2013-01", 13 * 12):
        year = int(month[:4])
        days_by_region = {}
        for i, reg in enumerate(REGIONS):
            if reg == es.TORONTO_REGION and year == 2023:
                continue  # Toronto missing in 2023, as in the court's files
            disposed = 1000.0 * (i + 1)
            # after the event month every region is 10 days slower; a seasonal bump each July
            days = (
                100.0 + 20 * i + (10 if month >= "2016-07" else 0) + (5 if month[5:] == "07" else 0)
            )
            days_by_region[reg] = (days, disposed)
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
            shown = days + (30 if bad_block == (year, year) and i == 0 else 0)
            # like the court's, the 2021 edition labels its region sheets three months early
            label = es._add_months(month, -3) if year == 2021 else month
            dr.append(
                {
                    **base,
                    "month": label,
                    "source_year": year,
                    "avg_days_all": shown,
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
        tot = sum(d for _, d in days_by_region.values())
        prov = sum(v * d for v, d in days_by_region.values()) / tot
        pbase = {
            "unit_type": "province",
            "unit_key": "provincial overview",
            "month": month,
            "case_type": "all",
            "avg_appearances": 6.0,
            "pct_over_18m": 0.03,
        }
        dr.append({**pbase, "source_year": year, "avg_days_all": prov})
        if "2024-10" <= month < "2026-01":
            dr.append({**pbase, "source_year": 2026, "avg_days_all": prov + 100})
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
    # the 2021 edition's region sheets are labelled three months early and are moved back
    assert abs(jun["2021-06"] - 123.3333) < 1e-3 and abs(jun["2021-07"] - 128.3333) < 1e-3


def test_a_block_that_does_not_add_up_to_its_province_sheet_is_not_used():
    dr, cr = _editions(bad_block=(2019, 2019))
    v = es.block_validity(es._shift_2021(dr), cr)
    bad = v.filter(~pl.col("valid"))
    assert bad.select("edition", "year").rows() == [(2019, 2019)]
    assert bad["months_within_2_days"][0] == 0
    m = es.consistent_monthly(dr, cr)
    vals = dict(zip(m["month"], m["avg_days_all"], strict=True))
    assert vals["2019-06"] is None and vals["2018-06"] is not None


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
    brk = es.edition_break(dr).filter(pl.col("measure") == "avg_days_all")
    assert brk["month"].to_list() == _months("2025-01", 12)
    assert (brk["edition_2026"] - brk["edition_2025"]).round(6).unique().to_list() == [100.0]


def test_courthouse_spread_needs_ten_courthouses():
    dr, cr = _editions()
    ch_dr = dr.with_columns(pl.lit("courthouse").alias("unit_type"))
    ch_cr = cr.with_columns(pl.lit("courthouse").alias("unit_type"))
    s = es.courthouse_spread(ch_dr, ch_cr)
    assert s.height == 18 and s["n_courthouses"].max() <= 3
    assert s["p50"].null_count() == s.height


def test_clean_editions_repairs_labels_and_blank_zeros():
    base = {
        "case_type": "all",
        "avg_days_all": 100.0,
        "pct_under_10m": 0.9,
        "pct_10_15m": 0.1,
        "pct_15_18m": 0.0,
    }
    rows = [
        # 2021 edition: region sheets labelled three months early; the province sheet is right
        {
            **base,
            "unit_type": "region",
            "unit_key": "east overview",
            "month": "2019-10",
            "source_year": 2021,
            "pct_over_18m": 0.0,
        },
        {
            **base,
            "unit_type": "province",
            "unit_key": "provincial overview",
            "month": "2020-01",
            "source_year": 2021,
            "pct_over_18m": 0.0,
        },
        # a blank over-18-month share where the other bands already sum to one is a zero
        {
            **base,
            "unit_type": "courthouse",
            "unit_key": "barrie",
            "month": "2023-05",
            "source_year": 2024,
            "pct_over_18m": None,
        },
        # ... but not where the bands do not sum to one
        {
            **base,
            "unit_type": "courthouse",
            "unit_key": "orillia",
            "month": "2023-05",
            "source_year": 2024,
            "pct_over_18m": None,
            "pct_under_10m": 0.5,
        },
    ]
    cr = pl.DataFrame(
        {
            "case_type": ["all"],
            "unit_type": ["region"],
            "unit_key": ["east overview"],
            "month": ["2020-01"],
            "source_year": [2021],
            "disposed": [10.0],
        }
    )
    out = es.clean_editions(pl.DataFrame(rows), cr)
    got = {
        (r["source_year"], r["unit_key"]): (r["month"], r["pct_over_18m"]) for r in out.to_dicts()
    }
    assert got[(2021, "east overview")][0] == "2020-01"
    assert got[(2021, "provincial overview")][0] == "2020-01"
    assert got[(2024, "barrie")] == ("2023-05", 0.0) and got[(2024, "orillia")][1] is None


def test_edition_agreement_flags_a_shifted_edition():
    rows = []
    for ed, months in (
        (2020, ["2020-01", "2020-02", "2020-03"]),
        (2021, ["2019-10", "2019-11", "2019-12"]),
    ):
        for i, m in enumerate(months):
            rows.append(
                {
                    "case_type": "all",
                    "unit_type": "region",
                    "unit_key": "east overview",
                    "month": m,
                    "source_year": ed,
                    "avg_days_all": 100.0 + i,
                    "pct_under_10m": 1.0,
                    "pct_10_15m": 0.0,
                    "pct_15_18m": 0.0,
                    "pct_over_18m": 0.0,
                }
            )
    df = pl.DataFrame(rows)
    assert es.edition_agreement(df).height == 0  # as labelled, the editions share no month
    fixed = es.edition_agreement(es._shift_2021(df))
    assert fixed["unit_months_shared"][0] == 3 and fixed["share_identical"][0] == 1.0
