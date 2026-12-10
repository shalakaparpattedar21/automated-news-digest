"""Fact grounding: a pure-Python layer that checks LLM claims against the article text the LLM was shown.

What this proves and what it does not:
  * "supported" = the cited article text contains the claim (name, amount, round, role ...).
  * It is NOT proof the claim is true in the real world. An outlet can be wrong; a name can appear in a different
    context. The report's `scope` field says so, and `needs_review` is set whenever support is incomplete.
  * Valid JSON or a successful LLM response is never treated as evidence of anything.

Checks per field type
  names (company, person, investors)  normalized phrase match; partial when only some name tokens appear
  amount     parsed to (value, currency) and compared numerically with amounts found in the text
  round/stage  canonical label (seed, series a ...) present in the text; ambiguous when it never appears next to the subject
  roles      phrase match, then token coverage inside one sentence, then fuzzy match; CTO/CEO/VP style aliases expanded
  free text  names and numbers in the claim must exist in the text; wording must overlap; an evidence quote is expected
  URLs       must be one of the cluster's URLs (or literally present in the text) or the value is dropped
Evidence snippets are copied from the source text by this module, never taken from the LLM's own words.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.config import Settings
from app.deduplication.url_normalizer import safe_normalize
from app.intelligence.schemas import (
    CATEGORY_FIELDS, EvidenceItem, EvidenceSnippet, FieldCheck, GroundingReport, InputInfo, QuoteCheck, SourceDoc,
)
from app.intelligence.textutil import STOP, content_tokens, normalize_text, split_sentences
from app.models.story import StoryCluster

CORP_SUFFIXES = frozenset("inc incorporated ltd limited llc corp corporation co gmbh plc ag sa".split())
ROLE_ALIASES = {
    "cto": "chief technology officer", "ceo": "chief executive officer", "cfo": "chief financial officer",
    "coo": "chief operating officer", "cmo": "chief marketing officer", "cpo": "chief product officer",
    "cro": "chief revenue officer", "ciso": "chief information security officer",
    "vp": "vice president", "svp": "senior vice president", "evp": "executive vice president",
}
STATUS_SCORE = {"supported": 1.0, "partial": 0.5, "ambiguous": 0.5, "unsupported": 0.0}
IDENTITY_FIELDS = frozenset({"company", "person"})
LEXICON = {
    "fundraising": "raise raised raises raising funding round series seed investor investors investment invested valuation capital financing".split(),
    "talent_move": "appoint appointed appoints hire hired hires joins joined named promoted promotes resign resigned departs departure leaves succeeds chief president head".split(),
    "startup_hiring": "hiring hire hires recruit recruiting roles openings positions careers apply vacancies jobs job".split(),
}

_CURRENCY = {"$": "USD", "us$": "USD", "usd": "USD", "dollars": "USD", "€": "EUR", "eur": "EUR", "euros": "EUR",
             "£": "GBP", "gbp": "GBP", "pounds": "GBP", "₹": "INR", "inr": "INR", "rupees": "INR"}
_MULT = {"billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3,
         "crore": 1e7, "lakh": 1e5}
_AMT = re.compile(
    r"(?<![\w.])(?P<c1>us\$|[$€£₹]|usd|eur|gbp|inr)?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<mag>billion|million|thousand|crore|lakh|bn|mn|m|b|k)(?![a-z0-9]))?"
    r"(?:\s?(?P<c2>dollars|euros|pounds|rupees|usd|eur|gbp|inr)(?![a-z]))?", re.I)
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_ROUND = re.compile(r"\b(pre seed|preseed|seed|angel|series [a-k])\b")
_CAPWORD = re.compile(r"\b[A-Z][A-Za-z]{2,}\b")


@dataclass(frozen=True)
class Amount:
    value: float
    currency: str | None


def parse_amounts(text: str) -> list[Amount]:
    out: list[Amount] = []
    for m in _AMT.finditer(text):
        cur = m.group("c1") or m.group("c2")
        mag = m.group("mag")
        if not cur and not mag:
            continue  # a bare number is not a money amount
        value = float(m.group("num").replace(",", "")) * (_MULT[mag.lower()] if mag else 1.0)
        out.append(Amount(value, _CURRENCY.get(cur.lower()) if cur else None))
    return out


def canonical_rounds(norm: str) -> set[str]:
    return {m.group(1).replace("preseed", "pre seed") for m in _ROUND.finditer(norm)}


def expand_roles(norm: str) -> str:
    return " ".join(ROLE_ALIASES.get(t, t) for t in norm.split())


def strip_corp_suffix(norm: str) -> str:
    toks = norm.split()
    while len(toks) > 1 and toks[-1] in CORP_SUFFIXES:
        toks.pop()
    return " ".join(toks)


@dataclass(frozen=True)
class Sentence:
    doc: int
    raw: str
    norm: str
    xnorm: str  # role aliases expanded
    padded: str
    xpadded: str


class SourceIndex:
    """Sentence/token/number/amount index over exactly the text that was sent to the LLM."""

    def __init__(self, docs: list[SourceDoc]):
        self.docs = docs
        self.sentences: list[Sentence] = []
        self.tokens: set[str] = set()
        self.numbers: set[str] = set()
        self.amounts: list[tuple[Amount, int]] = []
        self.doc_norm: list[str] = []
        for di, d in enumerate(docs):
            for raw in split_sentences(d.text):
                norm = normalize_text(raw)
                if not norm:
                    continue
                x = expand_roles(norm)
                si = len(self.sentences)
                self.sentences.append(Sentence(di, raw, norm, x, f" {norm} ", f" {x} "))
                self.tokens.update(norm.split())
                self.amounts.extend((a, si) for a in parse_amounts(raw))
            self.doc_norm.append(normalize_text(d.text))
            self.numbers.update(n.replace(",", "").rstrip(".") for n in _NUM.findall(d.text))

    def find(self, phrase_norm: str, expanded: bool = False) -> list[int]:
        needle = f" {phrase_norm} "
        return [i for i, s in enumerate(self.sentences) if needle in (s.xpadded if expanded else s.padded)]

    def snippets(self, sentence_ids: list[int], match_type: str, limit: int = 2) -> list[EvidenceSnippet]:
        out: list[EvidenceSnippet] = []
        for si in sentence_ids[:limit]:
            s = self.sentences[si]
            d = self.docs[s.doc]
            out.append(EvidenceSnippet(article_id=d.article_id, source_url=d.url, snippet=s.raw[:300], match_type=match_type))
        return out


# --------------------------------------------------------------------------- individual checks
def _check(field: str, value, status: str, method: str, detail: str | None = None, evidence: list[EvidenceSnippet] | None = None) -> FieldCheck:
    return FieldCheck(field=field, value=value, status=status, method=method, detail=detail, evidence=evidence or [])


def check_name(idx: SourceIndex, field: str, value: str) -> FieldCheck:
    norm = strip_corp_suffix(normalize_text(value))
    if not norm:
        return _check(field, value, "unsupported", "name", "empty after normalization")
    hits = idx.find(norm)
    if hits:
        return _check(field, value, "supported", "exact_phrase", evidence=idx.snippets(hits, "exact_phrase"))
    toks = norm.split()
    present = [t for t in toks if t in idx.tokens]
    if len(toks) >= 2 and present:
        cov = len(present) / len(toks)
        if cov == 1.0:
            return _check(field, value, "partial", "tokens_not_adjacent", "all name tokens appear, but never together")
        if cov >= 0.5:
            return _check(field, value, "partial", "partial_name",
                          f"only {present} of the name appear in the text; missing {[t for t in toks if t not in idx.tokens]}")
    return _check(field, value, "unsupported", "name", "name does not appear in the source text")


def check_amount(idx: SourceIndex, value: str, subject_norm: str | None) -> FieldCheck:
    parsed = parse_amounts(value)
    if not parsed:
        n = normalize_text(value)
        hits = idx.find(n) if n else []
        if hits:
            return _check("amount", value, "supported", "literal_phrase", evidence=idx.snippets(hits, "exact_phrase"))
        return _check("amount", value, "unsupported", "amount", "amount could not be parsed and does not appear literally in the text")
    want = parsed[0]
    matches = [(a, si) for a, si in idx.amounts if math.isclose(a.value, want.value, rel_tol=1e-6)]
    if not matches:
        seen = sorted({a.value for a, _ in idx.amounts})
        return _check("amount", value, "unsupported", "numeric_amount",
                      f"{want.value:,.0f} not found; amounts in text: {[f'{v:,.0f}' for v in seen] or 'none'}")
    sent_ids = sorted({si for _, si in matches})
    ev = idx.snippets(sent_ids, "numeric")
    if want.currency and all(a.currency and a.currency != want.currency for a, _ in matches):
        return _check("amount", value, "partial", "numeric_amount",
                      f"value matches but currency differs (claimed {want.currency}, text {sorted({a.currency for a, _ in matches})})", ev)
    distinct = {round(a.value, 2) for a, _ in idx.amounts}
    if len(distinct) > 1 and subject_norm and not any(f" {subject_norm} " in idx.sentences[si].padded for si in sent_ids):
        return _check("amount", value, "ambiguous", "numeric_amount",
                      "amount appears, but never in a sentence naming the company, and the text contains other amounts", ev)
    return _check("amount", value, "supported", "numeric_amount", evidence=ev)


def _generic_phrase(idx: SourceIndex, field: str, value: str, s: Settings, expanded: bool) -> FieldCheck:
    x = expand_roles(normalize_text(value)) if expanded else normalize_text(value)
    if not x:
        return _check(field, value, "unsupported", "phrase", "empty after normalization")
    hits = idx.find(x, expanded=True)
    if hits:
        return _check(field, value, "supported", "exact_phrase", evidence=idx.snippets(hits, "exact_phrase"))
    toks = content_tokens(x)
    if not toks:
        return _check(field, value, "unsupported", "phrase", "no checkable words")
    best, best_i = 0.0, -1
    for i, sn in enumerate(idx.sentences):
        st = set(sn.xnorm.split())
        cov = sum(t in st for t in toks) / len(toks)
        if cov > best:
            best, best_i = cov, i
    if best >= s.role_token_support:
        return _check(field, value, "supported", "token_coverage", f"{best:.0%} of key words in one sentence", idx.snippets([best_i], "token_coverage"))
    if len(x) >= 8:
        for i, sn in enumerate(idx.sentences):
            if fuzz.partial_ratio(x, sn.xnorm) >= 90:
                return _check(field, value, "supported", "fuzzy", evidence=idx.snippets([i], "fuzzy"))
    overall = sum(t in idx.tokens for t in toks) / len(toks)
    if overall >= 0.5:
        return _check(field, value, "partial", "token_coverage", "key words appear in the text but not together in one sentence")
    return _check(field, value, "unsupported", "phrase", "wording not found in the source text")


def check_role(idx: SourceIndex, field: str, value: str, s: Settings) -> FieldCheck:
    return _generic_phrase(idx, field, value, s, expanded=True)


def check_round(idx: SourceIndex, field: str, value: str, subject_norm: str | None, amount_value: str | None, s: Settings) -> FieldCheck:
    want = canonical_rounds(normalize_text(value))
    if not want:  # e.g. "growth round", "bridge": generic phrase check
        return _generic_phrase(idx, field, value, s, expanded=False)
    hit_ids = [i for i, sn in enumerate(idx.sentences) if want & canonical_rounds(sn.norm)]
    if not hit_ids:
        seen = sorted(set().union(*(canonical_rounds(sn.norm) for sn in idx.sentences)))
        return _check(field, value, "unsupported", "canonical_round", f"{sorted(want)} not found; rounds in text: {seen or 'none'}")
    ev = idx.snippets(hit_ids, "exact_phrase")
    all_rounds = set().union(*(canonical_rounds(sn.norm) for sn in idx.sentences))
    amt_norm = None
    if amount_value:
        pa = parse_amounts(amount_value)
        amt_ids = {si for a, si in idx.amounts if pa and math.isclose(a.value, pa[0].value, rel_tol=1e-6)}
    else:
        amt_ids = set()
    anchored = any((subject_norm and f" {subject_norm} " in idx.sentences[i].padded) or i in amt_ids for i in hit_ids)
    if len(all_rounds) > 1 and not anchored:
        return _check(field, value, "ambiguous", "canonical_round",
                      f"text mentions several rounds {sorted(all_rounds)}; the claimed one never appears next to the company or amount", ev)
    return _check(field, value, "supported", "canonical_round", evidence=ev)


def check_url(cluster: StoryCluster, docs: list[SourceDoc], value: str) -> tuple[FieldCheck, str | None]:
    resolved, note = resolve_url(value, cluster)
    if resolved:
        return _check("apply_or_source_url", value, "supported", "cluster_url", note), resolved
    if any(value in d.text for d in docs):
        return _check("apply_or_source_url", value, "supported", "url_in_text"), value
    return _check("apply_or_source_url", value, "unsupported", "cluster_url", "URL is neither a cluster source URL nor present in the article text"), None


def resolve_url(url: str, cluster: StoryCluster) -> tuple[str | None, str | None]:
    """Exact match against the cluster's URLs; otherwise map back via the normalized form (recorded, not silent)."""
    if url in set(cluster.source_urls):
        return url, None
    n = safe_normalize(url)
    if n:
        for a in cluster.articles:
            if a.normalized_url == n:
                return a.url, f"remapped from '{url}' to the exact published URL"
    return None, "not a URL of this cluster"


