"""Scripted offline LLM for demos and tests: replays canned responses per cluster. Not a model; it invents nothing.

Script format (JSON): {"<cluster_id>": [step, step, ...]} where each step is one of
    {"json": {...}}                     reply with this object serialized as JSON
    {"text": "raw text"}                reply with this exact text (use for malformed-output cases)
    {"error": "transient"|"permanent", "code": "llm_http_503"}   raise an LLMError
Steps are consumed per request in order; the last step repeats if the script runs out.
"""
from __future__ import annotations

import json
import re
from typing import Callable

from app.intelligence.llm_client import LLMError


def scripted_handler(script: dict[str, list[dict]]) -> Callable[[str, str], str]:
    position: dict[str, int] = {}

    def handler(system: str, user: str) -> str:
        m = re.search(r"Cluster reference: (\S+)", user)
        cid = m.group(1) if m else ""
        steps = script.get(cid)
        if not steps:
            raise LLMError("mock_no_script", f"no scripted response for cluster {cid or '?'}")
        i = position.get(cid, 0)
        position[cid] = i + 1
        step = steps[min(i, len(steps) - 1)]
        if "error" in step:
            transient = step["error"] == "transient"
            raise LLMError(step.get("code", "llm_http_503" if transient else "llm_http_401"), "scripted error", transient=transient)
        if "json" in step:
            return json.dumps(step["json"])
        return step["text"]

    return handler
