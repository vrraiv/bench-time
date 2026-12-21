"""Other courts of appeal (estimate/appeal_benchmark.py): header rules on synthetic text."""

from datetime import date

import polars as pl

from courtdelay.estimate import appeal_benchmark as ab

BC = """COURT OF APPEAL FOR BRITISH COLUMBIA
Citation: Alpha v. Beta, 2019 BCCA 1
Date: 20190605
Before:
The Honourable Madam Justice Example
On appeal from: An order of the Supreme Court of British Columbia, dated March 1, 2018
Place and Date of Hearing:
Vancouver, British Columbia
May 1 and 2, 2019
Place and Date of Judgment:
Vancouver, British Columbia
June 5, 2019
Written Reasons by:
The Honourable Madam Justice Example
"""
BC_ORAL = """COURT OF APPEAL FOR BRITISH COLUMBIA
ORAL REASONS FOR JUDGMENT
Date: 20020524
Before: The Honourable Mr. Justice Example
"""
NS = """NOVA SCOTIA COURT OF APPEAL
Date: 20120302
Appeal Heard: February 14, 2012, in Halifax, Nova Scotia
Held: Appeal allowed
"""
BC_WRITTEN = """COURT OF APPEAL FOR BRITISH COLUMBIA
Date: 20150514
Written Joint Submission Filed:
May 1, 2015
Place and Date of Judgment:
Vancouver, British Columbia
May 14, 2015
"""


def test_header_fields():
    f = ab.header_fields(BC, "BCCA")
    # the last hearing day, and not the lower-court date above it or the judgment date below
    assert f["hearing_last_date"] == date(2019, 5, 2) and f["hearing_dates_n"] == 2
    assert not f["oral_reasons"] and not f["written"]
    o = ab.header_fields(BC_ORAL, "BCCA")
    assert o["hearing_last_date"] is None and o["oral_reasons"]
    assert ab.header_fields(NS, "NSCA")["hearing_last_date"] == date(2012, 2, 14)
    w = ab.header_fields(BC_WRITTEN, "BCCA")
    assert w["written"] and w["hearing_last_date"] is None
    assert ab.header_fields(None, "BCCA")["hearing_last_date"] is None
    # older British Columbia headers write the day first
    old = BC.replace("May 1 and 2, 2019", "1 and 2 May 2019").replace("June 5, 2019", "5 June 2019")
    assert ab.header_fields(old, "BCCA")["hearing_last_date"] == date(2019, 5, 2)
    # the block stops at the next label, whatever it is called
    odd = BC.replace("Place and Date of Judgment:", "Written Submissions Received:")
    assert ab.header_fields(odd, "BCCA")["hearing_last_date"] == date(2019, 5, 2)
    # a "heard" near the end of a text is not this appeal's hearing
    late = NS + "x" * 6000 + "\nThe motion was heard on March 1, 2012.\n"
    assert ab.header_fields(late, "NSCA")["hearing_last_date"] == date(2012, 2, 14)


def test_by_court_year_counts_and_thresholds():
    n = 30
    other = pl.DataFrame(
        {
            "court": ["BCCA"] * n,
            "decision_date": [date(2020, 6, 1)] * n,
            # ten with no hearing date, five same-day, one misread (after the decision)
            "hearing_last_date": [None] * 10
            + [date(2020, 6, 1)] * 5
            + [date(2020, 7, 1)]
            + [date(2020, 5, 2)] * 14,
            "written": [False] * n,
        }
    ).with_columns(
        (pl.col("decision_date") - pl.col("hearing_last_date"))
        .dt.total_days()
        .alias("reserve_days")
    )
    onca = pl.DataFrame(
        {
            "court": ["ONCA"] * 25,
            "decision_date": [date(2020, 3, 1)] * 25,
            "hearing_last_date": [date(2020, 2, 20)] * 25,
            "written": [False] * 25,
            "reserve_days": [10] * 25,
        }
    )
    t = ab.by_court_year(other, onca)
    bc = t.filter(pl.col("court") == "BCCA").row(0, named=True)
    assert bc["n_decisions"] == 30 and bc["n_with_reserve"] == 19 and bc["n_reserved"] == 14
    assert abs(bc["hearing_date_read_share"] - 20 / 30) < 1e-9 and not bc["usable"]
    assert abs(bc["misread_share"] - 1 / 20) < 1e-9
    assert bc["reserved_p50_days"] is None  # 14 reserved decisions is under the minimum of 20
    on = t.filter(pl.col("court") == "ONCA").row(0, named=True)
    assert on["usable"] and on["reserved_p50_days"] == 10 and on["same_day_share"] == 0
    # written matters are left out of the reserve-time figures; many rejected dates: not usable
    wr = onca.with_columns(pl.Series("written", [True] * 5 + [False] * 20))
    assert ab.by_court_year(other, wr).filter(pl.col("court") == "ONCA")["n_with_reserve"][0] == 20
    bad = onca.with_columns(pl.Series("reserve_days", [-3] * 3 + [10] * 22))
    assert not ab.by_court_year(other, bad).filter(pl.col("court") == "ONCA")["usable"][0]
    assert on["court_name"] == "Ontario"