def _capitalized_names(text: str) -> list[str]:
    out = []
    for m in _CAPWORD.finditer(text):
        before = text[: m.start()].rstrip()
        if not before or before[-1] in ".!?:\n":
            continue  # sentence-initial capital: not evidence of a proper noun
        w = m.group()
        if normalize_text(w) not in STOP:
            out.append(w)
    return out


def check_freetext(idx: SourceIndex, field: str, value: str, quote_snips: list[EvidenceSnippet], s: Settings, needs_quote: bool = True) -> FieldCheck:
    nums = {n.replace(",", "").rstrip(".") for n in _NUM.findall(value)}
    missing_nums = sorted(n for n in nums if n not in idx.numbers)
    missing_names = sorted({w for w in _capitalized_names(value) if normalize_text(w) not in idx.tokens})
    toks = content_tokens(normalize_text(value))
    overlap = (sum(t in idx.tokens for t in toks) / len(toks)) if toks else 0.0
    problems = []
    if missing_nums:
        problems.append(f"numbers not in source text: {missing_nums}")
    if missing_names:
        problems.append(f"names not in source text: {missing_names}")
    detail = f"content-word overlap {overlap:.0%}"
    ev = quote_snips[:2]
    if problems:
        return _check(field, value, "unsupported", "freetext", "; ".join(problems) + f"; {detail}", ev)
    lexical_ok = overlap >= s.freetext_overlap_min
    if not needs_quote:
        return _check(field, value, "supported" if lexical_ok else "partial", "freetext", detail, ev)
    if lexical_ok and quote_snips:
        return _check(field, value, "supported", "freetext+quote", detail, ev)
    if lexical_ok:
        return _check(field, value, "partial", "freetext", f"{detail}; no verified evidence quote", ev)
    if quote_snips:
        return _check(field, value, "partial", "freetext", f"{detail} (below threshold); quote verified but wording differs", ev)
    return _check(field, value, "unsupported", "freetext", f"{detail}; no verified evidence quote")


