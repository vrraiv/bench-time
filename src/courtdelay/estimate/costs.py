"""Costs in Tax Court decisions: a pilot reader for the judgment block (S3).

A published Tax Court decision opens with the formal judgment or order ("The appeal ... is
dismissed, without costs. Signed at Ottawa ...") and the reasons follow. This module reads the
costs disposition from that block, clause by clause, and rolls it up to the decision:

    direction   appellant            costs to the appellant or applicant (the taxpayer side)
                respondent           costs to the respondent (the Crown)
                none                 "without costs", "no order as to costs", each bears its own
                deferred             left to later submissions or agreement, nothing awarded yet
                awarded_unassigned   "with costs" on a motion: the side that moved is not read
                in_cause             costs in the cause (follow the final result)
                mixed                clauses disagree (e.g. motion with costs, appeal without)
                unread               costs are mentioned in the operative part but not classified
                silent               the judgment says nothing about costs
    basis       elevated (solicitor-client, substantial indemnity), lump_sum (fixed amount),
                tariff, unspecified
    amount      a dollar figure tied to costs wording in an award clause ("costs fixed at
                $1,000"); fees and disbursements are not summed, tax figures are ignored

A bare "with costs" names nobody; on an appeal or application the direction is inferred from
the result (dismissed -> respondent, allowed -> appellant) and flagged `direction_inferred`.
Recitals ("UPON motion by the respondent for ... costs") are skipped. When the judgment block
is silent the closing paragraphs of the reasons are read with the same rules (`source` says
which one supplied the label); where both speak, their agreement is an internal check.

Rules only, no model (pilot, 2026-12-01). Text is read in memory: outputs carry citation and
labels, and the party is a role, never a name. Tax Court tables are held back (CLAUDE.md).
"""

from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path

import polars as pl

from courtdelay.common import paths

log = logging.getLogger(__name__)

SINCE = 2016
DIRECTIONS = [
    "appellant",
    "respondent",
    "none",
    "deferred",
    "awarded_unassigned",
    "in_cause",
    "mixed",
    "unread",
    "silent",
]
AWARDS = {"appellant", "respondent", "awarded_unassigned", "in_cause"}

# -- finding the judgment block ----------------------------------------------------------------

REASONS_RE = re.compile(
    r"\n[ \t]*(?:(?:AMENDED|CORRECTED|FURTHER|SUPPLEMENTARY|ORAL|EDITED)\s+)*"
    r"(?:REASONS\s+(?:FOR|ON|RESPECTING)\b|MOTIFS\s+(?:DU|DE|DES|MODIFI|SUPPL)|"
    r"TRANSCRIPT OF (?:ORAL )?REASONS)",
    re.I,
)
TITLE_RE = re.compile(
    r"\n[ \t]*((?:(?:AMENDED|CORRECTED|FURTHER|MODIFI[ÉE]E?)\s+)*"
    r"(?:JUDGMENT|ORDER|JUGEMENT|ORDONNANCE)\b[^\n]{0,60})\n",
    re.I,
)
SIGNED_RE = re.compile(r"\bSigned\s+(?:at|this|in|on)\b|\bSigné(?:e)?\s+(?:à|ce|le)\b", re.I)
CITATION_PAGE_RE = re.compile(r"\n[ \t]*(?:CITATION|RÉFÉRENCE)\s*:", re.I)

RECITAL_RE = re.compile(
    r"^(?:and\s+|et\s+)?(?:upon|whereas|having\s+(?:read|heard|considered)|considering|"
    r"on\s+(?:reading|hearing)|after\s+(?:reading|hearing)|vu\b|attendu|apr[èe]s\s+avoir|"
    r"sur\s+requ[êe]te)",
    re.I,
)
OPERATIVE_CUE_RE = re.compile(
    r"it is (?:hereby |therefore )?(?:ordered|adjudged)|court (?:hereby |therefore )?orders|"
    r"now,? therefore|orders? that\b|in accordance with|la cour ordonne|il est ordonn[ée]|"
    r"en cons[ée]quence|conform[ée]ment aux motifs",
    re.I,
)
COSTS_WORD_RE = re.compile(
    r"\bcosts\b|\b(?:with|without|no|bill of) cost\b|\blump sum\b|substantial indemnity|"
    r"\bd[ée]pens\b|\b(?:sans|avec) frais\b",
    re.I,
)
# not a costs disposition: security for costs is a condition for going on, not an award
NOT_AWARD_RE = re.compile(
    r"security for (?:the |its |his |her |their )?[^.;]{0,25}costs|cautionnement", re.I
)

# -- reading one clause ------------------------------------------------------------------------

_FOLD = str.maketrans({"’": "'", "‘": "'"})  # _fold() also turns any space into a plain one
_SUBJECT = r"(appeals?|applications?|motions?|appels?|requ[êe]tes?|demandes?)"
OUTCOME_RE = re.compile(
    _SUBJECT + r"\b(?:[^.;]|\.(?=\S))*?\b(?:is|are|be|est|sont|soit)\s+(?:hereby\s+|therefore\s+)?"
    r"(dismissed|allowed in part|allowed|granted in part|granted|quashed|denied|struck|"
    r"rejet[ée]e?s?|accueillie?s? en partie|accueillie?s?|admis(?:e|es)? en partie|admis(?:e|es)?|"
    r"annul[ée]e?s?|radi[ée]e?s?)",
    re.I,
)
_LOST = re.compile(r"dismiss|quash|denied|struck|rejet|annul|radi")
_PARTIAL = re.compile(r"in part|en partie")

