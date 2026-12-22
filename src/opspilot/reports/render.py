"""Markdown rendering. Every value from telemetry, documents or people is escaped."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from typing import Any

from opspilot.ingestion.sanitize import redact

DISPOSITION_TEXT = {
    "supported_hypothesis": "Supported hypothesis, not independently confirmed causation",
    "multiple_plausible_causes": "More than one cause fits the evidence",
    "insufficient_evidence": "The available evidence cannot identify a cause",
    "conflicting_evidence": "Observations contradict each other and need human review",
    "no_anomaly_observed": "No operational anomaly observed in this scope",
    "investigation_error": "The investigation could not complete a meaningful assessment",
}


def esc(value: Any) -> str:
    text = html.escape(redact(str(value)), quote=False)
    return re.sub(r"([\\`*\[\]()#|~])", r"\\\1", text).replace("\n", " ")


def _cite(ids: Sequence[str]) -> str:
    return " ".join(f"`{i}`" for i in ids) or "none"


def _bullets(rows: Sequence[str], empty: str) -> list[str]:
    return [f"- {r}" for r in rows] or [f"- {empty}"]


def render_markdown(
    p: Mapping[str, Any], reviews: Sequence[Mapping[str, Any]] = (), status: str = "draft"
) -> str:
    inc, iv, run = p["incident"], p["interval"], p["run"]
    out = [
        f"# {esc(inc['incident_id'])}: {esc(inc['title'])}",
        "",
        f"**Report status:** {esc(status)}. **Environment:** {esc(inc['environment'])}. "
        f"**Affected services:** {esc(', '.join(inc['affected_services']))}.",
        "",
        f"Interval {iv['start']} to {iv['end']} (UTC). Evidence cutoff {iv['as_of']}. "
        f"Reference window {iv['baseline_start']} to {iv['baseline_end']}.",
        "",
        "No system changes were executed. This report is decision support for an engineer.",
        "",
        "## Disposition",
        "",
        f"**{p['disposition']}**: {DISPOSITION_TEXT[p['disposition']]}.",
        "",
        "## Impact",
        "",
        *_bullets([f"{esc(x['statement'])}, {x['sample_count']} samples `{x['evidence_id']}`" for x in p["impact"]], "No impact measurement is available."),
        "",
        "## Data quality",
        "",
        *_bullets([f"{esc(x['statement'])} `{x['evidence_id']}`" for x in p["data_quality"]], "Not assessed."),
        "",
        "## Timeline",
        "",
        *_bullets([f"{x['time']} {esc(x['text'])} `{x['evidence_id']}`" for x in p["timeline"]], "No timed observations."),
        "",
        "## Hypotheses",
        "",
    ]  # fmt: skip
    for n, h in enumerate(p["hypotheses"], 1):
        edited = " (edited by reviewer)" if h.get("human_edited") else ""
        out += [
            f"### {n}. {esc(h['cause_id'])} in {esc(h['affected_component'])}{edited}",
            "",
            f"{esc(h['description'])} Verdict: **{h['verdict']}**, evidence strength: {h['strength']}, "
            f"proposed by: {h['origin']}.",
            "",
            ("Model explanation, not verified: " if h.get("model_text") else "")
            + esc(h["reasoning_summary"]),
            "",
            f"- Supporting: {_cite(h['supporting_evidence_ids'])}",
            f"- Contradicting: {_cite(h['counterevidence_ids'])}",
            f"- Guidance: {_cite(h['guidance_ids'])}",
            "",
        ]
    if not p["hypotheses"]:
        out += ["No candidate cause met the evidence policy.", ""]
    out += [
        f"Alternatives not excluded: {esc(', '.join(p['alternatives']) or 'none')}.",
        "",
        "## Missing observations",
        "",
        *_bullets([esc(x) for x in p["missing_information"]], "None recorded."),
        "",
        "## Next checks",
        "",
        *_bullets([esc(x["text"]) for x in p["next_checks"]], "None."),
        "",
        "## Evidence",
        "",
        *[f"- `{e['evidence_id']}` ({e['status']}) {esc(e['statement'])}" for e in p["evidence"]],
        "",
        "## Limitations and warnings",
        "",
        *_bullets([esc(x) for x in [*p["warnings"], *p["limitations"]]], "None."),
        "",
        "## Run details",
        "",
        *[f"- {esc(k)}: {esc(v)}" for k, v in run.items() if v is not None],
        "",
        "## Review",
        "",
        *_bullets(
            [f"{esc(r['at'])} {esc(r['reviewer'])}: **{esc(r['decision'])}** {esc(r['note'])}" for r in reviews],
            "Awaiting review by an engineer. Approval covers this report only, never a production change.",
        ),
        "",
    ]  # fmt: skip
    return "\n".join(out)
