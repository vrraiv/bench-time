from datetime import date

import polars as pl

from courtdelay.estimate import linkage as lk


def test_normalise_fc_key():
    assert lk.normalise_fc_key(" t-0123-19") == "T-123-19"
    assert lk.normalise_fc_key("IMM-12345-23") == "IMM-12345-23"
    assert lk.normalise_fc_key("T-12") is None  # truncated
    assert lk.normalise_fc_key("08-A-12") is None  # FCA pre-appeal motion number
    assert lk.normalise_fc_key(None) is None
    assert lk.key_year("A-5-98") == 1998 and lk.key_year("T-5-24") == 2024


def _meta():
    rows = [
        # final judgment on a census file, hearing recorded on the docket
        ("2020 FC 1", "FC", date(2020, 6, 1), date(2020, 3, 2), date(2020, 3, 3), "T-10-19"),
        # interlocutory decision on the same file; two files cited, one malformed
        ("2019 FC 9", "FC", date(2019, 9, 1), None, None, "T-10-19;T-12"),
        ("2021 FC 2", "FC", date(2021, 1, 5), date(2020, 12, 1), date(2020, 12, 1), "T-77-20"),
        ("2021 FC 3", "FC", date(2021, 2, 5), None, None, "T-78-20"),  # dropped as sealed
        ("2012 FC 4", "FC", date(2012, 2, 5), None, None, "T-5-11"),  # before the census
        ("2024 FC 5", "FC", date(2024, 2, 5), None, None, "IMM-5-23"),  # sampled stratum
    ]
    return pl.DataFrame(
        [
            {
                "citation_en": c,
                "citation_fr": None,
                "court": court,
                "decision_date": dd,
                "hearing_date": h0,
                "hearing_last_date": h1,
                "hearing_mode": None,
                "file_numbers": f,
            }
            for c, court, dd, h0, h1, f in rows
        ],
        schema_overrides={"citation_fr": pl.String, "hearing_mode": pl.String},
    )


def test_link_statuses_and_entry_matches():
    dockets = pl.DataFrame(
        {
            "docket": ["T-10-19"],
            "date_filed": [date(2019, 1, 4)],
            "proceeding_type": ["Application"],
            "nature": ["synthetic"],
            "final_disposition_date": [date(2020, 6, 1)],
            "hearing_date": [date(2019, 8, 1)],
            "judgment_date": [date(2019, 9, 3)],
        }
    )
    entries = pl.DataFrame(
        {
            "docket": ["T-10-19"] * 4,
            "entry_date": [
                date(2019, 9, 3),
                date(2020, 3, 3),
                date(2020, 6, 1),
                date(2019, 8, 1),
            ],
            "entry_type": ["order", "hearing", "judgment", "hearing"],
            "hearing_subject": [None, "judicial_review", None, "case management conference"],
            "is_final": [False, False, True, False],
        }
    )
    keys = lk.decision_keys(_meta(), ["FC"], lk.normalise_fc_key)
    assert keys.height == 7
    out = lk.link_decisions(
        keys,
        dockets,
        entries,
        census={"T": (2018, 2026)},
        sample={"IMM": (2023, 2026)},
        dropped=pl.DataFrame({"docket": ["T-78-20"]}),
    )
    assert out.height == 7
    st = {(r["decision_id"], r["file_raw"]): r for r in out.iter_rows(named=True)}
    final = st[("2020 FC 1", "T-10-19")]
    assert final["status"] == "linked" and final["entry_match"] == "exact"
    assert final["hearing_match"] == "exact" and final["decision_is_final"] is True
    assert final["hearing_entry_is_conference"] is False
    assert final["filing_to_decision_days"] == 514
    inter = st[("2019 FC 9", "T-10-19")]
    assert inter["entry_match"] == "within_7d" and inter["decision_is_final"] is False
    assert inter["hearing_match"] is None  # the decision states no hearing date
    assert st[("2019 FC 9", "T-12")]["status"] == "bad_key"
    assert st[("2021 FC 2", "T-77-20")]["status"] == "in_frame_no_docket"
    assert st[("2021 FC 3", "T-78-20")]["status"] == "sealed_dropped"
    assert st[("2012 FC 4", "T-5-11")]["status"] == "out_of_frame"
    assert st[("2024 FC 5", "IMM-5-23")]["status"] == "sample_frame"
    rates = lk.match_rates(out)
    # census frame only: the 2012 and immigration decisions are not counted as misses
    assert rates["n_decision_files"].sum() == 4
    assert "judges_line" not in out.columns