NONE_RE = re.compile(
    r"without (?:any )?(?:costs?|an award of costs)|"
    r"no (?:order|award)s? (?:as to|of|for|on|with respect to|respecting|regarding) costs|"
    r"no costs|costs (?:are|shall be|will be|is) not awarded|not (?:award|order)(?:ing)? "
    r"(?:any )?costs|bear (?:their|its|his|her) own costs|own costs|"
    r"sans (?:frais|d[ée]pens)|aucuns? d[ée]pens|ses propres d[ée]pens|leurs propres d[ée]pens",
    re.I,
)
DEFER_RE = re.compile(
    r"submissions?[^.;]{0,80}costs|representations?[^.;]{0,30}costs|costs submissions?|"
    r"costs[^.;]{0,60}(?:submissions?|representations?)|costs are sought|bill of costs?|"
    r"agree(?:ment)?[^.;]{0,25}costs|costs[^.;]{0,40}(?:reserved|to be (?:determined|addressed|"
    r"dealt with|decided|spoken to)|(?:will|shall) be (?:determined|addressed|dealt with|"
    r"decided))|costs[^.;]{0,20}left to|(?:issue|question|matter) of costs|speak to costs|"
    r"observations[^.;]{0,40}d[ée]pens|s'entendre sur les d[ée]pens|accord sur les d[ée]pens",
    re.I,
)
_A = r"(?:appellants?|applicants?|taxpayers?|appelant(?:e|s|es)?|requ[ée]rant(?:e|s|es)?)"
_R = r"(?:respondents?|crown|his majesty|her majesty|intim[ée]e?s?)"
# an award phrase does not run across these ("allowed, without costs, and the matter is
# referred back to the Minister" awards nothing to the Minister)
_NOT = r"(?!submission|agree|observation|without|referred|sans\b|renvoy)"
_CH = r"(?:[^.;]|\.(?=\S))"  # the full stop in "$5,000.00" or "160.2" does not end a clause
_GAP = rf"(?:{_NOT}{_CH}){{0,70}}?"
_LONG = rf"(?:{_NOT}{_CH}){{0,220}}?"
_PARTY = r"(?!appellant|respondent|applicant|appelant|intim)"


def _side_patterns(winner: str, loser: str) -> re.Pattern:
    return re.compile(
        rf"(?:costs?|d[ée]pens)\b{_GAP}\b(?:to|in favou?r of|for|[àa]|en faveur de)\s+"
        rf"(?:the\s+|this\s+|these\s+|l'|la\s+|le\s+)?{winner}|"
        rf"(?:costs?|d[ée]pens)\b{_LONG}\b(?:awarded|payable|granted|adjug[ée]s)\s+"
        rf"(?:to|[àa])\s+(?:the\s+|this\s+|these\s+|l'|la\s+|le\s+)?{winner}|"
        rf"{winner}\b(?:{_PARTY}[^.;]){{0,60}}?\b(?:awarded|entitled to|shall have|will have|"
        rf"is to have|are to have)\b{_GAP}(?:costs?|lump sum|substantial indemnity)|"
        rf"{winner}[^.;]{{0,15}}\ba droit aux d[ée]pens|"
        rf"(?:costs?|d[ée]pens)\b{_GAP}\b(?:payable|paid|borne|pay[ée]s|payables)\b"
        rf"[^.;]{{0,30}}?\b(?:by|par)\s+(?:the\s+|this\s+|these\s+|l'|la\s+|le\s+)?{loser}|"
        rf"{loser}\s+(?:shall|will|is to|are to|must|to)\s+pay{_GAP}costs?|"
        rf"costs?\s+against\s+(?:the\s+)?{loser}",
        re.I,
    )


TO_APPELLANT_RE = _side_patterns(_A, _R)
TO_RESPONDENT_RE = _side_patterns(_R, _A)
WITH_COSTS_RE = re.compile(
    r"with (?:one set of |fixed |\$[\d,.]+ in (?:total )?)?costs|"
    r"costs (?:are |shall be |will be |is )?(?:hereby )?awarded|"
    r"avec (?:d[ée]pens|frais)|d[ée]pens (?:sont |seront )?adjug[ée]s",
    re.I,
)
MOVER_RE = re.compile(
    rf"({_A}|{_R})(?:'s|s'|')?\s+(?:amended\s+)?motion|"
    rf"(?:motion|requ[êe]te)\s+(?:of|by|brought by|made by|de|pr[ée]sent[ée]e par)\s+"
    rf"(?:the\s+|this\s+|these\s+|l'|la\s+|le\s+)?({_A}|{_R})",
    re.I,
)
IN_CAUSE_RE = re.compile(
    r"costs?[^.;]{0,25}\b(?:in|follow) the cause|d[ée]pens[^.;]{0,25}suivront", re.I
)

ELEVATED_RE = re.compile(
    r"solicitor[- ](?:and[- ])?client|substantial indemnity|full indemnity|"
    r"enhanced costs|increased costs|avocat[- ]client|indemnisation substantielle",
    re.I,
)
LUMP_RE = re.compile(
    r"lump[- ]sum|fixed costs|costs?[^.;$]{0,40}\b(?:fixed|set) (?:at|in the amount)|"
    r"somme (?:globale|forfaitaire)|montant forfaitaire",
    re.I,
)
# An amount counts only when the wording ties it to costs. A judgment clause also carries tax
# figures ("allowed, with costs, and referred back on the basis that the loss of $304,374 ...").
_AMT = r"(?:C?\$\s?(\d[\d,]*(?:\.\d{2})?)|(\d[\d ]*\d(?:,\d{2})?)\s?\$)"
_TAXWORD = r"(?!basis|referred|penalt|income|credit|loss|assess|deduct|expens|renvoy)"
COST_AMOUNT_RE = re.compile(
    rf"(?:costs?|lump sum|indemnity|d[ée]pens)\b(?:{_TAXWORD}[^.;$]){{0,60}}?"
    r"\b(?:of|at|in the (?:\w+[- ])?(?:amount|sum) of|equal to|totalling|de)\s+"
    + _AMT
    + "|"
    + _AMT
    + r"\s+(?:plus [^.;$]{0,30})?(?:in|for|as|of)\s+(?:total |legal |fixed |lump[- ]sum |"
    r"party and party |substantial indemnity )?(?:costs|substantial indemnity|lump sum)",
    re.I,
)
TARIFF_RE = re.compile(r"tariff?\b|tarif\b", re.I)


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_FOLD)).strip()


def _amounts(s: str) -> list[float]:
    """Dollar figures tied to costs wording, in order of appearance."""
    out = []
    for m in COST_AMOUNT_RE.finditer(s):
        en = m.group(1) or m.group(3)
        fr = m.group(2) or m.group(4)
        raw = en.replace(",", "") if en else re.sub(r"\s", "", fr).replace(",", ".")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def read_outcome(s: str) -> tuple[str, str] | None:
    """(subject, result) of the first disposition in the sentence: subject is appeal,
    application or motion; result is lost, won or part."""
    m = OUTCOME_RE.search(s)
    if not m:
        return None
    subj = m.group(1).lower()
    subject = (
        "motion"
        if subj.startswith(("motion", "requ"))
        else "application"
        if subj.startswith(("applic", "demande"))
        else "appeal"
    )
    verb = m.group(2).lower()
    result = "part" if _PARTIAL.search(verb) else "lost" if _LOST.search(verb) else "won"
    return subject, result


