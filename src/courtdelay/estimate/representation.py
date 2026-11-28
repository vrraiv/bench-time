"""Who represented each side: a pilot classifier on the "Solicitors of record" block (S3).

Federal Court, FCA and Tax Court decisions end with a page that lists, for each side, the firm
or office on the record ("Refugee Law Office / Toronto, Ontario / For the Applicant"). This
module sorts each side's entry into a representation type:

    private            law firm or sole practitioner (immigration consultants included)
    gov_federal        Attorney General / Department of Justice Canada, PPSC, CRA
    other_public       provincial or municipal government, federal or provincial agencies,
                       commissions and boards with their own counsel, regulators
    legal_aid_clinic   legal aid, community clinics, public-interest non-profits
    self_or_none       no counsel listed for the side, or a party acting for itself
    not_counsel        the entry is a party heading, not counsel (layout artefact)
    unknown            nothing decided

Seed rules decide most entries; a character/word tf-idf logistic regression, trained on the
entries the rules label, decides the rest (pilot, 2026-11-28). Text is read in memory only: the
outputs carry citation, side and labels, never a name. The fitted model is not saved, because
its vocabulary contains names (CLAUDE.md publishing guardrails).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from courtdelay.common import paths

log = logging.getLogger(__name__)

COURTS = ["FC", "FCA", "TCC"]
SINCE = 2016
LABELS = [
    "private",
    "gov_federal",
    "other_public",
    "legal_aid_clinic",
    "self_or_none",
    "not_counsel",
    "unknown",
]
MODEL_CLASSES = ["private", "gov_federal", "other_public", "legal_aid_clinic"]
PROB_THRESHOLD = 0.6

# -- the block -------------------------------------------------------------------------------
SOL_RE = re.compile(
    r"^\s*(?:SOLICITORS? OF RECORD|COUNSEL OF RECORD|AVOCATS? INSCRITS?(?: AU DOSSIER)?)\s*:?\s*$",
    re.M | re.I,
)
SIDE_RE = re.compile(
    r"^(?:(?:counsel|agent|solicitors?|avocat(?:e|s)?)\s+(?:for|de|du|des|pour)|for|pour)\s+"
    r"(?:the\s+|le\s+|la\s+|les\s+|l['’]\s*)?(.{3,80}?)\s*:?\s*$",
    re.I,
)
FIRST_RE = re.compile(r"applicant|appellant|plaintiff|petitioner|demand|appel|requ[ée]r", re.I)
OTHER_RE = re.compile(
    r"respondent|defendant|minister|crown|intim|défend|ministre|his majesty|her majesty|sa majest",
    re.I,
)
INTERV_RE = re.compile(r"interven", re.I)
STOP_RE = re.compile(
    r"^\[\d+\]|^\d+\s|^footnote|^date\s*:|^(?:page|annex|schedule|appendix)\b", re.I
)
BLANK_RE = re.compile(r"^\[?\s*(?:blank|en blanc|blank/en blanc|n/?a|none|néant)\s*\]?$", re.I)
FIELD_RE = re.compile(r"^(?:name|nom|firm|cabinet|city|ville)\s*:\s*", re.I)
BARE_FIELD_RE = re.compile(r"(?:name|nom|firm|cabinet)\s*:?", re.I)


def _side(role: str) -> str:
    if INTERV_RE.search(role):
        return "intervener"
    if FIRST_RE.search(role):
        return "first"
    if OTHER_RE.search(role):
        return "other"
    return "unknown"


def extract_sides(page: str | None) -> list[tuple[str, str]] | None:
    """[(side, entry text)] from the last solicitors-of-record block, or None when there is no
    block. FC/FCA pages give the entry and then "For the X"; Tax Court pages give "For the X:"
    first, with Name/Firm fields that are blank when a party had no counsel."""
    if not page:
        return None
    ms = list(SOL_RE.finditer(page))
    if not ms:
        return None
    lines = []
    for ln in page[ms[-1].end() :].splitlines()[:40]:
        ln = ln.strip()
        if not ln:
            continue
        if STOP_RE.search(ln):
            break
        lines.append(ln)
    role_first = any(SIDE_RE.match(x) and x.endswith(":") for x in lines)
    out: list[tuple[str, str]] = []
    buf: list[str] = []
    cur = None
    for ln in lines:
        m = SIDE_RE.match(ln)
        if m:
            s = _side(m.group(1))
            if role_first:
                if cur is not None:
                    out.append((cur, "\n".join(buf)))
                cur, buf = s, []
            else:
                out.append((s, "\n".join(buf)))
                buf = []
            continue
        if BARE_FIELD_RE.fullmatch(ln):
            continue
        ln2 = FIELD_RE.sub("", ln)
        if ln2 and not BLANK_RE.match(ln2):
            buf.append(ln2)
    if role_first and cur is not None:
        out.append((cur, "\n".join(buf)))
    elif buf:
        out.append(("unknown", "\n".join(buf)))
    return out


# -- seed rules ------------------------------------------------------------------------------
FOLD = str.maketrans("éèêëàâîïôûùç’", "eeeeaaiiouuc'")
_PROVINCES = (
    "nova|new|manitoba|saskatchewan|alberta|british|ontario|quebec|yukon|nunavut|northwest"
    "|prince|newfoundland"
)
GOV_FED = re.compile(
    r"attorney general of canada|procureur general du canada|deputy attorney general"
    r"|sous-procureur general|department of justice(?! (?:of )?(?:" + _PROVINCES + r"))"
    r"|ministere de la justice(?! du quebec)|public prosecution service of canada"
    r"|service des poursuites penales du canada|canada revenue agency|justice canada"
)
GOV_OTHER = re.compile(
    r"attorney general (?:of|for) (?!canada)|ministry of the attorney general"
    r"|procureure? generale? du quebec|ministere de la justice du quebec|city of |ville de "
    r"|municipal|regional municipality|town of |county of |legal services branch"
    r"|government of (?!canada)|province of |crown law office|ministere du |ministry of "
)
AGENCY = re.compile(
    r"commission|tribunal|\bboard\b|\boffice of the\b|ombudsman|\bconseil\b|\bregie\b|registrar"
    r"|commissioner|privacy|competition bureau|\bagency\b"
)
AID = re.compile(
    r"legal aid|aide juridique|refugee law office|clinic|clinique|community legal"
    r"|legal services society|pro bono|legal assistance|student legal|law centre"
    r"|centre communautaire juridique|bureau d'aide"
)
PRIVATE = re.compile(
    r"\bllp\b|\bl\.l\.p\b|s\.?e\.?n\.?c|s\.?r\.?l|\blaw\b|avocats?\b|barristers?|solicitors?"
    r"|\bcounsel\b|lawyers?|professional corporation|\bp\.?c\b|\binc\b|law office|cabinet"
    r"|notaires?|\bltd\b|\bllc\b|\bme\s|\bmtre\b|attorneys?|legal\b|juridique"
)
FIRM_NAME = re.compile(r"\bllp\b|avocats|law (?:office|firm|corporation|group)")
SELF = re.compile(
    r"own behalf|self[- ]represented|propre compte|for (?:him|her|them)sel(?:f|ves)|in person"
    r"|personnellement"
)
CITY_LINE = re.compile(
    r",\s*[A-Za-zÀ-ÿ .()]{2,30}$|\b(?:ON|QC|BC|AB|MB|SK|NS|NB|NL|PE)\b\s*$", re.M
)
COUNSEL_WORD = re.compile(
    r"llp|law|avocat|barrister|solicitor|counsel|legal|attorney|justice|office|branch|services"
    r"|division|directorate",
    re.I,
)


def _fold(text: str | None) -> str:
    return (text or "").lower().translate(FOLD)


def not_counsel(text: str | None) -> bool:
    """A party heading that the layout put in the counsel slot: in parentheses, or in capitals
    with no address line and no word that names counsel ("MINISTER OF HEALTH")."""
    t = (text or "").strip()
    if not t:
        return False
    if re.fullmatch(r"\([^()]*\)?", t):
        return True
    letters = re.sub(r"[^A-Za-zÀ-ÿ]", "", t)
    return letters.isupper() and not CITY_LINE.search(t) and not COUNSEL_WORD.search(t)


def _keyword_label(t: str) -> str:
    if AID.search(t):
        return "legal_aid_clinic"
    if GOV_FED.search(t):
        return "gov_federal"
    if GOV_OTHER.search(t):
        return "other_public"
    if AGENCY.search(t) and not FIRM_NAME.search(t):
        return "other_public"
    if PRIVATE.search(t):
        return "private"
    return "unknown"


def rule_label(text: str | None) -> str:
    """Seed-rule label of one side's entry."""
    t = _fold(text)
    if not t.strip():
        return "self_or_none"
    if not_counsel(text):
        return "not_counsel"
    if SELF.search(t):
        rest = SELF.sub("", t)
        # "(on his own behalf)" of the other side often precedes the Crown's entry
        kw = _keyword_label(rest)
        return "self_or_none" if kw == "unknown" else kw
    return _keyword_label(t)


