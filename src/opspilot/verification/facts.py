"""Statements rendered directly from ledger facts, so measured values cannot be invented."""

from __future__ import annotations

import re
from collections.abc import Iterable

from opspilot.schemas.evidence import EvidenceRecord

_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w]*[A-Za-z_]\w*\d)(?!\w)")


def fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "unavailable"
    if unit == "ratio":
        return f"{value * 100:.1f}%"
    return f"{round(value, 2 if value < 100 else 0):g} {unit}"


def describe(e: EvidenceRecord) -> str:
    f = e.facts
    if e.kind == "metric_comparison":
        if f["state"] == "not_applicable":
            return f"{e.service} does not emit {f['metric']}"
        if f["value"] is None:
            return f"{e.service} {f['metric']} is unavailable ({f.get('reason') or 'no data'})"
        now, base = fmt(f["value"], f["unit"]), fmt(f["baseline"], f["unit"])
        verb = "rose from" if f["state"] == "abnormal" else "was"
        middle = f"{base} to {now}" if f["state"] == "abnormal" else f"{now} (reference {base})"
        partial = f", coverage {f['coverage'] * 100:.0f}%" if e.status == "partial" else ""
        return f"{e.service} {f['metric']} {verb} {middle}{partial}"
    if e.kind == "log_templates":
        rows = [
            f"{t['template']} x{t['count']} (reference x{t['baseline_count']})"
            for t in f["templates"][:3]
        ]
        return f"{e.service} logs: " + ("; ".join(rows) or "no warnings or errors")
    if e.kind == "trace_summary":
        if not f["traces"]:
            return f"no sampled traces for {e.service}"
        op = f["dominant_operation"]
        lead = f"largest growth in {op}" if op else "no stage grew noticeably"
        return f"{len(f['traces'])} slowest traces for {e.service}: {lead}"
    if e.kind == "change_events":
        rows = [f"{c['version']} at {c['event_time'][:19]}Z" for c in f["changes"]]
        return f"changes to {e.service}: " + (", ".join(rows) or "none recorded")
    if e.kind == "data_quality":
        stopped = ", ".join(f["stopped_streams"]) or "none"
        return f"{e.service} metric coverage {f['coverage'] * 100:.0f}%, stopped streams: {stopped}"
    if e.kind == "incident_summary":
        return "alerts: " + (
            ", ".join(f"{a['service']} {a['signal']}" for a in f["alerts"][:6]) or "none"
        )
    if e.kind == "document":
        return f"{f['title']}, revision {f['revision']}, section {f['section'].split(' > ')[-1]}"
    if e.kind == "topology":
        return f"{e.service} depends on {', '.join(f['dependencies']) or 'nothing'}"
    if e.kind == "metric_series":
        return f"{e.service} {f['metric']} series, {len(f['points'])} points, {f['gaps']} gaps"
    return e.kind


def _values(e: EvidenceRecord) -> Iterable[float]:
    f = e.facts
    if e.kind != "document":  # guidance text is not a measurement
        yield from (float(x.replace(",", "")) for x in _NUMBER.findall(describe(e)))
    if e.kind == "metric_comparison":
        for key in ("value", "baseline", "delta", "ratio", "sample_count", "coverage"):
            if (v := f.get(key)) is not None:
                yield float(v)
                if f["unit"] == "ratio" or key == "coverage":
                    yield v * 100
                if f["unit"] == "ms":
                    yield v / 1000
    for t in f.get("templates", []):
        yield from (float(t["count"]), float(t["baseline_count"]))
    for v in (f.get("stage_exclusive_ms") or {}).values():
        yield from (v, v / 1000)
    for v in (f.get("baseline_stage_exclusive_ms") or {}).values():
        yield v


def unverified_numbers(text: str, evidence: Iterable[EvidenceRecord]) -> list[str]:
    """Numbers in free text that match no fact in the cited evidence (2% tolerance)."""
    allowed = [v for e in evidence for v in _values(e)]
    bad = []
    for token in _NUMBER.findall(text):
        x = float(token.replace(",", ""))
        if not any(abs(x - v) <= max(0.02 * abs(v), 0.05) for v in allowed):
            bad.append(token)
    return bad
