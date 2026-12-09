from __future__ import annotations

import pytest

from app.deduplication.similarity import extract_amounts, normalize_title
from app.deduplication.url_normalizer import InvalidURLError, normalize_url, safe_normalize
from app.extraction.text_cleaner import (
    drop_boilerplate, extract_article, find_repeated_lines, normalize_whitespace, remove_lines, strip_html,
)
from app.ingestion.normalizer import RecordError, build_article, clean_title, ensure_utc, parse_date_string
from datetime import datetime, timedelta, timezone


# ------------------------------------------------------------------ URLs
def test_tracking_params_removed_meaningful_kept():
    u = "https://example.com/a?utm_source=x&utm_medium=y&utm_campaign=z&fbclid=1&gclid=2&id=42&page=2"
    assert normalize_url(u) == "https://example.com/a?id=42&page=2"


def test_query_param_order_is_canonical():
    assert normalize_url("https://e.com/a?b=2&a=1") == normalize_url("https://e.com/a?a=1&b=2")


def test_fragment_trailing_slash_host_case_default_port():
    assert normalize_url("HTTPS://Example.COM:443/Path/To/?x=1#section") == "https://example.com/Path/To?x=1"
    assert normalize_url("https://example.com/") == "https://example.com/"  # root keeps slash
    assert normalize_url("https://example.com") == "https://example.com/"


def test_path_case_is_preserved():
    assert normalize_url("https://e.com/ABC") != normalize_url("https://e.com/abc")


def test_http_upgrade_and_www_only_when_safe():
    assert normalize_url("http://www.e.com/a") == "https://e.com/a"
    assert normalize_url("http://e.com:8080/a") == "http://e.com:8080/a"  # explicit port: different service, keep


def test_blank_param_values_preserved_and_idempotent():
    u = "https://e.com/a?id=&utm_source=q&z=1"
    n = normalize_url(u)
    assert n == "https://e.com/a?id=&z=1"
    assert normalize_url(n) == n


def test_utm_prefix_case_insensitive():
    assert normalize_url("https://e.com/a?UTM_Source=x&UTM_Term=y") == "https://e.com/a"


@pytest.mark.parametrize("bad", ["", "   ", "not a url", "ftp://e.com/a", "javascript:alert(1)", "http://", "//e.com/a",
                                 "https://localhost/a", "https://e.com:99999/a", "mailto:a@b.com", None, 123])
def test_invalid_urls_rejected(bad):
    with pytest.raises(InvalidURLError):
        normalize_url(bad)
    assert safe_normalize(bad) is None


def test_idn_host_is_punycoded():
    assert normalize_url("https://bücher.example/a") == "https://xn--bcher-kva.example/a"


# ------------------------------------------------------------------ titles
def test_normalize_title_strips_source_suffix_and_labels():
    assert normalize_title("Exclusive: Acme Raises $12M Series A | TechCrunch", "TechCrunch") == "acme raises 12m series a"
    assert normalize_title("Café Owner's Big Win - Beta News", "Beta News") == "cafe owner big win"
    # a dash inside a real headline is NOT stripped when the tail isn't the source name
    assert "approach" in normalize_title("Acme - A new approach to logistics", "TechCrunch")


def test_extract_amounts():
    assert extract_amounts("Acme raises $12M") == extract_amounts("Acme raises $12 million") == {12_000_000.0}
    assert extract_amounts("Zed raises $1.5B") == {1_500_000_000.0}
    assert extract_amounts("Q raises ₹100 crore") == {1_000_000_000.0}
    assert extract_amounts("Acme hires 12 engineers") == frozenset()


# ------------------------------------------------------------------ record normalization
def test_build_article_rejects_bad_records():
    ok = dict(published_at=None, source_name="S", clean_text="t", text_source="full_article")
    with pytest.raises(RecordError) as e:
        build_article(title="T", url="nope", **ok)
    assert e.value.reason == "invalid_url"
    with pytest.raises(RecordError) as e:
        build_article(title="  ", url="https://e.com/a", **ok)
    assert e.value.reason == "missing_title"
    with pytest.raises(RecordError) as e:
        build_article(title="T", url=None, **ok)
    assert e.value.reason == "missing_url"


def test_build_article_normalizes_and_flags_empty_text():
    a = build_article(title="<b>Hello &amp; welcome</b>", url="/p/1?utm_source=x#frag", base_url="https://E.com/",
                      published_at=datetime(2026, 12, 1, 10), source_name="S", clean_text="", text_source="full_article")
    assert a.title == "Hello & welcome"
    assert a.url == "https://E.com/p/1?utm_source=x"  # original (fragment dropped) kept for linking
    assert a.normalized_url == "https://e.com/p/1"
    assert a.text_source == "none"  # empty text can never claim to be full text
    assert a.published_at.tzinfo is not None
    assert len(a.article_id) == 12


def test_future_dates_rejected_naive_assumed_utc():
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    assert ensure_utc(now + timedelta(days=30), now) is None
    assert ensure_utc(datetime(2026, 12, 1), now).tzinfo == timezone.utc
    assert ensure_utc(None) is None


def test_parse_date_string_variants():
    assert parse_date_string("2026-12-01T10:00:00Z").hour == 10
    assert parse_date_string("2026-12-01").day == 1
    assert parse_date_string("Tue, 08 Dec 2026 14:00:00 +0000").day == 8
    assert parse_date_string("garbage") is None and parse_date_string(None) is None


def test_clean_title():
    assert clean_title("  A\n  B  ") == "A B" and clean_title(None) == ""


# ------------------------------------------------------------------ text cleaning
def test_whitespace_and_boilerplate():
    raw = "Para one.\n\n\n\n  Para   two here.  \nAdvertisement\nSign up for our newsletter today\n© 2026 Foo\nReal line that is long enough to be deduped.\nReal line that is long enough to be deduped."
    out = drop_boilerplate(normalize_whitespace(raw))
    assert out == "Para one.\n\nPara two here.\nReal line that is long enough to be deduped."


def test_strip_html_fragment():
    assert strip_html("<p>Hello&nbsp;<b>world</b></p><script>x()</script><p>Bye</p>") == "Hello world\n\nBye"
    assert strip_html(None) == "" and strip_html("plain &amp; simple") == "plain & simple"


def test_bs4_fallback_when_trafilatura_gets_nothing():
    html = "<html><head><title>Short story</title></head><body><nav>Menu</nav><article><p>Tiny but real article text here.</p></article></body></html>"
    ex = extract_article(html, "https://e.com/x", min_chars=20)
    assert ex.text == "Tiny but real article text here." and ex.title == "Short story"
    assert ex.method in ("bs4_fallback", "trafilatura")


def test_extraction_never_raises_on_garbage():
    for junk in (b"", b"\x00\xff\xfe", "<<<>>>", "<html>"):
        ex = extract_article(junk, "https://e.com/x")
        assert ex.text == "" or isinstance(ex.text, str)


def test_cross_article_repeated_boilerplate():
    docs = [f"Unique body number {i} with distinct words.\nFollow the daily briefing on our podcast network." for i in range(4)]
    rep = find_repeated_lines(docs, min_docs=3)
    assert rep == {"follow the daily briefing on our podcast network."}
    assert remove_lines(docs[0], rep) == "Unique body number 0 with distinct words."
