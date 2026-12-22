"""Markdown documents with validated front matter."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError, model_validator

from opspilot.ingestion.sanitize import redact
from opspilot.schemas.common import OpaqueId, ServiceName, StrictModel, UtcDatetime

MAX_DOCUMENT_CHARS = 100_000


class DocumentError(ValueError):
    pass


class DocMeta(StrictModel):
    doc_id: OpaqueId
    revision: int = Field(ge=1)
    status: Literal["draft", "approved", "archived"]
    services: list[ServiceName]
    valid_from: UtcDatetime
    valid_until: UtcDatetime | None = None
    published_at: UtcDatetime
    owner: str = Field(max_length=128)
    source: str = Field(max_length=200)

    @model_validator(mode="after")
    def _interval(self) -> DocMeta:
        if self.valid_until and self.valid_until <= self.valid_from:
            raise ValueError("valid_until must be after valid_from")
        return self


@dataclass(frozen=True)
class Section:
    path: str
    text: str


@dataclass(frozen=True)
class KnowledgeDocument:
    meta: DocMeta
    title: str
    kind: str
    sections: list[Section]
    checksum: str


def _sections(body: str) -> tuple[str, list[Section]]:
    title, stack, sections = "", [""] * 7, []
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            sections.append(Section(" > ".join(p for p in stack if p), text))
        buffer.clear()

    for line in body.splitlines():
        if match := re.match(r"^(#{1,6})\s+(.*)$", line):
            flush()
            level = len(match[1])
            stack[level:] = [match[2].strip()] + [""] * (6 - level)
            title = title or stack[1]
        else:
            buffer.append(line)
    flush()
    return title, sections


def parse_document(raw: str, name: str, kind: str = "runbook") -> KnowledgeDocument:
    if len(raw) > MAX_DOCUMENT_CHARS:
        raise DocumentError(f"{name}: document too long")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", raw.replace("\r\n", "\n"), re.DOTALL)
    if not match:
        raise DocumentError(f"{name}: missing front matter")
    try:
        meta = DocMeta.model_validate(yaml.safe_load(match[1]))
    except (yaml.YAMLError, ValidationError) as exc:
        raise DocumentError(f"{name}: invalid front matter ({type(exc).__name__})") from None
    title, sections = _sections(redact(match[2]))
    if not title or not sections:
        raise DocumentError(f"{name}: a title and at least one section are required")
    checksum = hashlib.sha256(raw.replace("\r\n", "\n").encode()).hexdigest()
    return KnowledgeDocument(meta, title, kind, sections, checksum)


def load_corpus(*roots: str | Path) -> list[KnowledgeDocument]:
    kinds = {"runbooks": "runbook", "architecture": "architecture", "postmortems": "postmortem"}
    docs, seen = [], set()
    for path in [p for r in roots for p in sorted(Path(r).rglob("*.md"))]:
        doc = parse_document(
            path.read_text(encoding="utf-8"), path.name, kinds.get(path.parent.name, "runbook")
        )
        key = (doc.meta.doc_id, doc.meta.revision)
        if key in seen:
            raise DocumentError(f"{path.name}: duplicate revision {key}")
        seen.add(key)
        docs.append(doc)
    return docs
