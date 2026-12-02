"""Costs pilot: synthetic judgment blocks modelled on Tax Court wording (no real text)."""

from courtdelay.estimate import costs as c


def _doc(block: str, reasons: str = "[1] The issue is X. [2] The appeal is dismissed.") -> str:
    return (
        "A v. The King\nDocket: 2020-1(IT)G\nBETWEEN:\nA, Appellant,\nand\nHIS MAJESTY THE KING,"
        f"\nRespondent.\nJUDGMENT\n{block}\nSigned at Ottawa, Canada, this 1st day of May 2022."
        f"\n“X” X J.\nREASONS FOR JUDGMENT\nX J.\n{reasons}\nSigned at Ottawa, Canada.\n"
        "CITATION: 2022 TCC 1\n"
    )


def test_clause_directions():
    f = c.classify_clause
    assert f("The appeal is dismissed, without costs.")["direction"] == "none"
    assert f("The appeals are dismissed without cost.")["direction"] == "none"
    assert f("Each party shall bear its own costs.")["direction"] == "none"
    assert f("Costs are awarded to the Respondent.")["direction"] == "respondent"
    assert f("The Respondent shall pay costs of $1,000 to the Appellant.")["direction"] == (
        "appellant"
    )
    assert f("The parties have 30 days to make submissions as to costs.")["direction"] == (
        "deferred"
    )
    assert f("Costs will be in the cause.")["direction"] == "in_cause"
    assert f("The appeal is dismissed.") is None


def test_bare_with_costs_is_inferred_from_the_result():
    lost = c.classify_clause("The appeal from the reassessment is dismissed, with costs.")
    assert (lost["direction"], lost["inferred"]) == ("respondent", True)
    won = c.classify_clause("The appeal under section 160.2 of the Act is allowed, with costs.")
    assert (won["direction"], won["inferred"]) == ("appellant", True)


def test_motion_with_costs_needs_the_mover():
    assert c.classify_clause("The motion is dismissed, with costs.")["direction"] == (
        "awarded_unassigned"
    )
    r = c.classify_clause("The Respondent's motion to strike is dismissed, with costs.")
    assert (r["direction"], r["inferred"]) == ("appellant", True)
    r = c.classify_clause("The Crown's motion to quash the appeal is allowed, with costs.")
    assert r["direction"] == "respondent"


def test_referral_to_the_minister_is_not_an_award():
    r = c.classify_clause(
        "The appeal is allowed, without costs, and the matter is referred back to the "
        "Minister of National Revenue for reconsideration."
    )
    assert r["direction"] == "none"


def test_basis_and_amount():
    r = c.classify_clause(
        "The appeal is allowed on the basis that the expense of $12,868 is deductible, with "
        "costs awarded to the Appellant fixed at $1,000."
    )
    assert (r["direction"], r["basis"], r["amount"]) == ("appellant", "lump_sum", 1000.0)
    r = c.classify_clause("Costs are awarded to the Respondent in accordance with Tariff B.")
    assert (r["basis"], r["amount"]) == ("tariff", None)
    r = c.classify_clause("The Appellant is awarded costs on a solicitor and client basis.")
    assert r["basis"] == "elevated"
    assert c.classify_clause("The Appellant shall pay $35,000 as security for costs.") is None
    # a tax figure in the same clause is not a costs amount
    r = c.classify_clause(
        "The appeal is allowed, with costs, and the matter is referred back on the basis that "
        "the Appellant is entitled to a non-capital loss of $473,241.74."
    )
    assert (r["direction"], r["basis"], r["amount"]) == ("appellant", "unspecified", None)
    r = c.classify_clause("The Respondent is awarded $700 in costs for its motion.")
    assert (r["basis"], r["amount"]) == ("lump_sum", 700.0)


def test_recitals_are_skipped():
    block = (
        "UPON motion by the Respondent for:\n(a) an order striking the notice of appeal;\n"
        "(b) costs of this motion payable by the Appellant;\nAND UPON hearing the parties;\n"
        "IT IS ORDERED THAT:\n1) The motion is dismissed.\n2) There shall be no costs."
    )
    kept = c.operative_sentences(block)
    assert not any("payable by the Appellant" in s for s in kept)
    row = c.read_decision(_doc(block))
    assert (row["direction"], row["source"]) == ("none", "head")