# -- units -----------------------------------------------------------------------------------
def load_units(courts: list[str] | None = None, since: int = SINCE) -> pl.DataFrame:
    """One row per side entry from cached A2AJ texts (English, else French). The text column
    stays in memory and is dropped before anything is written."""
    from courtdelay.sources.s3_a2aj_decisions import PAGE_CHARS, _parquet_for

    rows = []
    for court in courts or COURTS:
        path, _ = _parquet_for(court)
        if path is None:
            raise FileNotFoundError(f"no cached A2AJ file for {court}; run `courtdelay fetch s3`")
        df = (
            pl.scan_parquet(path)
            .select(
                pl.col("citation_en").alias("citation"),
                pl.col("document_date_en").dt.year().alias("year"),
                pl.coalesce(
                    pl.col("unofficial_text_en").str.slice(-PAGE_CHARS),
                    pl.col("unofficial_text_fr").str.slice(-PAGE_CHARS),
                ).alias("page"),
                pl.when(pl.col("unofficial_text_en").is_not_null())
                .then(pl.lit("en"))
                .otherwise(pl.lit("fr"))
                .alias("lang"),
            )
            .filter(pl.col("year") >= since)
            .collect()
        )
        for cit, yr, page, lang in df.iter_rows():
            sides = extract_sides(page)
            if sides is None:
                rows.append((court, yr, cit, lang, None, None, None, False))
                continue
            for k, (side, text) in enumerate(sides):
                rows.append((court, yr, cit, lang, k, side, text, True))
    return pl.DataFrame(
        rows,
        schema={
            "court": pl.Utf8,
            "year": pl.Int32,
            "citation": pl.Utf8,
            "lang": pl.Utf8,
            "ordinal": pl.Int32,
            "side": pl.Utf8,
            "text": pl.Utf8,
            "block_found": pl.Boolean,
        },
        orient="row",
    )


