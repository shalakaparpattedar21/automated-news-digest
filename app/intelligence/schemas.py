"""Strict Pydantic v2 schemas.

Two layers, deliberately separate:
  * LLM-facing models (`Extraction` union): exactly what the model is asked to return. extra="forbid", so an
    unexpected key is a validation failure rather than silently ignored.
  * Pipeline output models (`ExtractedStory` and friends): what Day 3 consumes. They carry the grounding
    report, ranking breakdown and provenance that the LLM never produces.

Optional values that the model could not find may arrive as null, "", "N/A", "unknown" ...: all normalize to None
(a missing value), never to a guess. Required identity fields (company / person) must be real strings.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter

Category = Literal["fundraising", "talent_move", "startup_hiring", "company_spotlight"]
Relevance = Literal["high", "medium", "low", "none"]
CheckStatus = Literal["supported", "partial", "ambiguous", "unsupported", "missing"]

CATEGORY_FIELDS: dict[str, tuple[str, ...]] = {
    "fundraising": ("company", "round", "amount", "investors", "summary"),
    "talent_move": ("person", "previous_role", "new_role", "summary"),
    "startup_hiring": ("company", "stage", "notable_roles", "apply_or_source_url"),
    "company_spotlight": ("company", "what_they_do", "why_it_matters"),
}
CATEGORY_LABELS = {
    "fundraising": "Fundraising",
    "talent_move": "Talent / Leadership Moves",
    "startup_hiring": "Startups Hiring",
    "company_spotlight": "Company Spotlight",
}
RELEVANCE_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}

NULL_STRINGS = frozenset({"", "n/a", "na", "none", "null", "unknown", "not specified", "not mentioned", "not stated",
                          "not disclosed", "undisclosed", "unspecified", "-"})


def _opt_str(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, str):
        s = " ".join(v.split())
        return None if s.casefold() in NULL_STRINGS else s
    return v  # non-strings fall through so pydantic reports the type error


def _str_list(v: Any) -> Any:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return v
    out: list[str] = []
    seen: set[str] = set()
    for item in v:
        s = _opt_str(item)
        if s is None:
            continue
        if not isinstance(s, str):
            return v
        if s.casefold() not in seen:
            seen.add(s.casefold())
            out.append(s)
    return out


OptStr = Annotated[str | None, BeforeValidator(_opt_str)]
ReqStr = Annotated[str, BeforeValidator(_opt_str), Field(min_length=1)]
StrList = Annotated[list[str], BeforeValidator(_str_list), Field(max_length=25)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- LLM-facing schemas
class EvidenceItem(StrictModel):
    field: str = Field(min_length=1)  # which extracted field this quote supports
    quote: str = Field(min_length=1, max_length=800)  # verbatim text from the article
    source_url: str = Field(min_length=1)  # exact URL of the article containing the quote


class _ExtractionBase(StrictModel):
    relevance: Relevance
    relevance_reason: OptStr = None
    headline: OptStr = None
    source_urls: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    uncertain_claims: StrList = Field(default_factory=list)


class FundraisingExtraction(_ExtractionBase):
    category: Literal["fundraising"]
    company: ReqStr
    round: OptStr = None
    amount: OptStr = None  # kept as written ("$12M"); parsed and checked by the grounding layer
    investors: StrList = Field(default_factory=list)
    summary: OptStr = None


class TalentMoveExtraction(_ExtractionBase):
    category: Literal["talent_move"]
    person: ReqStr
    previous_role: OptStr = None
    new_role: OptStr = None
    summary: OptStr = None


class StartupHiringExtraction(_ExtractionBase):
    category: Literal["startup_hiring"]
    company: ReqStr
    stage: OptStr = None
    notable_roles: StrList = Field(default_factory=list)
    apply_or_source_url: OptStr = None


class CompanySpotlightExtraction(_ExtractionBase):
    category: Literal["company_spotlight"]
    company: ReqStr
    what_they_do: OptStr = None
    why_it_matters: OptStr = None


class OffTopicExtraction(_ExtractionBase):
    category: Literal["off_topic"]


Extraction = Annotated[
    Union[FundraisingExtraction, TalentMoveExtraction, StartupHiringExtraction, CompanySpotlightExtraction, OffTopicExtraction],
    Field(discriminator="category"),
]
ExtractionAdapter: TypeAdapter = TypeAdapter(Extraction)


# --------------------------------------------------------------------------- internal / output models
@dataclass(frozen=True)
class SourceDoc:
    """Exactly the text that was sent to the LLM for one article (title + possibly truncated body)."""
    article_id: str
    url: str
    source_name: str
    text: str


class IncludedArticle(BaseModel):
    article_id: str
    url: str
    chars_available: int
    chars_sent: int
    truncated: bool


class OmittedArticle(BaseModel):
    article_id: str
    url: str
    reason: Literal["empty_text", "max_articles", "syndicated_copy"]


class InputInfo(BaseModel):
    """What the LLM saw. Truncation and omissions are recorded, never silent."""
    included: list[IncludedArticle]
    omitted: list[OmittedArticle]
    chars_available: int
    chars_sent: int
    truncated: bool


class EvidenceSnippet(BaseModel):
    article_id: str
    source_url: str
    snippet: str  # copied from the source text by Python, not written by the LLM
    match_type: str  # exact_phrase | token_coverage | fuzzy | numeric | quote_verified
    origin: Literal["source_text", "llm_quote_verified"] = "source_text"


class FieldCheck(BaseModel):
    field: str
    value: Any = None
    status: CheckStatus
    method: str = ""
    detail: str | None = None
    evidence: list[EvidenceSnippet] = Field(default_factory=list)


class QuoteCheck(BaseModel):
    field: str
    quote_found: bool
    match: str | None = None  # exact | fuzzy
    claimed_url: str
    url_ok: bool
    note: str | None = None


class GroundingReport(BaseModel):
    """Source-text support only. `supported` means the cited articles say it, NOT that it is true."""
    scope: Literal["source_text_support_only"] = "source_text_support_only"
    support_level: Literal["supported", "partial", "unsupported", "not_checked"]
    verification_score: float  # 0..1 weighted share of checked fields that are supported
    checks: list[FieldCheck]
    quote_checks: list[QuoteCheck] = Field(default_factory=list)
    url_notes: list[str] = Field(default_factory=list)
    dropped_values: list[dict] = Field(default_factory=list)  # values removed from `data`, with the reason
    needs_review: bool
    review_reasons: list[str]


class RankComponent(BaseModel):
    name: str
    value: float  # 0..1
    weight: float  # normalized, sums to 1
    contribution: float
    detail: str


class RankingBreakdown(BaseModel):
    score: float  # 0..1
    components: list[RankComponent]
    reference_time: datetime
    date_basis: str
    independent_sources: int
    n_urls: int


class ExtractedStory(BaseModel):
    """One ranked, grounded story. Day 3 groups `stories` by `category`."""
    cluster_id: str
    category: Category
    category_label: str
    headline: str | None  # LLM-written; see `grounding` for whether its names/numbers are supported
    source_title: str  # cluster.canonical_title from Day 1, always available as a fallback headline
    data: dict[str, Any]  # category fields only (see CATEGORY_FIELDS)
    source_urls: list[str]  # URLs the LLM cited AND that exist in the cluster
    cluster_source_urls: list[str]  # every URL Day 1 attached to the cluster
    published_at: datetime | None  # earliest article date in the cluster; None if no article had one
    relevance: Relevance
    relevance_reason: str | None = None
    uncertain_claims: list[str] = Field(default_factory=list)
    needs_review: bool
    review_reasons: list[str]
    grounding: GroundingReport
    input: InputInfo
    ranking: RankingBreakdown | None = None
    rank: int | None = None
    duplicate_cluster_ids: list[str] = Field(default_factory=list)
    llm_model: str | None = None


class StageFailure(BaseModel):
    cluster_id: str
    canonical_title: str | None = None
    stage: str  # input | llm | parse | validation
    code: str  # stable machine-readable reason
    detail: str | None = None
