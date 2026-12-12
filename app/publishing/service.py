"""Day 3: orchestration used by both the CLI and the API (no HTTP types here)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config import Settings
from app.publishing.digest import Edition, InvalidDay2Error, build_edition, render_markdown
from app.publishing.store import EditionStore, StoredEdition


class PublishError(Exception):
    """A failure with a stable code and a suggested HTTP status. Messages never contain secrets or file contents."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Generated:
    edition: Edition
    markdown: str
    stored: StoredEdition | None


def resolve_input_path(raw: str, root: str | Path) -> Path:
    """Resolve a user-supplied path and require it to stay inside `root` (the API has no authentication)."""
    base = Path(root).resolve()
    p = Path(raw)
    p = (p if p.is_absolute() else base / p).resolve()
    try:
        p.relative_to(base)
    except ValueError:
        raise PublishError(400, "path_not_allowed", f"input files must be inside the configured input root ({base.name}/)") from None
    if not p.is_file():
        raise PublishError(404, "input_not_found", f"input file not found: {raw}")
    return p


def load_json_file(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise PublishError(422, "invalid_json_file", f"{path.name} is not readable JSON ({type(exc).__name__})") from None


def generate_from_day2(day2: object, store: EditionStore | None, *, generated_at: datetime | None = None,
                       edition_id: str | None = None, mode: str | None = None) -> Generated:
    """Day 2 dict -> edition JSON + Markdown -> (optionally) SQLite. Refuses to publish an empty edition produced by a failed run.

    `mode` ("fixture" for the synthetic demo) is stamped on the edition; a live run stamps its own mode before calling."""
    if mode and isinstance(day2, dict):
        day2 = {**day2, "mode": mode}
    try:
        ed = build_edition(day2, generated_at=generated_at, edition_id=edition_id)  # type: ignore[arg-type]
    except InvalidDay2Error as exc:
        raise PublishError(422, "invalid_day2_output", str(exc)) from None
    if ed.stats.stories_published == 0 and (ed.stats.extractions_failed or ed.stats.extractions_skipped >= (ed.stats.clusters_processed or 1)):
        raise PublishError(422, "no_publishable_stories",
                           f"Day 2 produced no stories ({ed.stats.extractions_failed} failed, {ed.stats.extractions_skipped} skipped); "
                           "refusing to publish an empty edition that would hide the failure")
    md = render_markdown(ed)
    return Generated(ed, md, store.save(ed, md) if store else None)


async def run_day2(ingestion_file: Path, settings: Settings, *, mock_llm_file: Path | None = None, now: datetime | None = None) -> dict:
    """Run the existing Day 2 pipeline on a Day 1 ingestion JSON and return the day2.v1 dict (same as `cli extract`)."""
    from app.cli import CLIError, load_ingestion_clusters
    from app.intelligence.llm_client import LLMConfig, LLMConfigError, MockLLMClient, build_llm_client
    from app.intelligence.mock_script import scripted_handler
    from app.intelligence.pipeline import result_to_json, run_intelligence

    try:
        clusters, ingestion_run_id = load_ingestion_clusters(str(ingestion_file))
    except CLIError as exc:
        raise PublishError(422, "invalid_ingestion_file", str(exc)) from None
    llm_cfg = None
    if mock_llm_file is not None:
        script = load_json_file(mock_llm_file)
        if not isinstance(script, dict):
            raise PublishError(422, "invalid_mock_script", "mock LLM script must be a JSON object")
        client = MockLLMClient(scripted_handler(script))
    else:
        try:
            llm_cfg = LLMConfig.from_env()
        except LLMConfigError as exc:
            raise PublishError(503, "llm_not_configured", str(exc)) from None
        client = build_llm_client(llm_cfg, settings.llm_timeout)
    try:
        async with client:
            res = await run_intelligence(clusters, settings, client, now=now, ingestion_run_id=ingestion_run_id, llm_config=llm_cfg)
    except ValueError as exc:  # invalid ranking weights etc.
        raise PublishError(500, "pipeline_misconfigured", str(exc)) from None
    return result_to_json(res)
