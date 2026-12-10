"""Text helpers shared by extraction, grounding and ranking (kept dependency-light and deterministic)."""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

from app.deduplication.similarity import STOPWORDS

_WS = re.compile(r"\s+")
_NONWORD = re.compile(r"[^\w]+")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“(\[])|\n+")

STOP = frozenset(STOPWORDS) | frozenset("of at the and for with its their".split())


def normalize_text(s: str) -> str:
    """Casefold, strip accents, replace punctuation by spaces, collapse whitespace."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return _WS.sub(" ", _NONWORD.sub(" ", s)).strip()


def content_tokens(norm: str) -> list[str]:
    return [t for t in norm.split() if len(t) >= 3 and t not in STOP and not any(c.isdigit() for c in t)]


def split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENT_SPLIT.split(text) if p and p.strip()]


def lead_key(text: str, n: int = 500) -> str:
    return normalize_text(text[: n * 2])[:n]


def is_syndicated_copy(a: str, b: str, threshold: float) -> bool:
    """True when two article bodies open with (almost) the same text: a verbatim/lightly edited copy.

    Detects copies only. Two outlets independently rewriting one press release are NOT detected."""
    ka, kb = lead_key(a), lead_key(b)
    if not ka or not kb:
        return False
    return fuzz.ratio(ka, kb) >= threshold
