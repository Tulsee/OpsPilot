"""Redaction at the ingestion boundary. Regexes are a partial defence; allowlists do the rest."""

from __future__ import annotations

import re
from typing import Any

ALLOWED_ATTRIBUTES = {
    "route", "status", "duration_ms", "dependency", "method", "simulated", "link", "interface",
}  # fmt: skip

_KEY_NAMES = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|authorization)"
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]*"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{3,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@"), "[REDACTED_CREDENTIALS]@"),
    (re.compile(r"(?<=[\w/])\?[^\s\"']*=[^\s\"']*"), "?[REDACTED_QUERY]"),
    (
        re.compile(
            rf"(?i)\b({_KEY_NAMES})\b[\"']?\s*[:=]\s*(?!\s*(?:bearer|basic)\b)[\"']?[^\s\"',;]+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!_-)\b\d(?:[ -]?\d){12,18}\b"), "[REDACTED_NUMBER]"),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def filter_attributes(raw: dict[str, Any] | None) -> dict[str, str]:
    return {
        k: redact(str(v))[:256]
        for k, v in (raw or {}).items()
        if k in ALLOWED_ATTRIBUTES and v is not None
    }