def classify_clause(sentence: str) -> dict | None:
    """Costs disposition of one operative sentence, or None when it does not mention costs."""
    s = _fold(sentence)
    if not COSTS_WORD_RE.search(s) or NOT_AWARD_RE.search(s):
        return None
    outcome = read_outcome(s)
    to_a, to_r = bool(TO_APPELLANT_RE.search(s)), bool(TO_RESPONDENT_RE.search(s))
    deferred = bool(DEFER_RE.search(s))
    inferred = False
    if to_a and to_r:
        direction = "mixed"
    elif to_a:
        direction = "appellant"
    elif to_r:
        direction = "respondent"
    elif NONE_RE.search(s):
        direction = "none"
    elif IN_CAUSE_RE.search(s):
        direction = "in_cause"
    elif WITH_COSTS_RE.search(s) and not deferred:
        mover = MOVER_RE.search(s) if outcome and outcome[0] == "motion" else None
        if outcome and outcome[0] != "motion":
            direction = "respondent" if outcome[1] == "lost" else "appellant"
            inferred = True
        elif mover:
            # the side that moved gets the costs when its motion succeeds, pays when it fails
            by_a = bool(re.fullmatch(_A, mover.group(1) or mover.group(2), re.I))
            direction = "appellant" if by_a == (outcome[1] != "lost") else "respondent"
            inferred = True
        else:
            direction = "awarded_unassigned"
    elif deferred:
        direction = "deferred"
    else:
        direction = "unread"
    award = direction in AWARDS or direction == "mixed"
    basis = None
    if award:
        basis = (
            "elevated"
            if ELEVATED_RE.search(s)
            else "lump_sum"
            if _amounts(s) or LUMP_RE.search(s)
            else "tariff"
            if TARIFF_RE.search(s)
            else "unspecified"
        )
    amounts = _amounts(s) if award else []
    return {
        "direction": direction,
        "inferred": inferred,
        "basis": basis,
        "quantum_deferred": award and deferred,
        "amount": amounts[0] if amounts else None,
        "any_event": bool(re.search(r"in any event of the cause|quelle que soit l'issue", s)),
    }


# -- from text to clauses ----------------------------------------------------------------------


def split_blocks(text: str) -> dict:
    """Judgment block (title to signature) and the closing of the reasons."""
    out = {"title": None, "head": None, "tail": None, "opening": None, "marker": False}
    m = REASONS_RE.search(text)
    out["marker"] = bool(m)
    head_end = m.start() if m else min(len(text), 8000)
    head = text[:head_end]
    t = TITLE_RE.search(head)
    if t:
        out["title"] = re.sub(r"\s+", " ", t.group(1)).strip().upper()
        head = head[t.end() :]
    if not m:
        s = SIGNED_RE.search(head)
        head = head[: s.start()] if s else head
    out["head"] = head if (t or m) else None
    if m:
        body = text[m.end() :]
        out["opening"] = body[:700]
        pages = [c.start() for c in CITATION_PAGE_RE.finditer(body)]
        if pages:
            body = body[: pages[-1]]
        signed = [s.start() for s in SIGNED_RE.finditer(body)]
        end = signed[-1] if signed else len(body)
        # the last paragraph or two only: further up, "costs" is often the subject of the case
        out["tail"] = body[max(0, end - 700) : end]
    return out


_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Mme|No|Nos|s|ss|para|paras|St|Inc|Ltd|Corp)\.")


def _sentences(block: str) -> list[str]:
    flat = re.sub(r"\s+", " ", block)
    flat = _ABBREV_RE.sub(lambda m: m.group(0)[:-1] + "\x00", flat)
    parts = re.split(r"(?<=[.;:])\s+", flat)
    return [p.replace("\x00", ".").strip() for p in parts if p.strip()]


_LIST_INTRO_RE = re.compile(
    r"(?:seeking|for|following|orders?|relief|that|requesting|to|pour|suivantes?)\s*:$", re.I
)


def operative_sentences(head: str, recitals: list[str] | None = None) -> list[str]:
    """Sentences of the judgment block with recitals removed. A recital starts at "UPON",
    "WHEREAS" and the like and runs until an operative cue ("IT IS ORDERED", "in accordance
    with") or a sentence that itself disposes of an appeal, application or motion. The
    sentences left out are appended to `recitals` when a list is passed."""
    out, in_recital, lead = [], False, ""
    dropped = recitals if recitals is not None else []
    for s in _sentences(head):
        bare = re.sub(r"^[\s(\[]*(?:\d+|[a-z]|[ivx]+)[.)\]]\s*", "", s, flags=re.I)
        if RECITAL_RE.match(bare):
            cue = OPERATIVE_CUE_RE.search(bare)
            ordered = cue and not re.match(r"in accordance|conform", cue.group(0), re.I)
            # a recital goes on over ";" and over a colon that opens the list of relief sought
            # ("UPON motion ... for:"); a full stop or any other colon ends it
            in_recital = not (
                ordered
                or bare.endswith(".")
                or (bare.endswith(":") and not _LIST_INTRO_RE.search(bare))
            )
            lead = ""
            dropped.append(bare[: cue.start()] if ordered else bare)
            if ordered and not bare.endswith(":"):
                out.append(bare[cue.start() :])  # "UPON hearing ..., IT IS ORDERED that ..."
            continue
        if in_recital:
            if OPERATIVE_CUE_RE.search(bare) or (
                read_outcome(_fold(bare)) and re.match(r"(?:the|this|l'|la|le|les)\b", bare, re.I)
            ):
                in_recital = False
            else:
                in_recital = not bare.endswith(".")
                dropped.append(bare)
                continue
        if s.endswith(":"):  # "The Appellant is awarded:" belongs with the item that follows
            lead = f"{lead} {s}".strip()
            continue
        out.append(f"{lead} {s}".strip())
        lead = ""
    if lead:
        out.append(lead)
    return out


CONCLUSION_CUE_RE = re.compile(
    r"dismiss|allow|grant|quash|den(?:y|ied)|award|order|rejet|accueill|admis|adjug|reserv|"
    r"sought|representations|"
    r"submissions|agree|bear",
    re.I,
)


