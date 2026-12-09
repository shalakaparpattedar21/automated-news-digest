"""Title features, candidate blocking and pairwise story-similarity decisions.

Pipeline for one pair (cheap checks first, RapidFuzz last):
  1. time gate      - articles further apart than time_window_hours are different stories
  2. length gate    - titles with < 3 tokens are too ambiguous to fuzzy-match
  3. vetoes         - conflicting funding amount / round / event type / named entities => NOT the same event,
                      no matter how similar the wording ("Acme raises $10M seed" vs "Acme raises $50M Series B")
  4. fuzzy score    - RapidFuzz ratio over token-sorted normalized titles
  5. borderline     - [borderline_low, title_threshold) additionally needs lead-paragraph agreement
  6. structured     - titles too differently worded for fuzzy matching still match when independent structured
                      evidence agrees: shared rare names (company/person) + same amount + same round + same
                      event type. Needs >= min_structured_evidence points; vetoes always win.
Company-name overlap alone never merges two articles (a shared company gives 1 point; 3 are required).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Iterator

from rapidfuzz import fuzz

from app.config import Settings
from app.models.article import Article

STOPWORDS = frozenset(
    "a an the and or but of in on at to for from by with as is are was were be been it its this that these those "
    "over after before into out up down new more than will has have had not no can could would may says say said "
    "how why what who when where which their his her our your you we they he she i amid about via vs".split()
)
# Words common to nearly all startup news: useless as blocking keys.
GENERIC = frozenset(
    "startup startups company companies firm funding fund funds million billion round led backed series seed "
    "tech technology platform app apps ai report reports news today announces announced announce launches "
    "launch launched unveils debuts plans plan expands expand".split()
)
EVENT_GROUPS: dict[str, frozenset[str]] = {
    "funding": frozenset("raises raised raise raising funding round series seed valuation invests invested investment secures secured".split()),
    "leadership": frozenset("hires hired appoints appointed names named joins joined departs departing resigns resigned exits leaves promoted promotes".split()),
    "acquisition": frozenset("acquires acquired acquisition buys bought merger merges merged takeover".split()),
    "layoffs": frozenset("layoffs lays laid fires".split()),
    "launch": frozenset("launches launched unveils releases released debuts introduces".split()),
    "hiring": frozenset("hiring recruiting".split()),
}
WORD_TO_EVENT = {w: g for g, ws in EVENT_GROUPS.items() for w in ws}

_AMOUNT = re.compile(
    r"(?:[$€£₹]\s?(\d[\d,]*(?:\.\d+)?)\s?(billion|million|thousand|crore|lakh|bn|mn|cr|b|m|k)?\b)"
    r"|(?:\b(\d[\d,]*(?:\.\d+)?)\s?(billion|million|crore|lakh|bn|mn)\b)",
    re.I,
)
_MULT = {"billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3,
         "crore": 1e7, "cr": 1e7, "lakh": 1e5}
_ROUND = re.compile(r"\b(pre[- ]?seed|seed|series [a-k]|angel)\b", re.I)
_LEADING_LABEL = re.compile(r"^(?:exclusive|breaking|report|update|watch|opinion|analysis)\s*:\s*", re.I)
_SEPARATORS = (" | ", " - ", " – ", " — ", " :: ")
_POSSESSIVE = re.compile(r"[’']s\b")
_PUNCT = re.compile(r"[^\w\s]")


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()


def extract_amounts(title: str) -> frozenset[float]:
    out: set[float] = set()
    for m in _AMOUNT.finditer(title):
        num, mag = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        try:
            val = float(num.replace(",", ""))
        except ValueError:
            continue
        out.add(round(val * _MULT.get((mag or "").lower(), 1.0), 2))
    return frozenset(out)


def normalize_title(title: str, source_name: str | None = None) -> str:
    """Casefold, strip accents, drop '| Source' suffixes and leading labels, remove punctuation."""
    t = _fold(title)
    if source_name:
        src = _PUNCT.sub("", _fold(source_name)).strip()
        for sep in _SEPARATORS:
            head, found, tail = t.rpartition(sep)
            if found and src and (src in _PUNCT.sub("", tail) or _PUNCT.sub("", tail).strip() in src):
                t = head
                break
    t = _LEADING_LABEL.sub("", t)
    t = _POSSESSIVE.sub("", t)
    t = _PUNCT.sub(" ", t)
    return " ".join(t.split())


@dataclass(frozen=True, slots=True)
class TitleFeatures:
    key: str  # normalized title
    sorted_key: str  # tokens sorted - what RapidFuzz compares (== token_sort_ratio, but sorted once)
    n_tokens: int
    tokens: frozenset[str]  # distinctive tokens, used for blocking and shared-token evidence
    amounts: frozenset[float]
    rounds: frozenset[str]
    events: frozenset[str]
    entities: frozenset[str]  # capitalized distinctive tokens ~ proper nouns (company/person names)
    lead: str  # first N chars of body text (used only for borderline pairs)
    ts: float | None  # unix seconds or None (missing date is explicit, never guessed)


def build_features(a: Article, lead_chars: int) -> TitleFeatures:
    key = normalize_title(a.title, a.source_name)
    words = key.split()
    raw_lower = _fold(a.title)
    distinctive = frozenset(w for w in words if len(w) >= 3 and w not in STOPWORDS and w not in GENERIC and w not in WORD_TO_EVENT)
    entities = frozenset(
        n for n in (_PUNCT.sub("", _POSSESSIVE.sub("", _fold(w))) for w in a.title.split() if w[:1].isupper())
        if n in distinctive
    )
    return TitleFeatures(
        key=key,
        sorted_key=" ".join(sorted(words)),
        n_tokens=len(words),
        tokens=distinctive,
        amounts=extract_amounts(a.title),
        rounds=frozenset(r.lower().replace("-", " ").replace("  ", " ") for r in _ROUND.findall(raw_lower)),
        events=frozenset(WORD_TO_EVENT[w] for w in words if w in WORD_TO_EVENT),
        entities=entities,
        lead=" ".join(a.clean_text[: lead_chars * 2].split())[:lead_chars].casefold() if a.clean_text else "",
        ts=a.published_at.timestamp() if a.published_at else None,
    )


@dataclass(frozen=True, slots=True)
class PairResult:
    score: float  # 0 when gated/vetoed/short; otherwise RapidFuzz 0-100 (0 if below the scoring floor)
    matched: bool
    method: str | None  # title_exact | title_fuzzy | title_fuzzy+lead
    reason: str
    vetoed: bool = False


class PairEvaluator:
    """Scores article pairs and counts the work done (for benchmarking / explainability)."""

    def __init__(self, feats: list[TitleFeatures], cfg: Settings):
        self.f = feats
        self.cfg = cfg
        self._cache: dict[tuple[int, int], PairResult] = {}
        self.pairs_evaluated = 0  # every evaluate() that was not a cache hit
        self.fuzzy_comparisons = 0  # RapidFuzz title ratio calls
        self.lead_comparisons = 0  # RapidFuzz lead-text calls (borderline only)
        self.vetoed = 0
        self.time_gated = 0
        self._floor = min(cfg.borderline_low, cfg.merge_min_score)
        # "Name-like" entities are rare in the corpus (company / person / product names). Common capitalized
        # words (cities, job titles, suffixes like "Energy") are not discriminating and are ignored below.
        df = Counter(tok for f in feats for tok in f.entities)
        cutoff = max(cfg.entity_rare_df_min, int(cfg.entity_rare_df_frac * len(feats)))
        self.name_like = frozenset(tok for tok, c in df.items() if c <= cutoff)

    def evaluate(self, i: int, j: int, remember: bool = False) -> PairResult:
        if i > j:
            i, j = j, i
        hit = self._cache.get((i, j))
        if hit is not None:
            return hit
        res = self._compute(i, j)
        if remember or res.matched:  # never cache the O(n^2) non-matches: memory stays bounded
            self._cache[(i, j)] = res
        return res

    def _compute(self, i: int, j: int) -> PairResult:
        a, b, cfg = self.f[i], self.f[j], self.cfg
        self.pairs_evaluated += 1
        if a.ts is not None and b.ts is not None and abs(a.ts - b.ts) > cfg.time_window_hours * 3600:
            self.time_gated += 1
            return PairResult(0.0, False, None, "outside_time_window")
        if a.n_tokens < 3 or b.n_tokens < 3:
            return PairResult(0.0, False, None, "title_too_short")
        if a.amounts and b.amounts and a.amounts.isdisjoint(b.amounts):
            self.vetoed += 1
            return PairResult(0.0, False, None, f"veto:amount_conflict {sorted(a.amounts)} vs {sorted(b.amounts)}", True)
        if a.rounds and b.rounds and a.rounds.isdisjoint(b.rounds):
            self.vetoed += 1
            return PairResult(0.0, False, None, f"veto:round_conflict {sorted(a.rounds)} vs {sorted(b.rounds)}", True)
        if a.events and b.events and a.events.isdisjoint(b.events):
            self.vetoed += 1
            return PairResult(0.0, False, None, f"veto:event_conflict {sorted(a.events)} vs {sorted(b.events)}", True)

        if a.entities and b.entities:
            shared = a.entities & b.entities
            coef = len(shared) / min(len(a.entities), len(b.entities))
            if coef < cfg.entity_overlap_min:
                self.vetoed += 1
                return PairResult(0.0, False, None, f"veto:entity_mismatch {sorted(a.entities)} vs {sorted(b.entities)}", True)
            # each side names a rare entity the other lacks => different subjects (other company / other product)
            ex_a, ex_b = (a.entities - b.entities) & self.name_like, (b.entities - a.entities) & self.name_like
            if ex_a and ex_b:
                self.vetoed += 1
                return PairResult(0.0, False, None, f"veto:exclusive_names {sorted(ex_a)} vs {sorted(ex_b)}", True)

        self.fuzzy_comparisons += 1
        score = float(fuzz.ratio(a.sorted_key, b.sorted_key, score_cutoff=self._floor))
        if a.key == b.key:
            return PairResult(100.0, True, "title_exact", "identical normalized titles")
        if score >= cfg.title_threshold:
            return PairResult(score, True, "title_fuzzy", f"title similarity {score:.1f} >= {cfg.title_threshold:g}; no amount/round/event conflict")
        if score >= cfg.borderline_low:
            shared = len(a.tokens & b.tokens)
            if a.lead and b.lead and shared >= 2:
                self.lead_comparisons += 1
                lead = float(fuzz.token_set_ratio(a.lead, b.lead))
                if lead >= cfg.lead_threshold:
                    return PairResult(score, True, "title_fuzzy+lead",
                                      f"borderline title {score:.1f}; lead text {lead:.1f} >= {cfg.lead_threshold:g}; {shared} shared distinctive tokens")
        structured = self._structured(a, b)
        if structured is not None:
            raw = float(fuzz.ratio(a.sorted_key, b.sorted_key))
            return PairResult(raw, True, "structured_evidence", structured)
        if score >= cfg.borderline_low:
            return PairResult(score, False, None, f"borderline title {score:.1f} not confirmed by lead text or structured evidence")
        return PairResult(score, False, None, "below_threshold")

    def _structured(self, a: TitleFeatures, b: TitleFeatures) -> str | None:
        """Independent structured agreement; returns an explanation if >= min_structured_evidence points."""
        names = sorted(a.entities & b.entities & self.name_like)
        amount = sorted(a.amounts & b.amounts)
        rnd = sorted(a.rounds & b.rounds)
        event = sorted(a.events & b.events)
        points = len(names) + bool(amount) + bool(rnd) + bool(event)
        if points >= self.cfg.min_structured_evidence and names:  # at least one shared rare name is mandatory
            parts = [f"names={names}"] + ([f"amount={amount}"] if amount else []) + ([f"round={rnd}"] if rnd else []) + ([f"event={event}"] if event else [])
            return f"structured evidence {points} >= {self.cfg.min_structured_evidence}: " + ", ".join(parts)
        return None


def candidate_pairs_blocked(feats: list[TitleFeatures], cfg: Settings) -> Iterator[tuple[int, int]]:
    """Inverted-index blocking: yield (i, j), i < j, that share >= min_shared_tokens distinctive tokens.

    Candidates are ENUMERATED only through rare tokens (posting list <= max_posting_size); very common tokens
    ("Robotics", "chief") would reintroduce quadratic behaviour as a generator. But they still COUNT toward the
    shared-token requirement, so "Acme Robotics" = 2 shared tokens at any corpus size. (Counting only rare tokens
    made recall collapse at 5,000 articles: found by the benchmark.) Deterministic: depends only on input order.
    """
    postings: dict[str, list[int]] = defaultdict(list)
    for idx, f in enumerate(feats):
        for tok in f.tokens:
            postings[tok].append(idx)
    cap = cfg.max_posting_size
    for i, f in enumerate(feats):
        seen: set[int] = set()
        for tok in f.tokens:
            plist = postings[tok]
            if len(plist) > cap:
                continue
            seen.update(j for j in plist if j > i)
        for j in sorted(seen):
            need = min(cfg.min_shared_tokens, len(f.tokens), len(feats[j].tokens))
            if len(f.tokens & feats[j].tokens) >= need:
                yield i, j


def candidate_pairs_all(feats: list[TitleFeatures], cfg: Settings) -> Iterator[tuple[int, int]]:
    """Naive O(n^2) baseline, used only for benchmarking/accuracy comparison."""
    return combinations(range(len(feats)), 2)
