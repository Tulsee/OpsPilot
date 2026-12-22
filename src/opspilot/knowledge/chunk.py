"""Heading-aware chunks with content-derived identifiers."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass

from opspilot.knowledge.documents import KnowledgeDocument

NAMESPACE = uuid.UUID("6f1d8f5e-6d0b-4f0e-9a55-0b5a1c0d7e11")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    revision: int
    section: str
    text: str
    content_hash: str


def estimate_tokens(text: str) -> int:
    """Conservative word-piece estimate; the embedder separately refuses truncation."""
    return sum(1 + len(w) // 6 for w in re.findall(r"\w+|[^\w\s]", text))


def _split(text: str, limit: int, overlap: int) -> list[str]:
    if estimate_tokens(text) <= limit:
        return [text]
    parts: list[str] = []
    current: list[str] = []
    for unit in re.split(r"(?<=[.!?])\s+|\n{2,}", text):
        if current and estimate_tokens(" ".join([*current, unit])) > limit:
            parts.append(" ".join(current))
            tail: list[str] = []
            for u in reversed(current):
                if estimate_tokens(" ".join([u, *tail])) > overlap:
                    break
                tail.insert(0, u)
            current = tail
        current.append(unit)
    return [*parts, " ".join(current)]


def chunk_document(doc: KnowledgeDocument, max_tokens: int = 220, overlap: int = 30) -> list[Chunk]:
    out = []
    for section in doc.sections:
        for i, text in enumerate(_split(section.text, max_tokens, overlap)):
            digest = hashlib.sha256(text.encode()).hexdigest()
            key = f"{doc.meta.doc_id}|{doc.meta.revision}|{section.path}|{i}|{digest}"
            out.append(
                Chunk(str(uuid.uuid5(NAMESPACE, key)), doc.meta.doc_id, doc.meta.revision,
                      section.path, text, digest)
            )  # fmt: skip
    return out