def tail_sentences(tail: str) -> list[str]:
    """Closing sentences of the reasons that both mention costs and dispose of something."""
    return [s for s in _sentences(tail) if COSTS_WORD_RE.search(s) and CONCLUSION_CUE_RE.search(s)]


def roll_up(clauses: list[dict]) -> dict:
    """Decision-level label from clause labels."""
    res = {
        "direction": "silent",
        "direction_inferred": False,
        "basis": None,
        "quantum_deferred": False,
        "amount": None,
        "n_clauses": len(clauses),
    }
    if not clauses:
        return res
    dirs = {c["direction"] for c in clauses}
    definite = dirs - {"unread", "deferred"}
    if not definite:
        res["direction"] = "deferred" if "deferred" in dirs else "unread"
        return res
    res["direction"] = next(iter(definite)) if len(definite) == 1 else "mixed"
    award = [c for c in clauses if c["direction"] in AWARDS or c["direction"] == "mixed"]
    if award:
        res["direction_inferred"] = all(c["inferred"] for c in award)
        res["quantum_deferred"] = "deferred" in dirs or any(c["quantum_deferred"] for c in award)
        order = ["elevated", "lump_sum", "tariff", "unspecified"]
        res["basis"] = min((c["basis"] for c in award), key=order.index)
        amounts = [c["amount"] for c in award if c["amount"] is not None]
        res["amount"] = max(amounts) if amounts else None
    return res


COSTS_TITLE_RE = re.compile(r"COSTS|D[ÉE]PENS")
COSTS_OPENING_RE = re.compile(
    r"(?:motion|submissions?|application|request|order|decision|reasons|ruling)[^.]{0,40}"
    r"\b(?:for|on|as to|regarding|respecting|with respect to|concerning)\s+costs|"
    r"issue (?:of|is|before me is) costs|award of costs|costs award|entitle[^.]{0,30}costs|"
    r"question des d[ée]pens|sur les d[ée]pens",
    re.I,
)


# the recital of a costs ruling: "UPON motion of the Appellant for an Order for costs"
COSTS_RECITAL_RE = re.compile(
    r"(?:motion|application|submissions|request|requ[êe]te|observations)"
    r"(?:[^.;:]|\.(?=\S)){0,160}?"
    r"\b(?:(?<!security )for|on|as to|regarding|respecting|concerning|sur|pour)\s+"
    r"(?:an order (?:for|requiring[^.;:]{0,40}pay)\s+)?(?:the subject of |its |their |les |des )?"
    r"(?:costs|d[ée]pens)(?! thrown)|"
    r"(?:motion|requ[êe]te)[^.;:]{0,60}(?:section|rule|article) 147\b",
    re.I,
)


def read_decision(text: str | None) -> dict:
    """All fields for one decision text. Names never leave this function."""
    row = {
        "block": "none",
        "title": None,
        "kind": "unknown",
        "outcome_subject": None,
        "outcome": None,
        "source": "none",
        "tail_direction": None,
        **roll_up([]),
    }
    if not text:
        row["direction"] = None
        return row
    b = split_blocks(text)
    row["title"] = b["title"]
    head_clauses: list[dict] = []
    recitals: list[str] = []
    outcomes: list[tuple[str, str]] = []
    if b["head"] is not None:
        row["block"] = "head" if b["marker"] else "head_no_reasons_marker"
        seen = set()
        for s in operative_sentences(b["head"], recitals):
            key = re.sub(r"\d+", "#", _fold(s).lower())
            if key in seen:
                continue
            seen.add(key)
            o = read_outcome(_fold(s))
            if o:
                outcomes.append(o)
            c = classify_clause(s)
            if c:
                head_clauses.append(c)
    tail_clauses = [c for c in (classify_clause(s) for s in tail_sentences(b["tail"] or "")) if c]
    tail = roll_up([c for c in tail_clauses if c["direction"] != "unread"])
    row["tail_direction"] = tail["direction"]
    head = roll_up(head_clauses)
    if head["direction"] != "silent":
        row.update(head)
        row["source"] = "head"
    elif tail["direction"] != "silent":
        row.update(tail)
        row["source"] = "tail"
    elif b["head"] is None:
        row["direction"] = None  # no judgment block and nothing in the closing: a parse miss
    main = next((o for o in outcomes if o[0] != "motion"), outcomes[0] if outcomes else None)
    if main:
        row["outcome_subject"], row["outcome"] = main
        # several appeals decided differently in one judgment ("2012-1 is allowed ... 2012-2
        # to 2012-6 are dismissed"): neither side simply won
        results = {o[1] for o in outcomes if o[0] != "motion"}
        if "lost" in results and results & {"won", "part"}:
            row["outcome"] = "split"
    title = b["title"] or ""
    costs_only = bool(COSTS_TITLE_RE.search(title)) or (
        bool(
            COSTS_OPENING_RE.search(b["opening"] or "")
            or any(COSTS_RECITAL_RE.search(s) for s in recitals)
        )
        and not any(o[0] != "motion" for o in outcomes)
        and row["direction"] not in (None, "silent")
    )
    row["kind"] = (
        "costs_ruling"
        if costs_only
        else "judgment"
        if re.search(r"JUDGMENT|JUGEMENT", title)
        else "order"
        if re.search(r"ORDER|ORDONNANCE", title)
        else "unknown"
    )
    return row


# -- loading -----------------------------------------------------------------------------------

_SUFFIX_RE = re.compile(r"\(([A-Za-z0-9 ]+)\)\s*([A-Za-z]*)\s*$")


def procedure_of(file_numbers: str | None) -> str:
    """Procedure group from the docket-number suffix: 2019-1234(IT)G is General, (IT)I
    Informal, (EI)/(CPP)/(OAS) have their own rules, APP is an application (mostly for more
    time). 'mixed' when one decision covers files of different groups."""
    groups = set()
    for f in re.split(r"[,;]", file_numbers or ""):
        m = _SUFFIX_RE.search(f.strip())
        if not m:
            continue
        act, proc = m.group(1).upper().strip(), m.group(2).upper()
        groups.add(
            "application"
            if proc == "APP"
            else "general"
            if proc == "G"
            else "informal"
            if proc == "I"
            else "ei_cpp_oas"
            if act in ("EI", "CPP", "OAS", "UI")
            else "other"
        )
    if not groups:
        return "unknown"
    return next(iter(groups)) if len(groups) == 1 else "mixed"