def test_decision_roll_up_and_fallback():
    row = c.read_decision(_doc("The appeal is dismissed, with costs to the Respondent."))
    assert (row["direction"], row["outcome"], row["kind"]) == ("respondent", "lost", "judgment")
    mixed = c.read_decision(
        _doc(
            "1) The motion is dismissed, with costs to the Respondent.\n2) The appeal is "
            "dismissed, without costs."
        )
    )
    assert mixed["direction"] == "mixed"
    silent = c.read_decision(_doc("The appeal is dismissed."))
    assert (silent["direction"], silent["source"]) == ("silent", "none")
    tail = c.read_decision(
        _doc("The appeal is dismissed.", "[9] The appeal is dismissed, without costs.")
    )
    assert (tail["direction"], tail["source"]) == ("none", "tail")
    provisional = c.read_decision(
        _doc(
            "The appeal is dismissed, with costs. The parties shall have 30 days to reach an "
            "agreement on costs, failing which the Respondent may file written submissions."
        )
    )
    assert (provisional["direction"], provisional["quantum_deferred"]) == ("respondent", True)
    assert c.read_decision(None)["direction"] is None


def test_french_and_procedure():
    assert c.classify_clause("L'appel est rejeté, sans dépens.")["direction"] == "none"
    r = c.classify_clause("Des dépens au montant forfaitaire de 1 000$ sont accordés à l’appelant.")
    assert (r["direction"], r["amount"]) == ("appellant", 1000.0)
    assert c.procedure_of("2019-1234(IT)G") == "general"
    assert c.procedure_of("2019-1234(GST)I") == "informal"
    assert c.procedure_of("2019-1(EI), 2019-2(CPP)") == "ei_cpp_oas"
    assert c.procedure_of("2019-1(IT)APP") == "application"
    assert c.procedure_of("2019-1(IT)G, 2019-2(IT)I") == "mixed"
    assert c.procedure_of(None) == "unknown"


def test_split_outcome_and_summary_tables():
    import polars as pl

    split = c.read_decision(
        _doc(
            "The appeal numbered 2012-1(IT)G is allowed. The appeals numbered 2012-2(IT)G and "
            "2012-3(IT)G are dismissed, with costs."
        )
    )
    assert split["outcome"] == "split"
    d = pl.DataFrame(
        {
            "procedure": ["general"] * 5 + ["informal"] * 2,
            "year": [2020] * 7,
            "kind": ["judgment"] * 3 + ["costs_ruling"] + ["judgment"] * 3,
            "outcome_subject": ["appeal"] * 3 + [None, "motion", "appeal", "appeal"],
            "outcome": ["lost", "lost", "won", None, "won", "lost", "lost"],
            "direction": [
                "respondent",
                "respondent",
                "appellant",
                "appellant",
                "respondent",
                "none",
                "silent",
            ],
            "amount": [None, 1000.0, None, 50000.0, None, None, None],
        },
        schema_overrides={"amount": pl.Float64, "year": pl.Int32},
    )
    t = c.summary_tables(d)
    assert "citation" not in t.columns and t["bias_statement"].null_count() == 0
    g = t.filter((pl.col("table") == "direction") & (pl.col("procedure") == "General"))
    assert g["n"].sum() == 5 and set(g["n_total"]) == {5}
    crown = g.filter(pl.col("category") == "Costs to the Crown").row(0, named=True)
    assert crown["share"] == 0.6 and crown["share_lo"] < 0.6 < crown["share_hi"]
    res = t.filter((pl.col("table") == "result") & (pl.col("group") == "Appeal dismissed"))
    assert set(res["n_total"]) == {2}
    # the motion-only decision is not an appeal allowed
    won = t.filter((pl.col("table") == "result") & pl.col("group").str.starts_with("Appeal all"))
    assert set(won["n_total"]) == {1}
    amt = t.filter(pl.col("table") == "amount")
    assert sorted(amt["median"].to_list()) == [1000.0, 50000.0]
