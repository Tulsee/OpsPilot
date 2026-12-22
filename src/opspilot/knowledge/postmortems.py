"""Turns an approved report into a sanitized, versioned knowledge document.

An engineer edits the text before it is published. Nothing is published automatically.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from opspilot.ingestion.sanitize import redact
from opspilot.knowledge.documents import KnowledgeDocument, parse_document
from opspilot.timeutil import iso

FOLDER = "postmortems"
# incident, run, investigation, report and evidence identifiers point back to one event
_IDENTIFIERS = re.compile(
    r"\s*[\[(](?:[ED]\d{2,3}(?:,\s*)?)+[\])]|\b(?:INC-\d+|(?:run|inv|rep|live)-[\w-]+|[ED]\d{2,3})\b"
)


def sanitize(text: str) -> str:
    return _IDENTIFIERS.sub("", redact(text))


def draft(payload: dict[str, Any], causes: dict[str, str], confirmed: list[str]) -> str:
    """Suggested text built from verified findings. Model prose is left out."""
    found = [h for h in payload["hypotheses"] if h["verdict"] in ("supported", "secondary")]
    lines = ["## Symptoms", ""]
    lines += [f"- {x['statement']}" for x in payload["impact"]] or ["- Describe what was observed."]
    lines += ["", "## Assessment", ""]
    for h in found:
        state = (
            "confirmed by an engineer"
            if h["cause_id"] in confirmed
            else "supported by the evidence, not independently confirmed"
        )
        lines.append(f"- {causes.get(h['cause_id'], h['cause_id'])} ({h['affected_component']}): {state}.")  # fmt: skip
        if not h.get("model_text") and h["reasoning_summary"]:
            lines.append(f"  Observed: {h['reasoning_summary']}")
    if not found:
        lines.append("- No single cause was supported by the evidence.")
    lines += ["", "## Checks that helped", ""]
    lines += [f"- {x['text']}" for x in payload["next_checks"]] or ["- None recorded."]
    return sanitize("\n".join(lines))


def write(
    folder: Path, doc_id: str, revision: int, title: str, body: str, services: list[str],
    owner: str, source: str, published: datetime,
) -> KnowledgeDocument:  # fmt: skip
    """Validate first, then store. Front matter is generated, never taken from the text."""
    title = " ".join(sanitize(title).split()).lstrip("#- ")
    # headings one level down keep the generated title as the document title
    text = re.sub(r"^#(?=\s)", "##", sanitize(body.replace("\r\n", "\n")), flags=re.MULTILINE)
    meta = {
        "doc_id": doc_id, "revision": revision, "status": "approved", "services": services,
        "valid_from": iso(published), "valid_until": None, "published_at": iso(published),
        "owner": owner, "source": source,
    }  # fmt: skip
    raw = f"---\n{yaml.safe_dump(meta, sort_keys=False)}---\n# {title}\n\n{text.strip()}\n"
    document = parse_document(raw, doc_id, "postmortem")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{doc_id}-r{revision}.md").write_text(raw, encoding="utf-8", newline="\n")
    return document