def _texts(since: int = SINCE) -> pl.DataFrame:
    """citation, year, lang, text (English, else French), file_numbers. Text stays in memory."""
    from courtdelay.sources.s3_a2aj_decisions import _parquet_for

    path, _ = _parquet_for("TCC")
    if path is None:
        raise FileNotFoundError("no cached A2AJ file for TCC; run `courtdelay fetch s3`")
    df = (
        pl.scan_parquet(path)
        .select(
            pl.coalesce("citation_en", "citation_fr").alias("citation"),
            pl.col("citation_en"),
            pl.col("citation_fr"),
            pl.coalesce("document_date_en", "document_date_fr").alias("decision_date"),
            pl.coalesce("unofficial_text_en", "unofficial_text_fr").alias("text"),
            pl.when(pl.col("unofficial_text_en").is_not_null())
            .then(pl.lit("en"))
            .when(pl.col("unofficial_text_fr").is_not_null())
            .then(pl.lit("fr"))
            .otherwise(pl.lit("none"))
            .alias("lang"),
        )
        .with_columns(
            pl.col("decision_date").cast(pl.Date),
            pl.col("decision_date").dt.year().cast(pl.Int32).alias("year"),
        )
        .filter(pl.col("year") >= since)
        .collect()
    )
    meta_path = paths.processed_dir() / "s3" / "decisions_meta.parquet"
    if meta_path.exists():
        meta = pl.read_parquet(meta_path).filter(pl.col("court") == "TCC")
        files = meta.select(
            pl.coalesce("citation_en", "citation_fr").alias("citation"), "file_numbers"
        ).unique("citation")
        df = df.join(files, on="citation", how="left")
    else:
        df = df.with_columns(pl.lit(None, dtype=pl.Utf8).alias("file_numbers"))
    return df.with_columns(
        pl.col("file_numbers")
        .map_elements(procedure_of, return_dtype=pl.Utf8, skip_nulls=False)
        .alias("procedure")
    )


FIELDS = {
    "block": pl.Utf8,
    "title": pl.Utf8,
    "kind": pl.Utf8,
    "outcome_subject": pl.Utf8,
    "outcome": pl.Utf8,
    "source": pl.Utf8,
    "tail_direction": pl.Utf8,
    "direction": pl.Utf8,
    "direction_inferred": pl.Boolean,
    "basis": pl.Utf8,
    "quantum_deferred": pl.Boolean,
    "amount": pl.Float64,
    "n_clauses": pl.Int32,
}


def read_all(since: int = SINCE) -> pl.DataFrame:
    """One row per decision, no text."""
    df = _texts(since)
    rows = [read_decision(t) for t in df["text"]]
    parsed = pl.DataFrame(rows, schema=FIELDS)
    return pl.concat([df.drop("text", "citation_en", "citation_fr"), parsed], how="horizontal")


# -- docket cross-check (S12) ------------------------------------------------------------------

COST_ENTRY_KINDS = [
    ("certificate", re.compile(r"certificate of costs?", re.I)),
    ("appointment", re.compile(r"appointment of costs", re.I)),
    ("withdrawal", re.compile(r"withdrawal", re.I)),
    ("bill_of_costs", re.compile(r"bill of costs|m[ée]moire de (?:frais|d[ée]pens)", re.I)),
    ("letter", re.compile(r"^costs?: letter", re.I)),
    ("decision", re.compile(r"decisions? on costs?", re.I)),
    ("motion", re.compile(r"motion for costs", re.I)),
]


def cost_entries_path() -> Path:
    return paths.processed_dir() / "s12" / "cost_entries.parquet"


def scan_cost_entries() -> pl.DataFrame:
    """Docket entries about costs, from the cached Tax Court responses (no requests): docket,
    date and kind only. Confidential files are skipped as in the S12 parser. Takes a few
    minutes, so the result is saved and reused."""
    from courtdelay.sources import s12_tcc_dockets as s12

    rows = []
    for _meta, j in s12._cached_json("/appealnumberRE"):
        entries = (
            j if isinstance(j, list) else next((v for v in j.values() if isinstance(v, list)), [])
        )
        entries = [e for e in entries if isinstance(e, dict)]
        if any(str(e.get("CONFIDENTIAL_IND") or "N").upper() == "Y" for e in entries):
            continue
        for e in entries:
            info = (e.get("INFO") or "").strip()
            if not re.search(r"\bcosts?\b|d[ée]pens", info, re.I):
                continue
            kind = next((k for k, rx in COST_ENTRY_KINDS if rx.search(info)), "other")
            rows.append((e.get("APPEAL_NBR"), s12._d(e.get("CREATED_DATE")), kind))
    df = pl.DataFrame(
        rows, schema={"docket": pl.Utf8, "entry_date": pl.Date, "kind": pl.Utf8}, orient="row"
    ).unique()
    dest = cost_entries_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(dest)
    return df


def check_against_dockets(decisions: pl.DataFrame) -> dict | None:
    """Do linked docket files show a costs step after the decision? Expected often where costs
    were awarded or left to submissions (General Procedure), rarely where there were none."""
    from courtdelay.estimate.linkage import normalise_tcc_key

    links_path = paths.processed_dir() / "links" / "tcc_decision_docket.parquet"
    if not (links_path.exists() and cost_entries_path().exists()):
        return None
    ce = pl.read_parquet(cost_entries_path()).with_columns(
        pl.col("docket").map_elements(normalise_tcc_key, return_dtype=pl.Utf8).alias("key")
    )
    links = (
        pl.read_parquet(links_path)
        .filter(pl.col("entry_match").is_not_null() & pl.col("date_filed").is_not_null())
        .select(pl.col("decision_id").alias("citation"), "key", "decision_date")
        .unique()
    )
    pairs = links.join(ce.select("key", "entry_date"), on="key", how="left").with_columns(
        (pl.col("entry_date") >= pl.col("decision_date")).fill_null(False).alias("later")
    )
    per = pairs.group_by("citation").agg(pl.col("later").any().alias("costs_step_after"))
    d = decisions.join(per, on="citation", how="inner").with_columns(
        pl.when(pl.col("direction").is_in(list(AWARDS) + ["mixed"]))
        .then(
            pl.when(pl.col("quantum_deferred"))
            .then(pl.lit("awarded, amount left open"))
            .when(pl.col("amount").is_not_null())
            .then(pl.lit("awarded, amount fixed"))
            .otherwise(pl.lit("awarded, no amount"))
        )
        .otherwise(pl.col("direction"))
        .alias("group")
    )
    out = (
        d.group_by("procedure", "group")
        .agg(pl.len().alias("n"), pl.col("costs_step_after").sum().alias("with_costs_step"))
        .sort("procedure", "group")
    )
    return {
        "n_decisions_linked": d.height,
        "n_docket_files_with_cost_entries": ce["key"].n_unique(),
        "rows": out.to_dicts(),
    }


