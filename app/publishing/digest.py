"""Day 3: turn a Day 2 result (day2.v1 JSON) into an edition (structured JSON + Markdown).

Pure functions, no I/O, no LLM. Nothing is invented here: every sentence in the output is either a field
extracted by Day 2, a label, or a number counted from the Day 2 result. Values that Day 2's grounding
could not find in the source text are kept in the JSON (with their status) but are NOT shown in the
Markdown body; the Markdown lists them under the review note instead.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SECTION_ORDER = ("fundraising", "talent_move", "startup_hiring", "company_spotlight")
SECTION_LABELS = {
    "fundraising": "Fundraising",
    "talent_move": "Talent / Leadership Moves",
    "startup_hiring": "Startups Hiring",
    "company_spotlight": "Company Spotlight",
}
DAY2_SCHEMA = "day2.v1"
EDITION_SCHEMA = "edition.v1"
SCOPE_NOTE = ("Fields marked as supported were found in the cited article text. That is not independent verification "
              "that the claims are true. Stories flagged 'needs review' should be checked by an editor before use.")


class InvalidDay2Error(ValueError):
    """The input is not a usable Day 2 result."""


# ----------------------------------------------------------------------------- input (Day 2) models
class _D2Story(BaseModel):
    """Only the Day 2 fields the digest depends on. Anything else is ignored, so Day 2 can grow."""
    model_config = ConfigDict(extra="ignore")
    cluster_id: str
    category: Literal["fundraising", "talent_move", "startup_hiring", "company_spotlight"]
    headline: str | None = None
    source_title: str
    data: dict[str, Any]
    source_urls: list[str]
    published_at: str | None = None
    relevance: str
    uncertain_claims: list[str] = Field(default_factory=list)
    needs_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    grounding: dict[str, Any] = Field(default_factory=dict)
    ranking: dict[str, Any] | None = None
    rank: int
    duplicate_cluster_ids: list[str] = Field(default_factory=list)
    cluster_source_urls: list[str] = Field(default_factory=list)


class _D2Result(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schema_version: str
    run: dict[str, Any]
    stories: list[_D2Story]
    filtered_out: list[dict[str, Any]] = Field(default_factory=list)
    duplicates: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    failures: list[dict[str, Any]] = Field(default_factory=list)
    mode: str | None = None  # set by the live/fixture orchestrators, absent in plain Day 2 files
    ingestion: dict[str, Any] | None = None


def parse_day2(data: Any) -> _D2Result:
    if not isinstance(data, dict):
        raise InvalidDay2Error("Day 2 input must be a JSON object")
    if data.get("schema_version") != DAY2_SCHEMA:
        raise InvalidDay2Error(f"unsupported schema_version {data.get('schema_version')!r}; expected {DAY2_SCHEMA!r}")
    try:
        return _D2Result.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first["loc"])
        raise InvalidDay2Error(f"invalid Day 2 output at {loc}: {first['msg']} ({exc.error_count()} problem(s))") from None


# ----------------------------------------------------------------------------- edition (output) models
class LLMStats(BaseModel):
    provider: str | None = None
    model: str | None = None
    requests: int | None = None
    retries: int | None = None
    repair_attempts: int | None = None
    input_tokens: int | None = None  # None = provider reported no usage metadata (never estimated)
    output_tokens: int | None = None
    usage_complete: bool | None = None
    estimated_cost_usd: float | None = None  # None unless usage AND LLM_PRICE_* were available in Day 2


class EditionStats(BaseModel):
    clusters_processed: int | None
    clusters_extracted: int | None
    stories_published: int
    stories_filtered: int
    duplicates_merged: int
    conflicts_flagged: int
    stories_needs_review: int
    extractions_failed: int
    extractions_skipped: int
    inputs_truncated: int | None
    source_urls_in_published_stories: int
    distinct_source_domains: int
    articles_processed: int | None = None  # Day 2 output does not carry the Day 1 article total
    llm: LLMStats


class SourceMetric(BaseModel):
    name: str
    ok: bool
    error: str | None = None
    articles_kept: int = 0
    articles_full_text: int = 0
    article_fetch_failures: int = 0
    duration_s: float | None = None


class IngestionInfo(BaseModel):
    """What was really fetched for a live edition. Every number comes from Day 1 counters, nothing is estimated."""
    run_id: str | None = None
    sources_total: int = 0
    sources_succeeded: int = 0
    sources_failed: int = 0
    articles_fetched: int = 0
    articles_full_text: int = 0
    articles_feed_text_only: int = 0
    articles_without_text: int = 0
    story_clusters: int = 0
    clusters_without_usable_text: int = 0  # never sent to the LLM
    clusters_deferred_by_cap: int = 0  # eligible but beyond LIVE_MAX_CLUSTERS (oldest first)
    clusters_sent_to_llm: int = 0
    sources: list[SourceMetric] = Field(default_factory=list)


class ConflictRef(BaseModel):
    cluster_id: str
    headline: str | None


class EditionStory(BaseModel):
    rank: int  # overall Day 2 rank
    section_rank: int  # position inside the section
    cluster_id: str
    category: str
    headline: str
    headline_from_source_title: bool  # True when the LLM headline was not supported by the text
    data: dict[str, Any]  # every extracted field, exactly as Day 2 produced it
    unverified_fields: list[str]  # grounding status unsupported/ambiguous (hidden from the Markdown body)
    partial_fields: list[str]
    summary: str | None
    source_urls: list[str]  # exact Day 1 URLs
    published_at: str | None
    needs_review: bool
    review_reasons: list[str]
    review_notes: list[str]  # the same reasons in plain English
    uncertain_claims: list[str]
    conflicts_with: list[ConflictRef]
    merged_duplicate_cluster_ids: list[str]
    score: float | None
    support_level: str | None
    verification_score: float | None


class EditionSection(BaseModel):
    category: str
    label: str
    story_count: int
    needs_review_count: int
    stories: list[EditionStory]


class EditionInput(BaseModel):
    day2_schema_version: str
    day2_run_id: str | None
    ingestion_run_id: str | None
    ranking_reference_time: str | None
    source_sha256: str  # hash of the exact Day 2 content this edition was built from


class FailureRef(BaseModel):
    cluster_id: str | None = None
    title: str | None = None
    stage: str | None = None
    code: str | None = None


class FilteredRef(BaseModel):
    cluster_id: str | None = None
    title: str | None = None
    reason: str | None = None


class Edition(BaseModel):
    schema_version: str = EDITION_SCHEMA
    edition_id: str
    generated_at: datetime
    mode: Literal["live", "fixture", "imported"] = "imported"  # live = real fetch + real LLM; fixture = synthetic demo data
    ingestion: IngestionInfo | None = None  # live editions only
    scope_note: str = SCOPE_NOTE
    input: EditionInput
    counts: dict[str, int]  # stories per section
    stats: EditionStats
    sections: list[EditionSection]
    filtered_out: list[FilteredRef]
    duplicates_merged: list[dict[str, Any]]
    failures: list[FailureRef]
    skipped: list[FailureRef]


# ----------------------------------------------------------------------------- helpers
_REASON_TEXT = {
    "llm_flagged_uncertain_claims": "the extraction model flagged claims it was unsure about",
    "identity_not_verified": "the main name could not be confirmed in the article text",
    "no_valid_source_url": "no valid source URL was cited by the model",
    "category_signal_weak": "the article text only weakly signals this category",
    "input_truncated": "only part of the article text was analysed",
    "nothing_verifiable": "nothing in this story could be checked against the text",
}


def _explain(reason: str, headlines: dict[str, str | None], details: dict[str, str | None] | None = None) -> str:
    if reason in _REASON_TEXT:
        return _REASON_TEXT[reason]
    kind, _, arg = reason.partition(":")
    if kind == "field_unsupported":
        return f"{arg}: not found in the source text"
    if kind == "field_partial":
        extra = re.sub(r"[\[\]']", "", (details or {}).get(arg) or "")  # the check detail is a Python list repr; show it as plain text
        return f"{arg}: only partly confirmed by the source text" + (f" ({extra})" if extra else "")
    if kind == "field_ambiguous":
        return f"{arg}: ambiguous in the source text"
    if kind == "evidence_quote_not_found":
        return f"{arg}: the quoted evidence was not found in the article"
    if kind == "evidence_url_mismatch":
        return f"{arg}: evidence cited a different article than it came from"
    if kind == "conflicting_record":
        other = headlines.get(arg)
        return f"conflicts with another story about the same company ({other or arg}); details differ"
    return reason  # unknown code: show it as is rather than hide it


def _details(story: _D2Story) -> dict[str, str | None]:
    return {c.get("field"): c.get("detail") for c in story.grounding.get("checks", []) if isinstance(c, dict)}


def _checks(story: _D2Story) -> dict[str, str]:
    return {c.get("field"): c.get("status") for c in story.grounding.get("checks", []) if isinstance(c, dict)}


def _domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _count(counters: dict, key: str) -> int | None:
    v = counters.get(key)
    return v if isinstance(v, int) else None


def content_hash(day2: Any) -> str:
    return hashlib.sha256(json.dumps(day2, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def new_edition_id(now: datetime) -> str:
    return f"ed_{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}_{uuid.uuid4().hex[:8]}"


# ----------------------------------------------------------------------------- build
def build_edition(day2: dict, *, generated_at: datetime | None = None, edition_id: str | None = None) -> Edition:
    res = parse_day2(day2)
    generated_at = generated_at or datetime.now(timezone.utc)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)

    ordered = sorted(res.stories, key=lambda s: (s.rank, s.cluster_id))
    headlines: dict[str, str | None] = {}
    prepared: dict[str, tuple[str, bool]] = {}
    for st in ordered:
        status = _checks(st)
        use_source = not st.headline or status.get("headline") in ("unsupported", "ambiguous")
        prepared[st.cluster_id] = (st.source_title if use_source else st.headline, use_source)
        headlines[st.cluster_id] = prepared[st.cluster_id][0]

    sections: list[EditionSection] = []
    for cat in SECTION_ORDER:
        stories: list[EditionStory] = []
        for st in (s for s in ordered if s.category == cat):
            status = _checks(st)
            conflicts = [ConflictRef(cluster_id=r.split(":", 1)[1], headline=headlines.get(r.split(":", 1)[1]))
                         for r in st.review_reasons if r.startswith("conflicting_record:")]
            title, from_source = prepared[st.cluster_id]
            unverified = sorted(f for f, v in status.items() if v in ("unsupported", "ambiguous"))
            summary = st.data.get("summary") if "summary" not in unverified else None
            stories.append(EditionStory(
                rank=st.rank, section_rank=len(stories) + 1, cluster_id=st.cluster_id, category=cat, headline=title,
                headline_from_source_title=from_source, data=st.data, unverified_fields=unverified,
                partial_fields=sorted(f for f, v in status.items() if v == "partial"), summary=summary,
                source_urls=st.source_urls, published_at=st.published_at, needs_review=st.needs_review,
                review_reasons=st.review_reasons, review_notes=[_explain(r, headlines, _details(st)) for r in st.review_reasons],
                uncertain_claims=st.uncertain_claims, conflicts_with=conflicts,
                merged_duplicate_cluster_ids=st.duplicate_cluster_ids,
                score=(st.ranking or {}).get("score"), support_level=st.grounding.get("support_level"),
                verification_score=st.grounding.get("verification_score")))
        sections.append(EditionSection(category=cat, label=SECTION_LABELS[cat], story_count=len(stories),
                                       needs_review_count=sum(s.needs_review for s in stories), stories=stories))

    run, counters, llm = res.run, res.run.get("counters", {}), res.run.get("llm", {}) or {}
    urls = [u for s in ordered for u in s.cluster_source_urls or s.source_urls]
    stats = EditionStats(
        clusters_processed=_count(counters, "clusters_total"), clusters_extracted=_count(counters, "clusters_extracted"),
        stories_published=len(ordered), stories_filtered=len(res.filtered_out), duplicates_merged=len(res.duplicates),
        conflicts_flagged=_count(counters, "conflicts_flagged") or 0,
        stories_needs_review=sum(s.needs_review for s in ordered), extractions_failed=len(res.failures),
        extractions_skipped=len(res.skipped), inputs_truncated=_count(counters, "inputs_truncated"),
        source_urls_in_published_stories=len(set(urls)), distinct_source_domains=len({_domain(u) for u in urls}),
        llm=LLMStats(**{k: llm.get(k) for k in LLMStats.model_fields}))

    def fail(d: dict) -> FailureRef:
        return FailureRef(cluster_id=d.get("cluster_id"), title=d.get("canonical_title"), stage=d.get("stage"), code=d.get("code"))

    return Edition(
        edition_id=edition_id or new_edition_id(generated_at), generated_at=generated_at,
        mode=res.mode if res.mode in ("live", "fixture") else "imported",
        ingestion=IngestionInfo.model_validate(res.ingestion) if res.ingestion else None,
        input=EditionInput(day2_schema_version=res.schema_version, day2_run_id=run.get("run_id"),
                           ingestion_run_id=run.get("ingestion_run_id"), ranking_reference_time=run.get("ranking_reference_time"),
                           source_sha256=content_hash(day2)),
        counts={s.category: s.story_count for s in sections}, stats=stats, sections=sections,
        filtered_out=[FilteredRef(cluster_id=d.get("cluster_id"), title=d.get("source_title"), reason=d.get("reason")) for d in res.filtered_out],
        duplicates_merged=res.duplicates, failures=[fail(d) for d in res.failures], skipped=[fail(d) for d in res.skipped])


# ----------------------------------------------------------------------------- markdown
_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>])")


def _t(text: Any) -> str:
    """One-line, markdown-safe text. Collapses whitespace so extracted text cannot break the layout."""
    return _MD_SPECIAL.sub(r"\\\1", re.sub(r"\s+", " ", str(text)).strip())


def _link(url: str, label: str | None = None) -> str:
    return f"[{_t(label or _domain(url) or url)}](<{url}>)"


def _shown(st: EditionStory, field: str) -> Any:
    """A field value is shown in the body only if the grounding did not mark it unsupported/ambiguous."""
    if field in st.unverified_fields:
        return None
    v = st.data.get(field)
    return v if v not in (None, "", []) else None


def _body(st: EditionStory) -> list[str]:
    g = lambda f: _shown(st, f)  # noqa: E731
    lines: list[str] = []
    if st.category == "fundraising":
        bits = [str(x) for x in (g("round"), g("amount")) if x]
        head = f"**{_t(g('company'))}**" if g("company") else ""
        lines.append(" — ".join(x for x in (head, _t(" · ".join(bits)) if bits else "") if x))
        if g("investors"):
            lines.append("Investors" + (" (only partly confirmed)" if "investors" in st.partial_fields else "") + ": " + _t(", ".join(g("investors"))))
    elif st.category == "talent_move":
        move = " → ".join(_t(x) for x in (g("previous_role"), g("new_role")) if x)
        lines.append(" — ".join(x for x in (f"**{_t(g('person'))}**" if g("person") else "", move) if x))
    elif st.category == "startup_hiring":
        head = f"**{_t(g('company'))}**" if g("company") else ""
        lines.append(" — ".join(x for x in (head, _t(g("stage")) if g("stage") else "") if x))
        if g("notable_roles"):
            lines.append("Notable roles" + (" (only partly confirmed)" if "notable_roles" in st.partial_fields else "") + ": " + _t(", ".join(g("notable_roles"))))
        if g("apply_or_source_url"):
            lines.append("Apply / source: " + _link(g("apply_or_source_url")))
    else:
        lines.append(f"**{_t(g('company'))}**" if g("company") else "")
        if g("what_they_do"):
            lines.append("What they do: " + _t(g("what_they_do")))
        if g("why_it_matters"):
            lines.append("Why it matters: " + _t(g("why_it_matters")))
    lines = [x for x in lines if x]
    if g("summary") and st.category in ("fundraising", "talent_move"):
        lines.append(_t(g("summary")))
    return lines


def render_markdown(ed: Edition) -> str:
    s, out = ed.stats, []
    out += [f"# Startup Digest — Edition {ed.edition_id}", "",
            f"*Generated {ed.generated_at.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC · "
            f"{s.stories_published} stories · {s.stories_needs_review} need review · "
            f"{s.distinct_source_domains} source sites*", ""]
    out += ["> " + ed.scope_note, ""]
    if s.stories_published == 0:
        out += ["**No stories were published in this edition.**", ""]
    for sec in ed.sections:
        out += [f"## {sec.label}", ""]
        if not sec.stories:
            out += ["*No stories in this section for this edition.*", ""]
            continue
        for st in sec.stories:
            flag = "  ⚠️ **NEEDS REVIEW**" if st.needs_review else ""
            out += [f"### {st.section_rank}. {_t(st.headline)}{flag}", ""]
            body = _body(st)
            out += [x + "  " for x in body[:-1]] + body[-1:] if body else []
            if body:
                out.append("")
            meta = []
            if st.published_at:
                meta.append(f"Reported {st.published_at[:10]}")
            meta.append("Sources: " + ", ".join(_link(u) for u in st.source_urls))
            out += [" · ".join(meta), ""]
            if st.needs_review:
                out.append("*Review notes:*")
                out += [f"- {_t(n)}" for n in st.review_notes]
                out += [f"- model-flagged uncertain claim: {_t(c)}" for c in st.uncertain_claims]
                hidden = [f"{f} ({_t(st.data.get(f))})" for f in st.unverified_fields if st.data.get(f) not in (None, "", [])]
                if hidden:
                    out.append("- not shown above because the source text does not support them: " + ", ".join(hidden))
                out.append("")
    out += ["---", "", "## Run notes", ""]
    llm = s.llm
    tok = "not reported by the provider" if llm.input_tokens is None else f"{llm.input_tokens} in / {llm.output_tokens} out"
    cost = "not available" if llm.estimated_cost_usd is None else f"${llm.estimated_cost_usd:.4f}"
    out += [f"- Clusters processed: {s.clusters_processed if s.clusters_processed is not None else 'n/a'} · stories published: {s.stories_published} · "
            f"filtered out: {s.stories_filtered} · duplicates merged: {s.duplicates_merged} · conflicts flagged: {s.conflicts_flagged}",
            f"- Extractions failed: {s.extractions_failed} · skipped: {s.extractions_skipped}",
            f"- LLM requests: {llm.requests if llm.requests is not None else 'n/a'} · retries: {llm.retries if llm.retries is not None else 'n/a'} · "
            f"repairs: {llm.repair_attempts if llm.repair_attempts is not None else 'n/a'} · tokens: {tok} · estimated cost: {cost}",
            f"- Built from Day 2 run `{ed.input.day2_run_id}` (content sha256 `{ed.input.source_sha256[:12]}`)", ""]
    return "\n".join(out)