def _aggregate(field: str, values: list[str], per_item: list[FieldCheck]) -> FieldCheck:
    statuses = [c.status for c in per_item]
    ev = [e for c in per_item for e in c.evidence][:4]
    bad = [f"{c.value} ({c.status})" for c in per_item if c.status != "supported"]
    if all(st == "supported" for st in statuses):
        return _check(field, values, "supported", "per_item", evidence=ev)
    if all(st == "unsupported" for st in statuses):
        return _check(field, values, "unsupported", "per_item", f"no item supported: {bad}", ev)
    return _check(field, values, "partial", "per_item", f"not fully supported: {bad}", ev)


# --------------------------------------------------------------------------- quotes
def verify_quotes(items: list[EvidenceItem], idx: SourceIndex, cluster: StoryCluster, valid_fields: set[str], s: Settings
                  ) -> tuple[list[QuoteCheck], dict[str, list[EvidenceSnippet]]]:
    checks: list[QuoteCheck] = []
    by_field: dict[str, list[EvidenceSnippet]] = {}
    for it in items:
        resolved, _ = resolve_url(it.source_url, cluster)
        q = normalize_text(it.quote)
        doc_i, how = None, None
        for di, dn in enumerate(idx.doc_norm):
            if q and f" {q} " in f" {dn} ":
                doc_i, how = di, "exact"
                break
        if doc_i is None and len(q) >= 20:
            for di, dn in enumerate(idx.doc_norm):
                if fuzz.partial_ratio(q, dn) >= s.quote_fuzzy_threshold:
                    doc_i, how = di, "fuzzy"
                    break
        found = doc_i is not None
        url_ok = bool(found and resolved and idx.docs[doc_i].url == resolved)
        note = None
        if it.field not in valid_fields and it.field != "headline":
            note = f"unknown field '{it.field}'"
        elif not found:
            note = "quote not found in the source text"
        elif not resolved:
            note = "cited URL is not a URL of this cluster"
        elif not url_ok:
            note = "quote exists, but in a different article than the cited URL"
        checks.append(QuoteCheck(field=it.field, quote_found=found, match=how, claimed_url=it.source_url, url_ok=url_ok, note=note))
        if found and it.field in valid_fields | {"headline"}:
            first = " ".join(q.split()[:6])
            cand = [i for i, sn in enumerate(idx.sentences) if sn.doc == doc_i and f" {first} " in sn.padded]
            sn = idx.sentences[cand[0]] if cand else next(x for x in idx.sentences if x.doc == doc_i)
            by_field.setdefault(it.field, []).append(EvidenceSnippet(
                article_id=idx.docs[doc_i].article_id, source_url=idx.docs[doc_i].url, snippet=sn.raw[:300],
                match_type="quote_verified", origin="llm_quote_verified"))
    return checks, by_field