# -- samples and scoring -----------------------------------------------------------------------


def review_dir() -> Path:
    p = paths.data_dir() / "review"
    p.mkdir(parents=True, exist_ok=True)
    return p


def gold_path(name: str) -> Path:
    return review_dir() / f"costs_gold_{name}.csv"


def draw_sample(name: str, per_stratum: dict[str, int], seed: int, exclude: set[str]) -> Path:
    """Write a reading sheet (judgment block and closing paragraphs, with names: stays in the
    gitignored data/review folder) for a random sample stratified by procedure group."""
    df = _texts().filter(pl.col("text").is_not_null() & ~pl.col("citation").is_in(list(exclude)))
    df = df.with_columns(
        pl.when(pl.col("procedure").is_in(["general", "informal"]))
        .then(pl.col("procedure"))
        .otherwise(pl.lit("other"))
        .alias("stratum")
    )
    rng = random.Random(seed)
    lines, picked = [], []
    for stratum, n in per_stratum.items():
        pool = df.filter(pl.col("stratum") == stratum).sort("citation")
        idx = sorted(rng.sample(range(pool.height), min(n, pool.height)))
        for cit, text in pool[idx].select("citation", "text").iter_rows():
            b = split_blocks(text)
            head = re.sub(r"[ \t]+", " ", b["head"] or "[no judgment block found]").strip()
            tail = re.sub(r"\s+", " ", (b["tail"] or "")[-700:])
            opening = re.sub(r"\s+", " ", (b["opening"] or "")[:300])
            picked.append((cit, stratum))
            lines.append(
                f"=== {cit} | {stratum} | title: {b['title']}\n{head[:2600]}\n"
                f"--- opening: {opening}\n--- closing: {tail}\n"
            )
    (review_dir() / f"costs_sample_{name}.txt").write_text("\n".join(lines), encoding="utf-8")
    pl.DataFrame(picked, schema=["citation", "stratum"], orient="row").write_csv(
        review_dir() / f"costs_sample_{name}.csv"
    )
    return review_dir() / f"costs_sample_{name}.txt"


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = p + z * z / (2 * n)
    spread = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    d = 1 + z * z / n
    return ((centre - spread) / d, (centre + spread) / d)


def score(found: pl.DataFrame, name: str) -> dict | None:
    """Agreement with a hand-read sample: direction, decision kind and amount. Overall accuracy
    weights each stratum by its share of all decisions; the interval is a Wilson interval on
    the unweighted count (a rough guide: strata are small)."""
    if not gold_path(name).exists():
        return None
    gold = pl.read_csv(gold_path(name), schema_overrides={"amount": pl.Float64})
    j = gold.join(found, on="citation", how="inner", suffix="_found").with_columns(
        pl.when(pl.col("procedure").is_in(["general", "informal"]))
        .then(pl.col("procedure"))
        .otherwise(pl.lit("other"))
        .alias("stratum")
    )
    sizes = dict(
        found.with_columns(
            pl.when(pl.col("procedure").is_in(["general", "informal"]))
            .then(pl.col("procedure"))
            .otherwise(pl.lit("other"))
            .alias("stratum")
        )
        .group_by("stratum")
        .len()
        .iter_rows()
    )
    total = sum(sizes.values())
    out: dict = {"n": j.height, "by_field": {}}
    for field in ("direction", "kind"):
        ok = j.with_columns((pl.col(field) == pl.col(f"{field}_found")).alias("ok"))
        k = int(ok["ok"].sum())
        lo, hi = _wilson(k, ok.height)
        strata = {
            s: {"n": n, "correct": c}
            for s, n, c in ok.group_by("stratum")
            .agg(pl.len(), pl.col("ok").sum())
            .sort("stratum")
            .iter_rows()
        }
        weighted = sum(
            sizes.get(s, 0) / total * v["correct"] / v["n"] for s, v in strata.items() if v["n"]
        )
        out["by_field"][field] = {
            "correct": k,
            "accuracy": k / ok.height if ok.height else None,
            "accuracy_weighted": weighted,
            "wilson_95": [lo, hi],
            "strata": strata,
            "confusions": [
                {"gold": g, "found": f, "n": n}
                for g, f, n in ok.filter(~pl.col("ok"))
                .group_by(field, f"{field}_found")
                .len()
                .sort("len", descending=True)
                .iter_rows()
            ],
        }
    amt = j.filter(pl.col("amount").is_not_null() | pl.col("amount_found").is_not_null())
    out["amount"] = {
        "n_with_amount_in_gold_or_found": amt.height,
        "exact": int((amt["amount"] == amt["amount_found"]).fill_null(False).sum()),
    }
    return out


# -- report ------------------------------------------------------------------------------------


def parse_rates(d: pl.DataFrame) -> list[dict]:
    """Per year and language: texts present, judgment block found, label read."""
    return (
        d.group_by("year", "lang")
        .agg(
            pl.len().alias("n"),
            (pl.col("lang") != "none").mean().alias("text_share"),
            pl.col("block").str.starts_with("head").mean().alias("block_found_share"),
            pl.col("direction").is_not_null().mean().alias("read_share"),
            (pl.col("direction") == "unread").mean().alias("unread_share"),
            (pl.col("source") == "tail").mean().alias("from_closing_share"),
        )
        .sort("year", "lang")
        .to_dicts()
    )


def _table(d: pl.DataFrame, by: list[str], col: str) -> list[dict]:
    return d.group_by(*by, col).len().sort(*by, col).rename({"len": "n"}).to_dicts()