def test_tcc_keys():
    assert lk.normalise_tcc_key("2019-0123 (it) g") == "2019-123(IT)G"
    assert lk.normalise_tcc_key("2019-45(GST)APP") == "2019-45(GST)APP"
    assert lk.normalise_tcc_key("2018-826(EI)") == "2018-826(EI)"
    assert lk.normalise_tcc_key("97-1896(IT)G") == "1997-1896(IT)G"
    assert lk.normalise_tcc_key("2019-45") is None
    assert lk.tcc_key_parts("2019-123(IT)G") == ("TCC", 2019)


def test_scc_appeal_from_fca():
    head = "ON APPEAL FROM THE FEDERAL COURT OF APPEAL\nSynthetic headnote. "
    stated = head + "APPEAL from a judgment of the Federal Court of Appeal (X J.A.), 2019 FCA 123"
    assert lk.scc_appeal_from_fca(stated, ["2015 FCA 9"], 2021) == ("2019 FCA 123", "stated")
    # no stated judgment: the most recent FCA decision cited, not one dated after this decision
    cited = ["2012 FCA 5", "2019 FCA 77", "2019 FCA 8", "2023 FCA 1", "2008 SCC 9"]
    assert lk.scc_appeal_from_fca(head, cited, 2021) == ("2019 FCA 77", "latest_cited")
    assert lk.scc_appeal_from_fca(
        "ON APPEAL FROM THE COURT OF APPEAL FOR ONTARIO", cited, 2021
    ) == (
        None,
        None,
    )
    assert lk.scc_appeal_from_fca(head, [], 2021) == (None, None)


# -- IRB file numbers and tribunal links (synthetic values) -------------------------------


def test_irb_file_numbers_from_entries():
    from courtdelay.common.tribunal import irb_file_numbers

    texts = [
        "Application for leave and judicial review against a decision of the RAD, "
        "file no. tb9-12345, dated 2019-05-01",
        "Related file TB9 - 12346 and TB9-12345 again",
        None,
        "Order dated 01-JUN-2019 (no file number)",
    ]
    assert irb_file_numbers(texts) == "TB9-12345;TB9-12346"
    assert irb_file_numbers(["nothing here", None]) is None


def test_irb_links_status_by_gap():
    from datetime import date

    from courtdelay.estimate import linkage

    dockets = pl.DataFrame(
        {
            "docket": ["IMM-1-19", "IMM-2-19", "IMM-3-19"],
            "date_filed": [date(2019, 5, 20), date(2019, 1, 2), date(2019, 12, 1)],
            "irb_file_numbers": ["TB9-00001", "TB9-00002", "TB9-00003;MB9-00004"],
        }
    )
    trib = pl.DataFrame(
        {
            "tribunal": ["RAD", "RAD", "RPD", "RPD"],
            "citation_en": ["TB9-00001", "TB9-00002", "TB9-00003", "XX"],
            "decision_date": [
                date(2019, 5, 1),
                date(2019, 3, 1),
                date(2019, 1, 1),
                date(2019, 1, 1),
            ],
            "file_numbers": ["TB9-00001", "TB9-00002", "TB9-00003", "VC0-99999"],
        }
    )
    links = linkage.irb_links(dockets, trib)
    status = dict(zip(links["docket"], links["status"], strict=True))
    assert status == {
        "IMM-1-19": "plausible",
        "IMM-2-19": "filed_before_decision",
        "IMM-3-19": "filed_late",
    }
    rates = linkage.irb_link_rates(
        dockets.with_columns(pl.lit(2019).alias("filing_year")), links, "filing_year"
    )
    r = rates.row(0, named=True)
    assert r["n_files"] == 3 and r["linked_share"] == 1.0
    assert abs(r["linked_plausible_share"] - 1 / 3) < 1e-9
    assert r["n_linked_rad"] == 2 and r["n_linked_rpd"] == 1