# -- classifier ------------------------------------------------------------------------------
def _model():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline, make_union

    vec = make_union(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=3, sublinear_tf=True),
        TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, sublinear_tf=True),
    )
    return make_pipeline(vec, LogisticRegression(C=4.0, max_iter=2000, class_weight="balanced"))


def _file_key(units: pl.DataFrame) -> pl.DataFrame:
    """Court file of each decision (first file number), so decisions of one file stay on one
    side of the train / gold split."""
    meta = paths.processed_dir() / "s3" / "decisions_meta.parquet"
    if not meta.exists():
        return units.with_columns(file_key=pl.col("citation"))
    m = pl.read_parquet(meta, columns=["citation_en", "file_numbers"]).rename(
        {"citation_en": "citation"}
    )
    return (
        units.join(m, on="citation", how="left")
        .with_columns(
            file_key=pl.coalesce(
                pl.col("file_numbers").str.split(",").list.first(), pl.col("citation")
            )
        )
        .drop("file_numbers")
    )


def gold_path() -> Path:
    return paths.data_dir() / "review" / "representation_gold.csv"


@dataclass
class Fit:
    units: pl.DataFrame  # every decision (block or not) and entry, with rule labels
    entries: pl.DataFrame  # entries with a block, labelled by rules, model and both
    model: object
    train: pl.DataFrame
    gold: pl.DataFrame | None


def fit(per_court_year: int = 160, seed: int = 11) -> Fit:
    """Load every entry, fit the model, label everything. The text columns hold names: keep
    them in memory (notebooks/ are committed without outputs)."""
    units = _file_key(load_units()).with_columns(
        rule=pl.col("text").map_elements(rule_label, return_dtype=pl.Utf8)
    )
    units = units.with_columns(
        rule=pl.when(pl.col("block_found")).then(pl.col("rule")).otherwise(None)
    )
    gold = pl.read_csv(gold_path()) if gold_path().exists() else None
    held = set()
    if gold is not None:
        held = set(
            units.join(gold.select("citation", "ordinal"), on=["citation", "ordinal"])[
                "file_key"
            ].to_list()
        )
    pool = units.filter(pl.col("rule").is_in(MODEL_CLASSES) & ~pl.col("file_key").is_in(held))
    train = pool.group_by("court", "year").map_groups(
        lambda g: g.sample(min(len(g), per_court_year), seed=seed)
    )
    clf = _model()
    clf.fit([_fold(t) for t in train["text"]], train["rule"].to_list())
    found = classify(clf, units.filter(pl.col("block_found")))
    return Fit(units=units, entries=found, model=clf, train=train, gold=gold)