def pilot() -> dict:
    """Read every Tax Court decision since 2016, write the labels (no text) and a metrics file.
    Held back: nothing is written under site/."""
    d = read_all()
    dest = paths.processed_dir() / "s3"
    dest.mkdir(parents=True, exist_ok=True)
    d.write_parquet(dest / "costs_pilot.parquet")
    read = d.filter(pl.col("direction").is_not_null())
    both = read.filter(
        (pl.col("source") == "head")
        & pl.col("tail_direction").is_not_null()
        & (pl.col("tail_direction") != "silent")
        & ~pl.col("direction").is_in(["unread", "mixed"])
    )
    award = read.filter(pl.col("direction").is_in(list(AWARDS) + ["mixed"]))
    report = {
        "since": SINCE,
        "n_decisions": d.height,
        "n_with_text": int((d["lang"] != "none").sum()),
        "n_read": read.height,
        "parse_rates": parse_rates(d),
        "direction_by_procedure": _table(read, ["procedure"], "direction"),
        "direction_by_procedure_outcome": _table(
            read.filter(pl.col("kind") == "judgment"), ["procedure", "outcome"], "direction"
        ),
        "kind_by_procedure": _table(read, ["procedure"], "kind"),
        "basis_by_procedure": _table(award, ["procedure"], "basis"),
        "award_details": {
            "n_awards": award.height,
            "direction_inferred": int(award["direction_inferred"].sum()),
            "quantum_deferred": int(award["quantum_deferred"].sum()),
            "with_amount": int(award["amount"].is_not_null().sum()),
            "amount_quantiles": {
                q: award["amount"].quantile(p, "nearest")
                for q, p in (("p25", 0.25), ("median", 0.5), ("p75", 0.75), ("p90", 0.9))
            },
            "amount_by_kind": award.filter(pl.col("amount").is_not_null())
            .group_by("kind")
            .agg(pl.len().alias("n"), pl.col("amount").median().alias("median"))
            .sort("kind")
            .to_dicts(),
        },
        "judgment_block_vs_closing": {
            "n_both_speak": both.height,
            "agree": int((both["direction"] == both["tail_direction"]).sum()),
            "disagreements": _table(
                both.filter(pl.col("direction") != pl.col("tail_direction")),
                ["direction"],
                "tail_direction",
            ),
        },
        "docket_check": check_against_dockets(d),
        "gold_tune": score(d, "tune"),
        "gold_test": score(d, "test"),
    }
    (dest / "costs_pilot_metrics.json").write_text(json.dumps(report, indent=2, default=str))
    return report


# -- table for the results-under-review page -----------------------------------------------------

PROCEDURE_LABELS = {
    "general": "General",
    "informal": "Informal",
    "ei_cpp_oas": "EI, CPP and OAS",
    "application": "Application",
}
DIRECTION_LABELS = {
    "respondent": "Costs to the Crown",
    "appellant": "Costs to the taxpayer",
    "none": "No costs ordered",
    "silent": "Judgment silent on costs",
    "deferred": "Left to later submissions",
}
OTHER_LABEL = "Mixed, in the cause or not read"
RESULT_LABELS = {
    "lost": "Appeal dismissed",
    "won": "Appeal allowed, wholly or in part",
    "part": "Appeal allowed, wholly or in part",
    "split": "Several appeals, decided differently",
}
BIAS = (
    "Published Tax Court decisions with reasons, 2016 on (A2AJ texts): files that end by consent "
    "or withdrawal are absent, and so are their costs terms. Costs as ordered in the formal "
    "judgment, read by fixed rules; not costs as finally agreed, taxed or paid. Shares are by "
    "procedure because the costs rules differ. Pilot: direction checked on 60 held-out decisions "
    "read by the AI assistant, not yet by a person; amounts are only those the Court fixed."
)
SUMMARY_SCHEMA = {
    "table": pl.Utf8,
    "procedure": pl.Utf8,
    "group": pl.Utf8,
    "year": pl.Int32,
    "category": pl.Utf8,
    "n": pl.Int64,
    "n_total": pl.Int64,
    "share": pl.Float64,
    "share_lo": pl.Float64,
    "share_hi": pl.Float64,
    "p25": pl.Float64,
    "median": pl.Float64,
    "p75": pl.Float64,
}


def _shares(df: pl.DataFrame, table: str, by: dict, cats: list[str]) -> list[dict]:
    total = df.height
    counts = dict(df.group_by("category").len().iter_rows())
    rows = []
    for cat in cats:
        k = counts.get(cat, 0)
        lo, hi = _wilson(k, total)
        rows.append(
            {
                "table": table,
                **by,
                "category": cat,
                "n": k,
                "n_total": total,
                "share": k / total if total else None,
                "share_lo": lo,
                "share_hi": hi,
            }
        )
    return rows


