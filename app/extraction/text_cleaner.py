"""Clean text extraction: trafilatura first, BeautifulSoup fallback, then boilerplate stripping."""
from __future__ import annotations

import html as html_lib
import re
from collections import Counter
from dataclasses import dataclass

import trafilatura
from bs4 import BeautifulSoup

_WS = re.compile(r"[ \t ​ ]+")
_BLANKS = re.compile(r"\n{3,}")

# Whole-line boilerplate (checked per line, case-insensitive).
_BOILERPLATE_LINE = re.compile(
    r"^(?:advertisement|advertise with us|sponsored(?: content)?|related(?: articles| stories| posts| reading)?:?"
    r"|read (?:more|next|also):?.*|share (?:this|on|via) .*|follow us on .*|sign up for .*"
    r"|subscribe (?:to|now|for) .*|get the .*newsletter.*|we use cookies.*|this (?:site|website) uses cookies.*"
    r"|accept (?:all )?cookies|manage cookies|cookie (?:settings|policy|preferences)|privacy policy"
    r"|click here to .*|all rights reserved.*|©.*|image credits?:.*|photo(?: credit)?:.*"
    r"|\d+ ?min(?:ute)?s?\.? read|skip to (?:main )?content|(?:tags?|topics?|filed under|categories):.*"
    r"|comments?|loading\.{0,3}|the post .* appeared first on .*|continue reading.*|leave a (?:reply|comment).*)$",
    re.I,
)

# class/id tokens that mark non-content blocks.
_NOISE_ATTR = re.compile(
    r"(?:^|[-_ ])(?:ad|ads|advert|advertisement|sponsor\w*|cookie\w*|consent|gdpr|newsletter|subscribe\w*|"
    r"promo\w*|popup|modal|sidebar|share\w*|social\w*|related|comments?|breadcrumbs?|banner)(?:$|[-_ ])",
    re.I,
)
_NOISE_TAGS = ("script", "style", "noscript", "template", "iframe", "svg", "canvas", "nav", "header",
               "footer", "aside", "form", "button", "dialog", "figcaption", "select")
_BLOCK_TAGS = ("p", "div", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "section", "article", "table")
_DATE_META = (
    ("property", "article:published_time"), ("name", "article:published_time"), ("property", "og:article:published_time"),
    ("name", "date"), ("name", "pubdate"), ("itemprop", "datePublished"), ("name", "publish-date"),
)


@dataclass(slots=True)
class Extraction:
    title: str | None
    text: str
    published_raw: str | None
    method: str  # trafilatura | bs4_fallback | none


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WS.sub(" ", ln).strip() for ln in text.split("\n")]
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


def drop_boilerplate(text: str) -> str:
    """Remove boilerplate lines and repeated long lines; collapse whitespace."""
    seen: set[str] = set()
    out: list[str] = []
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            out.append("")
            continue
        if _BOILERPLATE_LINE.match(s):
            continue
        if len(s) >= 25:
            key = s.casefold()
            if key in seen:
                continue
            seen.add(key)
        out.append(s)
    return normalize_whitespace("\n".join(out))


def _block_text(soup: BeautifulSoup) -> str:
    """Plain text where only block-level elements / <br> break lines; inline tags (b, a, em) stay inline."""
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for el in soup.find_all(_BLOCK_TAGS):
        el.insert_before("\n")
        el.insert_after("\n")
    return soup.get_text()


def strip_html(fragment: str | None) -> str:
    """HTML fragment (e.g. RSS description) -> clean plain text."""
    if not fragment:
        return ""
    if "<" not in fragment:
        return drop_boilerplate(normalize_whitespace(html_lib.unescape(fragment)))
    soup = BeautifulSoup(fragment, "lxml")
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    return drop_boilerplate(normalize_whitespace(_block_text(soup)))


def _remove_noise(soup: BeautifulSoup) -> None:
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    noisy = soup.find_all(attrs={"class": _NOISE_ATTR}) + soup.find_all(attrs={"id": _NOISE_ATTR})
    for el in noisy:
        if getattr(el, "decomposed", False) or el.name in ("html", "body", "article", "main"):
            continue
        el.decompose()


def _bs4_text(soup: BeautifulSoup) -> str:
    _remove_noise(soup)
    articles = soup.find_all("article")
    root = max(articles, key=lambda a: len(a.get_text())) if articles else (soup.find("main") or soup.body or soup)
    parts: list[str] = []
    for el in root.find_all(["p", "h2", "h3", "li"]):
        if el.name == "li" and el.find("p"):
            continue
        t = " ".join(el.get_text().split())  # inline tags keep their own spacing
        if t:
            parts.append(t)
    text = "\n".join(parts) if parts else _block_text(root)
    return drop_boilerplate(normalize_whitespace(text))


def _bs4_meta(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    title = None
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"].strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()
    elif soup.h1:
        title = soup.h1.get_text(" ", strip=True)
    date = None
    for attr, val in _DATE_META:
        el = soup.find("meta", attrs={attr: val})
        if el and el.get("content"):
            date = el["content"].strip()
            break
    if not date:
        t = soup.find("time", attrs={"datetime": True})
        if t:
            date = t["datetime"].strip()
    return title, date


def extract_article(content: bytes | str, url: str | None = None, min_chars: int = 200) -> Extraction:
    """Extract (title, clean text, raw date string) from an article page. Never raises."""
    title = date = None
    text = ""
    method = "none"
    try:
        doc = trafilatura.bare_extraction(
            content, url=url, include_comments=False, include_tables=False,
            favor_precision=True, with_metadata=True,
            # extensive_search guesses dates from free text (e.g. "(c) 2026" -> 2026-01-01). A wrong date
            # is worse than no date because ranking would trust it, so only explicit metadata/URL dates count.
            date_extraction_params={"extensive_search": False, "original_date": True},
        )
        if doc is not None:
            text = getattr(doc, "text", None) or ""
            title = getattr(doc, "title", None)
            date = getattr(doc, "date", None)
            if text:
                text = drop_boilerplate(normalize_whitespace(text))
                method = "trafilatura"
    except Exception:  # extraction must never crash ingestion
        text = ""

    if len(text) < min_chars or not title or not date:
        try:
            soup = BeautifulSoup(content, "lxml")
            m_title, m_date = _bs4_meta(soup)
            title = title or m_title
            date = date or m_date
            if len(text) < min_chars:
                fb = _bs4_text(soup)
                if len(fb) > len(text):
                    text, method = fb, "bs4_fallback"
        except Exception:
            pass
    if len(text) < min_chars and method == "bs4_fallback" and not text:
        method = "none"
    return Extraction(title=title, text=text, published_raw=date, method=method)


def find_repeated_lines(texts: list[str], min_docs: int) -> set[str]:
    """Lines (>=15 chars) present in >= min_docs different documents: cross-article boilerplate."""
    counter: Counter[str] = Counter()
    for t in texts:
        counter.update({ln.strip().casefold() for ln in t.split("\n") if len(ln.strip()) >= 15})
    return {ln for ln, c in counter.items() if c >= min_docs}


def remove_lines(text: str, lines: set[str]) -> str:
    if not lines:
        return text
    kept = [ln for ln in text.split("\n") if ln.strip().casefold() not in lines]
    return normalize_whitespace("\n".join(kept))