def classify(clf, entries: pl.DataFrame) -> pl.DataFrame:
    """Add model_label, model_prob and the combined label (rules first, model for the rest) to
    a frame with a text column. Works on any text, e.g. pl.DataFrame({"text": ["..."]})."""
    if "rule" not in entries.columns:
        entries = entries.with_columns(
            rule=pl.col("text").map_elements(rule_label, return_dtype=pl.Utf8)
        )
    probs = clf.predict_proba([_fold(t) for t in entries["text"]])
    best = probs.argmax(axis=1)
    return entries.with_columns(
        model_label=pl.Series([clf.classes_[i] for i in best]),
        model_prob=pl.Series(probs.max(axis=1)),
    ).with_columns(
        label=pl.when(pl.col("rule") != "unknown")
        .then(pl.col("rule"))
        .when(pl.col("model_prob") >= PROB_THRESHOLD)
        .then(pl.col("model_label"))
        .otherwise(pl.lit("unknown"))
    )


def top_features(clf, n: int = 15) -> dict[str, list[str]]:
    """The n strongest n-grams for each class (they can include fragments of names)."""
    import numpy as np

    union, lr = clf.steps[0][1], clf.steps[1][1]
    names = np.array(union.get_feature_names_out())
    return {
        c: [str(x).split("__", 1)[-1] for x in names[np.argsort(lr.coef_[i])[::-1][:n]]]
        for i, c in enumerate(lr.classes_)
    }


def pilot(per_court_year: int = 160, seed: int = 11) -> dict:
    """Fit on a court x year subsample of rule-labelled entries (files in the gold set held
    out), label every entry, score against the hand-read gold set if present."""
    f = fit(per_court_year, seed)
    units, found, train, gold = f.units, f.entries, f.train, f.gold
    out = found.drop("text")
    dest = paths.processed_dir() / "s3"
    dest.mkdir(parents=True, exist_ok=True)
    out.write_parquet(dest / "representation_pilot.parquet")
    report = {
        "n_entries": len(found),
        "n_decisions": units["citation"].n_unique(),
        "block_found_share": units.unique("citation")["block_found"].mean(),
        "n_train": len(train),
        "train_classes": dict(train.group_by("rule").len().iter_rows()),
        "rule_unknown_share": (found["rule"] == "unknown").mean(),
        "final_unknown_share": (found["label"] == "unknown").mean(),
        "model_labels_on_rule_unknown": dict(
            found.filter(pl.col("rule") == "unknown").group_by("label").len().iter_rows()
        ),
        "parse_rates": parse_rates(units),
    }
    report["first_party_no_counsel_vs_appearances"] = check_against_appearances(out)
    if gold is not None:
        report["gold"] = score(found, gold)
    (dest / "representation_pilot_metrics.json").write_text(json.dumps(report, indent=2))
    return report


def first_party(entries: pl.DataFrame) -> pl.DataFrame:
    """Decision-level flag: the first party (applicant, appellant, plaintiff) had no counsel of
    record, either because the block has no entry for that side (FC/FCA pages leave it out) or
    because the entry is blank (Tax Court)."""
    return (
        entries.group_by("citation", "court", "year")
        .agg(
            has_first=(pl.col("side") == "first").any(),
            any_unknown_side=(pl.col("side") == "unknown").any(),
            first_none=((pl.col("side") == "first") & (pl.col("label") == "self_or_none")).any(),
        )
        .with_columns(
            # an entry whose side was not read may be the first party's: leave undecided
            first_no_counsel=pl.when(~pl.col("has_first") & pl.col("any_unknown_side"))
            .then(None)
            .otherwise(~pl.col("has_first") | pl.col("first_none"))
        )
    )


def parse_rates(units: pl.DataFrame) -> list[dict]:
    """Per court-year and language read: block found, side not detected, rule left unknown.
    Misses are reported, never dropped silently."""
    dec = units.group_by("court", "year", "lang", "citation").agg(
        block=pl.col("block_found").first(),
        n=pl.col("ordinal").count(),
        side_unknown=(pl.col("side") == "unknown").sum(),
        rule_unknown=(pl.col("rule") == "unknown").sum(),
    )
    return (
        dec.group_by("court", "year", "lang")
        .agg(
            decisions=pl.len(),
            block_found=pl.col("block").mean(),
            entries=pl.col("n").sum(),
            side_unknown_share=pl.col("side_unknown").sum() / pl.col("n").sum(),
            rule_unknown_share=pl.col("rule_unknown").sum() / pl.col("n").sum(),
        )
        .sort("court", "year", "lang")
        .to_dicts()
    )


