"""Representation-type pilot: block extraction and seed rules on synthetic pages (no real names)."""

from courtdelay.estimate.representation import extract_sides, not_counsel, rule_label

FC_PAGE = """STYLE OF CAUSE:
A.B. v THE MINISTER OF CITIZENSHIP AND IMMIGRATION
SOLICITORS OF RECORD:
Example & Associates
Barristers and Solicitors
Toronto, Ontario
For The Applicant
Attorney General of Canada
Toronto, Ontario
FOR THE RESPONDENT
"""

FC_SELF_PAGE = """SOLICITORS OF RECORD:
Attorney General of Canada
Vancouver, British Columbia
For The Respondent
"""

TCC_PAGE = """COUNSEL OF RECORD:
For the Appellant:
Name:
[BLANK/EN BLANC]
Firm:
[BLANK/EN BLANC]
For the Respondent:
Jane Sample
Deputy Attorney General of Canada
Ottawa, Canada
"""


def test_name_first_layout():
    sides = extract_sides(FC_PAGE)
    assert [s for s, _ in sides] == ["first", "other"]
    assert rule_label(sides[0][1]) == "private"
    assert rule_label(sides[1][1]) == "gov_federal"


def test_self_represented_side_is_left_out():
    sides = extract_sides(FC_SELF_PAGE)
    assert [s for s, _ in sides] == ["other"]


def test_role_first_layout_blank_fields():
    sides = extract_sides(TCC_PAGE)
    assert [s for s, _ in sides] == ["first", "other"]
    assert sides[0][1] == ""
    assert rule_label(sides[0][1]) == "self_or_none"
    assert rule_label(sides[1][1]) == "gov_federal"


def test_no_block():
    assert extract_sides("no closing page here") is None


def test_rules():
    assert rule_label("Refugee Law Office\nToronto, Ontario") == "legal_aid_clinic"
    assert rule_label("Ministry of the Attorney General\nToronto, Ontario") == "other_public"
    assert rule_label("Canadian Transportation Agency\nGatineau, Quebec") == "other_public"
    assert rule_label("Sample Tremblay S.E.N.C.R.L.\nMontréal, Quebec") == "private"
    assert rule_label("Doe & Roe\nCalgary, Alberta") == "unknown"
    # the other side's "(on his own behalf)" line sits above the Crown's entry
    assert rule_label("(ON HIS OWN BEHALF)\nAttorney General of Canada\nOttawa, Ontario") == (
        "gov_federal"
    )
    assert rule_label("Representing himself in person") == "self_or_none"


def test_party_heading_is_not_counsel():
    assert not_counsel("THE MINISTER OF HEALTH")
    assert not_counsel("(SAMPLE AIRLINE INC.)")
    assert not not_counsel("SAMPLE LLP\nTORONTO, ON")
    assert rule_label("INFORMATION COMMISSIONER OF CANADA") == "not_counsel"