def summary_tables(d: pl.DataFrame, metrics: dict | None = None) -> pl.DataFrame:
    """Aggregates for the held-back review page, one long table: `direction` (by procedure),
    `none_silent_by_year`, `result` (General Procedure judgments by result of the appeal),
    `amount` (two populations, quartiles only) and `check` (accuracy and internal agreement).
    Intervals are Wilson 95% intervals on the share. No citation, name or per-decision row."""
    d = d.filter(pl.col("direction").is_not_null()).with_columns(
        pl.col("direction").replace_strict(DIRECTION_LABELS, default=OTHER_LABEL).alias("category")
    )
    cats = [*DIRECTION_LABELS.values(), OTHER_LABEL]
    rows: list[dict] = []
    for proc, label in PROCEDURE_LABELS.items():
        x = d.filter(pl.col("procedure") == proc)
        rows += _shares(x, "direction", {"procedure": label}, cats)
        if proc in ("general", "informal"):
            for (year,), g in sorted(x.group_by("year"), key=lambda kv: kv[0]):
                rows += _shares(
                    g,
                    "none_silent_by_year",
                    {"procedure": label, "year": year},
                    ["No costs ordered", "Judgment silent on costs"],
                )
    j = d.filter(
        (pl.col("procedure") == "general")
        & (pl.col("kind") == "judgment")
        & (pl.col("outcome_subject") != "motion")
        & pl.col("outcome").is_in(list(RESULT_LABELS))
    ).with_columns(pl.col("outcome").replace_strict(RESULT_LABELS).alias("result"))
    for result in dict.fromkeys(RESULT_LABELS.values()):
        rows += _shares(
            j.filter(pl.col("result") == result),
            "result",
            {"procedure": "General", "group": result},
            cats,
        )
    a = d.filter(pl.col("amount").is_not_null()).with_columns(
        pl.when(pl.col("kind") == "costs_ruling")
        .then(pl.lit("Fixed in a separate costs ruling"))
        .otherwise(pl.lit("Fixed in the judgment or order itself"))
        .alias("group")
    )
    n_awards = d.filter(pl.col("direction").is_in([*AWARDS, "mixed"])).height
    for (group,), g in sorted(a.group_by("group"), key=lambda kv: kv[0], reverse=True):
        rows.append(
            {
                "table": "amount",
                "group": group,
                "n": g.height,
                "n_total": n_awards,
                "share": g.height / n_awards if n_awards else None,
                "p25": g["amount"].quantile(0.25, "nearest"),
                "median": g["amount"].median(),
                "p75": g["amount"].quantile(0.75, "nearest"),
            }
        )
    if metrics:
        g = (metrics.get("gold_test") or {}).get("by_field", {}).get("direction")
        if g:
            rows.append(
                {
                    "table": "check",
                    "category": "Direction right, held-out sample (share weighted by procedure)",
                    "n": g["correct"],
                    "n_total": metrics["gold_test"]["n"],
                    "share": g["accuracy_weighted"],
                    "share_lo": g["wilson_95"][0],
                    "share_hi": g["wilson_95"][1],
                }
            )
        b = metrics.get("judgment_block_vs_closing")
        if b and b["n_both_speak"]:
            lo, hi = _wilson(b["agree"], b["n_both_speak"])
            rows.append(
                {
                    "table": "check",
                    "category": "Formal judgment and closing paragraph agree",
                    "n": b["agree"],
                    "n_total": b["n_both_speak"],
                    "share": b["agree"] / b["n_both_speak"],
                    "share_lo": lo,
                    "share_hi": hi,
                }
            )
    out = pl.DataFrame(rows, schema=SUMMARY_SCHEMA)
    return out.with_columns(pl.lit(BIAS).alias("bias_statement"))


# -- blank reading sheet for a person --------------------------------------------------------------

SHEET_COLUMNS = {
    "direction": [
        "taxpayer",
        "Crown",
        "none (says no costs)",
        "silent",
        "left to later",
        "mixed",
        "in the cause",
        "other",
    ],
    "basis": ["tariff", "lump sum", "elevated", "not stated", "n/a"],
    "kind": ["judgment", "order", "costs ruling"],
}
SHEET_KEY = [
    ("What to read", "The formal judgment or order at the top of the decision, then the reasons."),
    ("direction", "Who is to receive costs under this decision as a whole."),
    ("  taxpayer / Crown", "Costs awarded to the appellant (or applicant) / to the respondent."),
    ("  none", "The decision says in words that there are no costs, or each side bears its own."),
    ("  silent", "Costs are not mentioned at all."),
    ("  left to later", "The parties are to agree or make submissions; no award yet."),
    ("  mixed", "Costs go to different sides on different parts (appeal and motion, say)."),
    ("  in the cause", "Costs to follow the result of the appeal."),
    ("basis", "Tariff; a lump sum or fixed amount; elevated (solicitor-client, substantial "),
    ("", "indemnity, above tariff); not stated; n/a where there is no award."),
    ("kind", "Judgment on the appeal or application; order on a motion; ruling on costs alone."),
    ("amount", "The dollar figure for costs if the Court fixed one, otherwise blank."),
    ("amount left open", "Yes where costs are awarded but the figure is left to be agreed/taxed."),
    ("", ""),
    ("Two conventions we used", "Please say in the notes column where you would read otherwise."),
    (
        "1",
        "Where the formal judgment and the reasons differ on costs, the formal judgment governs.",
    ),
    ("2", "'The Court cannot order costs' (as in some EI/CPP decisions) is recorded as none."),
    ("", ""),
    ("Please", "Fill the sheet from the decision alone. Your reading is compared with the "),
    ("", "computer's afterwards; neither it nor any earlier reading is shown here."),
]


def reading_sheet(name: str = "test") -> Path:
    """A blank sheet for a person to read the sample `name`: citation, the link the source gives
    for the decision, procedure and empty columns with fixed choices. Carries no label from the
    rules or from the earlier AI reading. Written to the gitignored review folder: it lists
    individual decisions, so it stays out of the repository and the site."""
    from courtdelay.sources.s3_a2aj_decisions import _parquet_for

    path, _ = _parquet_for("TCC")
    links = pl.read_parquet(
        path, columns=["citation_en", "citation_fr", "url_en", "url_fr"]
    ).select(
        pl.coalesce("citation_en", "citation_fr").alias("citation"),
        pl.coalesce("url_en", "url_fr").alias("link"),
    )
    s = pl.read_csv(review_dir() / f"costs_sample_{name}.csv").join(
        links, on="citation", how="left"
    )
    s = s.sort("citation")
    head = ["no", "citation", "link", "procedure", *SHEET_COLUMNS, "amount", "amount left open"]
    head.append("notes")
    rows = [
        [i, r["citation"], r["link"], PROCEDURE_LABELS.get(r["stratum"], "Other")]
        for i, r in enumerate(s.iter_rows(named=True), 1)
    ]
    out = review_dir() / f"costs_reading_sheet_{name}.xlsx"
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError:
        out = out.with_suffix(".csv")
        blank = [""] * (len(head) - 4)
        pl.DataFrame([r + blank for r in rows], schema=head, orient="row").write_csv(out)
        return out
    wb = Workbook()
    ws = wb.active
    ws.title = "Decisions"
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
        if r[2]:
            ws.cell(row=ws.max_row, column=3).hyperlink = r[2]
    last = len(rows) + 1
    for col, choices in SHEET_COLUMNS.items():
        letter = ws.cell(row=1, column=head.index(col) + 1).column_letter
        dv = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{letter}2:{letter}{last}")
    letter = ws.cell(row=1, column=head.index("amount left open") + 1).column_letter
    dv = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{letter}2:{letter}{last}")
    for letter, width in zip("ABCDEFGHIJ", (5, 16, 48, 16, 22, 14, 14, 12, 16, 50), strict=True):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = "C2"
    key = wb.create_sheet("Key")
    for a, b in SHEET_KEY:
        key.append([a, b])
    key.column_dimensions["A"].width = 26
    key.column_dimensions["B"].width = 100
    wb.save(out)
    return out