def test_scc_decision_case_links():
    from datetime import date

    from courtdelay.estimate import linkage

    meta = pl.DataFrame(
        {
            "court": ["SCC", "SCC", "SCC", "FCA"],
            "citation_en": ["2020 SCC 1", "2021 SCC 2", "2009 SCC 3", "2020 FCA 1"],
            "decision_date": [
                date(2020, 3, 1),
                date(2021, 6, 1),
                date(2009, 1, 1),
                date(2020, 1, 1),
            ],
            "file_numbers": ["38001", "38002; 38003", "32000", "A-1-19"],
        }
    )
    cases = pl.DataFrame(
        {
            "case_no": [38001, 38002],
            "judgment_date": [date(2020, 3, 1), date(2021, 1, 15)],
            "written_reasons_date": [None, date(2021, 6, 1)],
            "hearing_date": [date(2019, 11, 1), date(2021, 1, 15)],
        }
    )
    sl = linkage.scc_decision_case_links(meta, cases)
    got = {
        (r["decision_id"], r["case_no"]): (r["status"], r["date_agrees"])
        for r in sl.iter_rows(named=True)
    }
    assert got == {
        ("2020 SCC 1", 38001): ("linked", True),
        ("2021 SCC 2", 38002): ("linked", True),  # reasons after a bench judgment
        ("2021 SCC 2", 38003): ("no_case_page", False),
        ("2009 SCC 3", 32000): ("out_of_frame", False),
    }


def test_judgment_named_files():
    from courtdelay.sources import s10_fc_fca_dockets as s10

    ents = [
        {"RE_NO": 3, "RECORDED_ENTRY": "Notice of appeal filed (see also A-2-11)"},
        {"RE_NO": 9, "RECORDED_ENTRY": "Judgment dated 16-DEC-2011 ... reasons in A-1-11, A-3-11"},
    ]
    assert s10.judgment_named_files(ents, "A-3-11") == "A-1-11"
    assert s10.judgment_named_files([{"RE_NO": 1, "RECORDED_ENTRY": "Order"}], "A-3-11") is None


def test_recover_links_lead_file_and_body_text_within_window():
    from datetime import date

    from courtdelay.estimate import linkage

    dockets = pl.DataFrame(
        {
            "docket": ["A-2-11", "A-3-11", "T-9-22", "A-4-11"],
            "final_disposition_type": ["judgment", "judgment", "judgment", "discontinuance"],
            "final_disposition_date": [date(2011, 12, 16)] * 2 + [date(2023, 3, 16)] * 2,
            "judgment_named_files": ["A-1-11", None, "T-8-22", "A-1-11"],
        }
    )
    keys = pl.DataFrame(
        {
            "key": ["A-1-11", "T-8-22"],
            "decision_id": ["2011 FCA 1", "2022 FC 5"],
            "decision_date": [date(2011, 12, 16), date(2022, 11, 11)],  # T-8-22: 125 days off
        }
    )
    meta = pl.DataFrame(
        {
            "court": ["FCA", "FC"],
            "citation_en": ["2011 FCA 1", "2022 FC 5"],
            "citation_fr": [None, None],
            "decision_date": [date(2011, 12, 15), date(2022, 11, 11)],
            "text_file_numbers": ["A-1-11;A-3-11", "T-8-22"],
        }
    )
    rec = linkage.recover_links(dockets, keys, meta, linked={"A-1-11", "T-8-22"})
    got = {(r["docket"], r["basis"]) for r in rec.iter_rows(named=True)}
    assert got == {("A-2-11", "lead_file"), ("A-3-11", "body_text")}
