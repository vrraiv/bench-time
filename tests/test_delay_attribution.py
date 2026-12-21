"""s. 11(b) pilot (estimate/delay_attribution.py): passage selection and the summary table."""

import json
from datetime import date

import polars as pl

from courtdelay.estimate import delay_attribution as da

TEXT = """COURT OF APPEAL FOR ONTARIO
Header line that is not a numbered paragraph.
[1] The appellant was convicted of fraud.
[2] He argues his right under s. 11(b) of the Charter was infringed by unreasonable delay.
[3] The trial was long and the evidence was detailed.
[4] The total delay was 34 months. Defence delay was 6 months, leaving a net delay of 28 months.
[5] The presumptive ceiling in the provincial court is 18 months.
[6] Costs are not sought.
"""


def test_passages_keep_the_delay_paragraphs_in_order():
    p = da.passages(TEXT)
    assert "[4] The total delay" in p and "[5] The presumptive ceiling" in p and "[2]" in p
    assert "Header line" not in p and "[6]" not in p and "[3]" not in p
    assert p.index("[2]") < p.index("[4]") < p.index("[5]")
    # under a tight limit the paragraphs with figures win over the one that only names s. 11(b)
    short = da.passages(TEXT, limit=170)
    assert "[4]" in short and "[2]" not in short


def _cand(n_each: int = 12) -> pl.DataFrame:
    rows = []
    for k, d in enumerate([date(2012, 5, 1), date(2018, 5, 1), date(2022, 5, 1)]):
        for i in range(n_each):
            rows.append(
                {
                    "court": "ONCA",
                    "citation": f"{d.year} ONCA {i + 1}",
                    "decision_date": d,
                    "url": "https://example.org/",
                    "n_mentions": 5,
                    "restricted": i == 0,
                    "mentions_jordan": 0 if k == 0 else 9,
                    "mentions_morin": 9 if k == 0 else 1,
                    "says_institutional_delay": k == 0,
                    "says_net_delay": k > 0,
                    "passages": "[1] text that must never reach a table",
                }
            )
    return pl.DataFrame(rows)


def test_summary_counts_and_shares(tmp_path):
    cand = _cand()
    s = da.summary(cand, None)
    assert "passages" not in s.columns and s.height == 3
    assert (
        s["n_decisions"].to_list() == [12, 12, 12]
        and s["n_restricted_dropped"].to_list() == [1] * 3
    )
    assert s["says_institutional_delay_share"].to_list() == [1.0, 0.0, 0.0]
    assert s["n_read"].null_count() == 3
    recs = []
    for r in cand.filter(~pl.col("restricted")).iter_rows(named=True):
        morin = r["decision_date"].year == 2012
        recs.append(
            {
                "citation": r["citation"],
                "is_11b_ruling": True,
                "framework": "morin" if morin else "jordan",
                "trial_court": "provincial",
                "outcome": "stay" if r["citation"].endswith(" 2") else "no_stay",
                "confidence": "high",
                "total_delay_months": 30.0,
                "defence_delay_months": 6.0,
                "net_delay_months": None if morin else 24.0,
                "institutional_delay_months": 12.0 if morin else None,
                "ceiling_months": None if morin else 18.0,
                # one Morin record carries a figure the reader flagged as not a clean one
                "notes": "combined Crown/institutional figure"
                if r["citation"].endswith(" 3")
                else "",
            }
        )
    (tmp_path / da.READINGS).write_text(json.dumps(recs), encoding="utf-8")
    s = da.summary(cand, da.load_readings(tmp_path))
    morin, _, late = s.iter_rows(named=True)
    assert morin["n_read"] == 11 and morin["n_rulings"] == 11
    assert (
        morin["n_institutional_stated"] == 10 and morin["n_institutional_combined_or_partial"] == 1
    )
    assert morin["institutional_share_p50"] == 0.4 and morin["net_p50"] is None
    assert late["institutional_share_p50"] is None and late["net_p50"] == 24.0
    assert late["net_over_ceiling_share"] == 1.0 and late["defence_share_p50"] == 0.2
    assert abs(late["stay_share"] - 1 / 11) < 1e-9
    assert late["n_outcome_known"] == 11 and late["n_net_and_ceiling_stated"] == 11


def test_reading_sheet_is_blank_and_skips_restricted():
    sheet = da.reading_sheet(_cand(), n=15)
    assert sheet.height == 15 and "passages" not in sheet.columns
    assert not any(c.endswith(" 1") for c in sheet["citation"])  # the restricted ones
    assert sheet["total_delay_months"].null_count() == 15 and sheet["outcome"].null_count() == 15
