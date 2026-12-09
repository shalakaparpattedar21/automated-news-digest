"""Deterministic URL normalization used as the identity key for exact deduplication.

Design rule: only apply transformations that, in practice, never change which article a URL points to.
  * scheme/host lowercased; default ports dropped; userinfo dropped
  * http -> https only when no explicit port (http://x:8080 is a different service than https://x:8080)
  * leading "www." dropped (canonical-redirect pair on essentially every news site)
  * fragment dropped; duplicate slashes collapsed; trailing slash dropped (root keeps "/")
  * known tracking params dropped; remaining params sorted; blank values kept (?id= is meaningful)
Meaningful parameters (?id=123, ?p=45, ?page=2) are preserved.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = frozenset(
    {
        "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid", "igshid",
        "mc_cid", "mc_eid", "_hsenc", "_hsmi", "__hssc", "__hstc", "mkt_tok", "vero_id",
        "ref_src", "ref_url", "s_cid", "cmpid", "cid_src", "spm",
    }
)
TRACKING_PREFIXES = ("utm_",)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_MULTI_SLASH = re.compile(r"/{2,}")
_PCT = re.compile(r"%[0-9a-fA-F]{2}")


class InvalidURLError(ValueError):
    pass


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k in TRACKING_PARAMS or k.startswith(TRACKING_PREFIXES)


def normalize_url(url: str, *, upgrade_http: bool = True, strip_www: bool = True) -> str:
    """Return the canonical identity form of `url`, or raise InvalidURLError."""
    if not isinstance(url, str):
        raise InvalidURLError("url must be a string")
    url = url.strip()
    if not url:
        raise InvalidURLError("empty url")
    if any(c.isspace() for c in url):
        raise InvalidURLError("whitespace inside url")
    try:
        parts = urlsplit(url)
        port = parts.port  # validates port range
    except ValueError as exc:
        raise InvalidURLError(f"unparseable url: {exc}") from exc

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidURLError(f"unsupported scheme: {scheme or 'none'}")
    host = parts.hostname
    if not host:
        raise InvalidURLError("missing host")
    try:
        host = host.encode("idna").decode("ascii")  # punycode for IDNs; lowercases
    except UnicodeError as exc:
        raise InvalidURLError("invalid hostname") from exc
    if "." not in host and ":" not in host:
        raise InvalidURLError("hostname without a dot")  # catches 'localhost', 'foo', junk
    if strip_www and host.startswith("www.") and host.count(".") >= 2:
        host = host[4:]
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"

    if port is not None and _DEFAULT_PORTS.get(scheme) == port:
        port = None
    if upgrade_http and scheme == "http" and port is None:
        scheme = "https"
    netloc = host if port is None else f"{host}:{port}"

    path = _MULTI_SLASH.sub("/", parts.path) or "/"
    path = _PCT.sub(lambda m: m.group().upper(), path)
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"

    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking(k)]
    pairs.sort()
    query = urlencode(pairs)

    return urlunsplit((scheme, netloc, path, query, ""))


def safe_normalize(url: str, **kw) -> str | None:
    try:
        return normalize_url(url, **kw)
    except InvalidURLError:
        return None