def check_against_appearances(entries: pl.DataFrame) -> dict:
    """Compare first_no_counsel with the self-represented flag read from the Appearances block
    (s3_a2aj_decisions.counsel_counts)."""
    meta = paths.processed_dir() / "s3" / "decisions_meta.parquet"
    if not meta.exists():
        return {}
    m = pl.read_parquet(meta, columns=["citation_en", "self_represented"]).rename(
        {"citation_en": "citation"}
    )
    d = first_party(entries).join(m, on="citation").filter(pl.col("self_represented").is_not_null())
    out = {}
    for (court,), g0 in d.group_by("court"):
        g = g0.filter(pl.col("first_no_counsel").is_not_null())
        out[court] = {
            "n": len(g),
            "undecided_side_not_read": len(g0) - len(g),
            "no_counsel_of_record": float(g["first_no_counsel"].mean()),
            "appearances_self_represented": float(g["self_represented"].mean()),
            "agreement": float((g["first_no_counsel"] == g["self_represented"]).mean()),
        }
    return out


def score(found: pl.DataFrame, gold: pl.DataFrame, boot: int = 2000) -> dict:
    """Accuracy of rules alone and of rules + classifier against the hand-read labels, weighted
    back to the population by the stratum each gold entry was drawn from (bootstrap 95% CI)."""
    import numpy as np

    g = gold.join(
        found.select("citation", "ordinal", "rule", "label"),
        on=["citation", "ordinal"],
        how="inner",
    )
    if len(g) < len(gold):
        log.warning("gold: %d of %d entries no longer found", len(gold) - len(g), len(gold))
    # gold was drawn by stratum (first-version rule label); weight each entry back to its stratum
    n_s = g.group_by("stratum").len().rename({"len": "n"})
    g = g.join(n_s, on="stratum").with_columns(w=pl.col("stratum_population") / pl.col("n"))
    rng = np.random.default_rng(0)
    truth = g["gold"].to_numpy()
    w = g["w"].to_numpy()
    lab = np.isin(truth, MODEL_CLASSES + ["self_or_none"])
    res = {
        "n_gold": len(g),
        "gold_counts": dict(g.group_by("gold").len().iter_rows()),
        "weighted_share_not_counsel": float(w[truth == "not_counsel"].sum() / w.sum()),
        "weighted_share_unclear": float(w[truth == "unclear"].sum() / w.sum()),
    }
    # the default a classifier has to beat: "private" for whatever the rules leave
    g = g.with_columns(
        rules_else_private=pl.when(pl.col("rule") == "unknown")
        .then(pl.lit("private"))
        .otherwise(pl.col("rule"))
    )
    strata = g["stratum"].to_numpy()
    nc = np.isin(truth, ["not_counsel", "unclear"])
    systems = (
        ("rules", "rule"),
        ("rules_else_private", "rules_else_private"),
        ("rules_plus_model", "label"),
    )
    for name, col in systems:
        pred = g[col].to_numpy()
        ok = pred == truth
        # population weight of definite entries in each stratum, and accuracy within it
        per = {}
        for s_ in np.unique(strata[lab]):
            ix = np.where(lab & (strata == s_))[0]
            per[s_] = (w[ix].sum(), ok[ix])
        tot = sum(v[0] for v in per.values())
        point = sum(v[0] * v[1].mean() for v in per.values()) / tot
        # bootstrap within strata (stratum sizes fixed by design)
        bs = [
            sum(v[0] * rng.choice(v[1], len(v[1])).mean() for v in per.values()) / tot
            for _ in range(boot)
        ]
        # conservative: every stratum at its Wilson 95% lower bound, so a stratum with no
        # errors in a few dozen gold entries still counts as uncertain
        cons = sum(v[0] * _wilson_lower(int(v[1].sum()), len(v[1])) for v in per.values()) / tot
        unk = lab & (strata == "unknown")
        res[name] = {
            "weighted_accuracy": float(point),
            "ci95_stratified_bootstrap": [
                float(np.percentile(bs, 2.5)),
                float(np.percentile(bs, 97.5)),
            ],
            "conservative_lower_bound": float(cons),
            "errors_by_stratum": {str(k): [int((~v[1]).sum()), len(v[1])] for k, v in per.items()},
            "rule_unknown_stratum_correct": [int(ok[unk].sum()), int(unk.sum())],
            "raw_accuracy": float(ok[lab].mean()),
            "not_counsel_or_unclear_left_unknown": float(
                np.isin(pred[nc], ["unknown", "not_counsel"]).mean()
            ),
        }
    return res


def _wilson_lower(k: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = k / n
    centre = p + z * z / (2 * n)
    spread = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return (centre - spread) / (1 + z * z / n)