# --------------------------------------------------------------------------- orchestration
@dataclass
class GroundingResult:
    data: dict
    report: GroundingReport
    source_urls: list[str]


def ground_story(ext, cluster: StoryCluster, docs: list[SourceDoc], info: InputInfo, s: Settings) -> GroundingResult:
    category = ext.category
    fields = CATEGORY_FIELDS[category]
    idx = SourceIndex(docs)
    data = {f: getattr(ext, f) for f in fields}
    subject = data.get("company") or data.get("person")
    subject_norm = strip_corp_suffix(normalize_text(subject)) if subject else None

    quote_checks, quote_ev = verify_quotes(ext.evidence, idx, cluster, set(fields), s)
    checks: list[FieldCheck] = []
    dropped: list[dict] = []
    url_notes: list[str] = []
    verified_url: str | None = None

    for f in fields:
        v = data[f]
        if v is None or v == []:
            checks.append(_check(f, v, "missing", "not_extracted"))
            continue
        if f in IDENTITY_FIELDS:
            c = check_name(idx, f, v)
        elif f == "amount":
            c = check_amount(idx, v, subject_norm)
        elif f == "round":
            c = check_round(idx, f, v, subject_norm, data.get("amount"), s)
        elif f == "stage":
            c = check_round(idx, f, v, subject_norm, None, s)
        elif f in ("previous_role", "new_role"):
            c = check_role(idx, f, v, s)
        elif f == "investors":
            c = _aggregate(f, v, [check_name(idx, f, x) for x in v])
        elif f == "notable_roles":
            c = _aggregate(f, v, [check_role(idx, f, x, s) for x in v])
        elif f == "apply_or_source_url":
            c, verified_url = check_url(cluster, docs, v)
            if verified_url and verified_url != v:
                data[f] = verified_url
                url_notes.append(f"apply_or_source_url remapped from '{v}' to '{verified_url}'")
            if c.status == "unsupported":
                dropped.append({"field": f, "value": v, "reason": c.detail})
                data[f] = None
        else:  # summary / what_they_do / why_it_matters
            c = check_freetext(idx, f, v, quote_ev.get(f, []), s)
        extra = [e for e in quote_ev.get(f, []) if e.snippet not in {x.snippet for x in c.evidence}]
        c.evidence = (c.evidence + extra)[:3]
        checks.append(c)
    if ext.headline:
        h = check_freetext(idx, "headline", ext.headline, quote_ev.get("headline", []), s, needs_quote=False)
        checks.append(h)

    # --- source URLs: exact, cluster-bound
    valid_urls: list[str] = []
    for u in ext.source_urls:
        resolved, note = resolve_url(u, cluster)
        if resolved:
            if resolved not in valid_urls:
                valid_urls.append(resolved)
            if note:
                url_notes.append(note)
        else:
            url_notes.append(f"dropped cited URL '{u}': not a URL of this cluster")

    reasons: set[str] = set()
    for c in checks:
        if c.status in ("unsupported", "partial", "ambiguous"):
            reasons.add(f"field_{c.status}:{c.field}")
        if c.field in IDENTITY_FIELDS and c.status != "supported":
            reasons.add("identity_not_verified")
    for q in quote_checks:
        if not q.quote_found:
            reasons.add(f"evidence_quote_not_found:{q.field}")
        elif not q.url_ok:
            reasons.add(f"evidence_url_mismatch:{q.field}")
    if ext.uncertain_claims:
        reasons.add("llm_flagged_uncertain_claims")
    if not valid_urls:
        reasons.add("no_valid_source_url")
        derived = []
        for c in checks:
            for e in c.evidence:
                if e.source_url not in derived:
                    derived.append(e.source_url)
        if derived:
            valid_urls = derived
            url_notes.append("source_urls derived from grounding evidence because the LLM cited no valid URL")
    kws = LEXICON.get(category)
    if kws:
        joined = " ".join(idx.doc_norm)
        if not any(f" {k} " in f" {joined} " for k in kws):
            reasons.add("category_signal_weak")
    if info.truncated and any(c.status in ("unsupported", "partial") for c in checks):
        reasons.add("input_truncated")

    scored = [(c, 2.0 if c.field in IDENTITY_FIELDS else 1.0) for c in checks if c.status != "missing"]
    if scored:
        score = sum(STATUS_SCORE[c.status] * w for c, w in scored) / sum(w for _, w in scored)
        statuses = {c.status for c, _ in scored}
        level = "supported" if statuses == {"supported"} else ("unsupported" if statuses == {"unsupported"} else "partial")
    else:
        score, level = 0.0, "not_checked"
        reasons.add("nothing_verifiable")
    report = GroundingReport(
        support_level=level, verification_score=round(score, 4), checks=checks, quote_checks=quote_checks,
        url_notes=url_notes, dropped_values=dropped, needs_review=bool(reasons), review_reasons=sorted(reasons))
    return GroundingResult(data=data, report=report, source_urls=valid_urls)
