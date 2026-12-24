from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opspilot.api import schemas as x
from opspilot.api.security import authenticate
from opspilot.incidents.manager import ACTIVE
from opspilot.investigation import default_cutoff
from opspilot.knowledge import postmortems
from opspilot.knowledge.documents import DocumentError
from opspilot.operations import require_space
from opspilot.reports.render import render_markdown
from opspilot.reports.review import submit_review
from opspilot.runtime import Runtime
from opspilot.schemas.common import UtcDatetime
from opspilot.schemas.evidence import EvidenceRecord
from opspilot.storage import models as m
from opspilot.storage.db import audit, session_scope
from opspilot.telemetry.repository import SIGNALS, Signal, TelemetryScope
from opspilot.timeutil import from_us, iso, utcnow
from opspilot.tools.ledger import EvidenceLedger
from opspilot.verification.facts import describe

router = APIRouter(
    prefix="/api/v1",
    responses={c: {"model": x.ErrorResponse} for c in (401, 404, 409, 422, 429, 503)},
)
Actor = Annotated[str, Depends(authenticate)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
FINISHED = ("AWAITING_REVIEW", "COMPLETED", "FAILED", "CANCELLED")
STEPS = (15, 30, 60, 120, 300, 600)
MAX_POINTS = 120
MAX_ENDPOINTS = 20
ENDPOINT_WINDOW = timedelta(hours=1)


def get_runtime(request: Request) -> Runtime:
    rt: Runtime = request.app.state.runtime
    return rt


Rt = Annotated[Runtime, Depends(get_runtime)]


def _opt(us: int | None) -> datetime | None:
    return None if us is None else from_us(us)


def _need[T](row: T | None) -> T:
    if row is None:
        raise HTTPException(404, "not found")
    return row


# -- telemetry ---------------------------------------------------------------


def _run(s: Session, run_id: str | None) -> m.IngestionRun | None:
    if run_id:
        return _need(s.get(m.IngestionRun, run_id))
    q = select(m.IngestionRun).where(
        m.IngestionRun.end_us.is_not(None), m.IngestionRun.status != "EXPIRED"
    )
    return s.scalars(q.order_by(m.IngestionRun.created_us.desc()).limit(1)).first()


@router.get("/runs")
def list_runs(rt: Rt, _: Actor, limit: Limit = 50, offset: Offset = 0) -> x.Page[x.RunOut]:
    with session_scope(rt.engine) as s:
        total = s.scalar(select(func.count()).select_from(m.IngestionRun)) or 0
        rows = s.scalars(
            select(m.IngestionRun)
            .order_by(m.IngestionRun.created_us.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    items = [
        x.RunOut(
            run_id=r.run_id, environment=r.environment, source_kind=r.source_kind, status=r.status,
            start=_opt(r.start_us), end=_opt(r.end_us), counts=r.counts,
        )
        for r in rows
    ]  # fmt: skip
    return x.Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/services")
def list_services(rt: Rt, _: Actor, run_id: str | None = None) -> x.ServicesOut:
    with session_scope(rt.engine) as s:
        run = _run(s, run_id)
        rows = s.scalars(select(m.Incident).where(m.Incident.status.in_(ACTIVE))).all()
    active = [i for i in rows if run is None or i.run_id == run.run_id]
    bounds = rt.repo.run_bounds(run.run_id) if run else None
    items = []
    shown = rt.agent_config.overview_signals
    for svc in rt.catalog.services:
        mine = sum(svc.id in i.services for i in active)
        base: dict[str, Any] = {
            "id": svc.id, "owner": svc.owner, "criticality": svc.criticality,
            "dependencies": svc.dependencies, "open_incidents": mine,
        }  # fmt: skip
        if run is None or bounds is None:
            items.append(
                x.ServiceHealth(
                    **base, health="unknown", freshness_seconds=None, coverage=0,
                    missing_streams=svc.expected_metrics,
                    headline=[x.Headline(signal=g, unit=SIGNALS[g].unit, value=None) for g in shown],
                )
            )  # fmt: skip
            continue
        end = bounds[1]
        if rt.live and run.run_id == rt.live.run_id:
            end = max(end, utcnow())  # an unreachable source must not look healthy
        start = max(bounds[0], end - timedelta(seconds=60))
        scope = TelemetryScope(run_id=run.run_id, environment=run.environment, as_of=end)
        q = rt.repo.quality(scope, svc, start, end)
        values = [rt.repo.summary(scope, svc.id, g, start, end) for g in shown]
        stale = bool(q.missing_streams) or q.freshness_seconds is None or q.freshness_seconds > 45
        items.append(
            x.ServiceHealth(
                **base, health="stale" if stale else "incident" if mine else "ok",
                freshness_seconds=q.freshness_seconds, coverage=q.coverage,
                missing_streams=q.missing_streams,
                headline=[x.Headline(signal=v.signal, unit=v.unit, value=v.value) for v in values],
            )
        )  # fmt: skip
    return x.ServicesOut(
        run_id=run.run_id if run else None,
        source_kind=run.source_kind if run else None,
        window_start=max(bounds[0], bounds[1] - timedelta(seconds=60)) if bounds else None,
        window_end=bounds[1] if bounds else None,
        open_incidents=len(active),
        signals=shown,
        items=items,
    )


@router.get("/services/{service_id}/metrics")
def service_metrics(
    rt: Rt, _: Actor, service_id: str, signal: Signal, start: Annotated[UtcDatetime, Query()],
    end: Annotated[UtcDatetime, Query()], run_id: str | None = None,
) -> x.MetricsOut:  # fmt: skip
    if service_id not in rt.catalog.ids:
        raise HTTPException(404, "not found")
    if not timedelta(0) < end - start <= timedelta(hours=6):
        raise HTTPException(422, "interval must be positive and at most six hours")
    with session_scope(rt.engine) as s:
        run = _need(_run(s, run_id))
    bounds = _need(rt.repo.run_bounds(run.run_id))
    span = (end - start).total_seconds()
    step = next((n for n in STEPS if span / n <= MAX_POINTS), STEPS[-1])
    scope = TelemetryScope(run_id=run.run_id, environment=run.environment, as_of=bounds[1])
    points = rt.repo.series(scope, service_id, signal, start, end, step, MAX_POINTS)
    return x.MetricsOut(
        service=service_id, signal=signal, unit=SIGNALS[signal].unit, step_seconds=step,
        run_id=run.run_id,
        points=[
            x.MetricPoint(start=t, value=p.value, status=p.status, sample_count=p.sample_count, coverage=p.coverage)
            for t, p in points
        ],
    )  # fmt: skip


# -- incidents ---------------------------------------------------------------


def _incident(i: m.Incident, latest: m.Investigation | None = None) -> dict[str, Any]:
    return {
        "incident_id": i.incident_id, "title": i.title, "environment": i.environment,
        "run_id": i.run_id, "services": i.services, "severity": i.severity, "status": i.status,
        "origin": i.origin, "start": from_us(i.start_us), "last_seen": from_us(i.last_seen_us),
        "recovered": _opt(i.recovered_us), "version": i.version,
        "latest_investigation": _brief(latest) if latest else None,
    }  # fmt: skip


def _brief(v: m.Investigation) -> dict[str, Any]:
    return {
        "investigation_id": v.investigation_id, "status": v.status, "mode": v.mode,
        "disposition": v.disposition, "as_of": iso(from_us(v.as_of_us)), "parent_id": v.parent_id,
        "created": iso(from_us(v.created_us)),
    }  # fmt: skip


@router.get("/incidents")
def list_incidents(
    rt: Rt, _: Actor, status: Annotated[str | None, Query(max_length=16)] = None,
    severity: Annotated[str | None, Query(max_length=16)] = None,
    service: Annotated[str | None, Query(max_length=64)] = None,
    run_id: Annotated[str | None, Query(max_length=96)] = None,
    limit: Limit = 50, offset: Offset = 0,
) -> x.Page[x.IncidentOut]:  # fmt: skip
    q = select(m.Incident)
    for column, value in ((m.Incident.status, status), (m.Incident.severity, severity), (m.Incident.run_id, run_id)):  # fmt: skip
        if value:
            q = q.where(column == value)
    if service:
        names = func.json_each(m.Incident.services).table_valued("value").alias("names")
        q = q.where(select(1).select_from(names).where(names.c.value == service).exists())
    with session_scope(rt.engine) as s:
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = s.scalars(q.order_by(m.Incident.number.desc()).limit(limit).offset(offset)).all()
        ids = [r.incident_id for r in rows]
        latest = {
            v.incident_id: v
            for v in s.scalars(
                select(m.Investigation)
                .where(m.Investigation.incident_id.in_(ids))
                .order_by(m.Investigation.created_us)
            )
        }
    items = [x.IncidentOut(**_incident(r, latest.get(r.incident_id))) for r in rows]
    return x.Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/incidents", status_code=201)
def create_incident(rt: Rt, actor: Actor, body: x.ManualIncident) -> x.IncidentOut:
    iid = rt.incidents.create_manual(
        rt.catalog.environment, body.run_id, body.services, body.start, body.end, body.title, actor
    )
    return x.IncidentOut(**_incident(rt.incidents.get(iid)))


@router.get("/incidents/{incident_id}")
def incident_detail(rt: Rt, _: Actor, incident_id: str) -> x.IncidentDetail:
    with session_scope(rt.engine) as s:
        inc = _need(s.get(m.Incident, incident_id))
        run = s.get_one(m.IngestionRun, inc.run_id)
        alerts = s.scalars(
            select(m.Alert)
            .join(m.IncidentAlert, m.IncidentAlert.alert_id == m.Alert.alert_id)
            .where(m.IncidentAlert.incident_id == incident_id)
            .order_by(m.Alert.start_us, m.Alert.service)
        ).all()
        runs = s.scalars(
            select(m.Investigation)
            .where(m.Investigation.incident_id == incident_id)
            .order_by(m.Investigation.created_us.desc())
        ).all()
        changes = s.scalars(
            select(m.ChangeEventRow)
            .where(m.ChangeEventRow.run_id == inc.run_id)
            .order_by(m.ChangeEventRow.event_us)
            .limit(20)
        ).all()
    history = rt.incidents.events(incident_id)
    first, last = from_us(run.start_us or inc.start_us), from_us(run.end_us or inc.last_seen_us)
    return x.IncidentDetail(
        **_incident(inc, runs[0] if runs else None),
        impact=inc.impact,
        alerts=[
            {
                "alert_id": a.alert_id, "service": a.service, "signal": a.signal,
                "metric": a.metric, "severity": a.severity, "start": iso(from_us(a.start_us)),
                "end": iso(from_us(a.end_us)), "score": a.score, "threshold": a.threshold,
                "detector": a.detector_version,
            }
            for a in alerts
        ],
        events=[
            {"at": iso(from_us(e.at_us)), "actor": e.actor, "kind": e.kind, "detail": e.detail}
            for e in history
        ],
        investigations=[_brief(v) for v in runs],
        topology={sv.id: sv.dependencies for sv in rt.catalog.services},
        changes=[
            {"service": c.service, "version": c.version, "summary": c.summary, "at": iso(from_us(c.event_us))}
            for c in changes
        ],
        interval={"data_start": first, "data_end": last, "cutoff_max": last},
        default_cutoff=default_cutoff(rt.engine, incident_id),
        confirmed_causes=[
            {**e.detail, "actor": e.actor, "at": iso(from_us(e.at_us))}
            for e in history if e.kind == "cause_confirmed"
        ],
        cause_options=[*rt.policy.causes],
    )  # fmt: skip


@router.get("/incidents/{incident_id}/endpoints")
def incident_endpoints(rt: Rt, _: Actor, incident_id: str) -> x.EndpointsOut:
    """Failing and slow endpoints of the affected services, over at most the last hour."""
    with session_scope(rt.engine) as s:
        inc = _need(s.get(m.Incident, incident_id))
    end = from_us(inc.last_seen_us)
    start = max(from_us(inc.start_us), end - ENDPOINT_WINDOW)
    bounds = rt.repo.run_bounds(inc.run_id)
    as_of = bounds[1] if bounds else end
    scope = TelemetryScope(run_id=inc.run_id, environment=inc.environment, as_of=as_of)
    slow_ms = next((r.absolute for r in rt.detection.rules if r.feature == "p95_ms"), None)
    found = [(sv, e) for sv in inc.services for e in rt.repo.endpoints(scope, sv, start, end)]
    bad = [
        x.EndpointOut(
            service=sv, route=e.route, requests=e.requests, errors=e.errors,
            error_rate=round(e.errors / max(1, e.requests), 4), p95_ms=e.p95_ms,
        )
        for sv, e in found
        if e.errors > 0 or (slow_ms is not None and (e.p95_ms or 0) > slow_ms)
    ]  # fmt: skip
    bad.sort(key=lambda e: (-e.errors, -(e.p95_ms or 0), e.service, e.route))
    return x.EndpointsOut(
        start=start, end=end, slow_ms=slow_ms, measured=len(found),
        hidden=max(0, len(bad) - MAX_ENDPOINTS), items=bad[:MAX_ENDPOINTS],
    )  # fmt: skip


@router.post("/incidents/{incident_id}/acknowledge")
def acknowledge(rt: Rt, actor: Actor, incident_id: str, body: x.VersionedAction) -> x.IncidentOut:
    rt.incidents.acknowledge(incident_id, actor, body.version)
    return x.IncidentOut(**_incident(rt.incidents.get(incident_id)))


@router.post("/incidents/{incident_id}/resolve")
def resolve(rt: Rt, actor: Actor, incident_id: str, body: x.Resolution) -> x.IncidentOut:
    rt.incidents.resolve(incident_id, actor, body.version, body.note)
    return x.IncidentOut(**_incident(rt.incidents.get(incident_id)))


@router.post("/incidents/{incident_id}/split", status_code=201)
def split(rt: Rt, actor: Actor, incident_id: str, body: x.SplitRequest) -> x.IncidentOut:
    """Move alerts that belong to a different problem into their own incident."""
    new = rt.incidents.split(incident_id, actor, body.version, body.alert_ids)
    return x.IncidentOut(**_incident(rt.incidents.get(new)))


@router.post("/incidents/{incident_id}/merge")
def merge(rt: Rt, actor: Actor, incident_id: str, body: x.MergeRequest) -> x.IncidentOut:
    rt.incidents.merge(incident_id, actor, body.version, body.other_id, body.other_version)
    return x.IncidentOut(**_incident(rt.incidents.get(incident_id)))


@router.post("/incidents/{incident_id}/confirm-cause")
def confirm_cause(
    rt: Rt, actor: Actor, incident_id: str, body: x.CauseConfirmation
) -> x.IncidentOut:
    """Record a cause that an engineer established independently of the report."""
    if body.cause_id not in rt.policy.causes:
        raise HTTPException(422, "unknown cause")
    rt.incidents.confirm_cause(
        incident_id, actor, body.version, body.cause_id, body.service, body.basis
    )
    return x.IncidentOut(**_incident(rt.incidents.get(incident_id)))


# -- investigations ----------------------------------------------------------


@router.post("/incidents/{incident_id}/investigations", status_code=202)
def start_investigation(
    rt: Rt, actor: Actor, incident_id: str, body: x.InvestigationRequest, key: Key
) -> x.InvestigationAccepted:
    with session_scope(rt.engine) as s:
        _need(s.get(m.Incident, incident_id))
    require_space(rt.settings.checkpoint_db.parent)
    as_of = body.as_of or default_cutoff(rt.engine, incident_id)
    accepted = rt.queue.request_investigation(incident_id, as_of, body.mode, actor, key)
    with session_scope(rt.engine) as s:
        status = s.get_one(m.Investigation, accepted.investigation_id).status
    return x.InvestigationAccepted(
        investigation_id=accepted.investigation_id, incident_id=incident_id, status=status,
        status_url=f"/api/v1/investigations/{accepted.investigation_id}",
    )  # fmt: skip


@router.get("/investigations/{investigation_id}")
def investigation(rt: Rt, _: Actor, investigation_id: str) -> x.InvestigationOut:
    with session_scope(rt.engine) as s:
        v = _need(s.get(m.Investigation, investigation_id))
        draft = s.scalar(
            select(m.Report.report_id)
            .where(m.Report.investigation_id == investigation_id)
            .order_by(m.Report.revision.desc())
            .limit(1)
        )
    return x.InvestigationOut(
        investigation_id=v.investigation_id, incident_id=v.incident_id, parent_id=v.parent_id,
        mode=v.mode, as_of=from_us(v.as_of_us), status=v.status, stage=v.stage,
        disposition=v.disposition, tool_calls_used=v.tool_calls_used,
        tool_calls_limit=rt.settings.max_tool_calls, model_calls_used=v.llm_calls_used,
        model_calls_limit=rt.settings.max_llm_calls, compute_ms=v.compute_ms,
        cancel_requested=v.cancel_requested, draft_report_id=draft, warnings=v.warnings,
        error=v.error, scope=v.scope, created=from_us(v.created_us), finished=_opt(v.finished_us),
    )  # fmt: skip


def _events(rt: Runtime, investigation_id: str, after: int, limit: int) -> list[x.EventOut]:
    with session_scope(rt.engine) as s:
        _need(s.get(m.Investigation, investigation_id))
        rows = s.scalars(
            select(m.InvestigationEvent)
            .where(
                m.InvestigationEvent.investigation_id == investigation_id,
                m.InvestigationEvent.seq > after,
            )
            .order_by(m.InvestigationEvent.seq)
            .limit(limit)
        ).all()
    return [
        x.EventOut(seq=e.seq, at=from_us(e.at_us), stage=e.stage, message=e.message) for e in rows
    ]


@router.get("/investigations/{investigation_id}/events", response_model=x.EventsOut)
def investigation_events(
    rt: Rt, request: Request, _: Actor, investigation_id: str, after: Offset = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> Any:  # fmt: skip
    """Event history as JSON, or as a server-sent stream when the client asks for one."""
    if "text/event-stream" not in request.headers.get("accept", ""):
        return x.EventsOut(items=_events(rt, investigation_id, after, limit))
    if last_event_id and last_event_id.isdigit():
        after = int(last_event_id)
    _events(rt, investigation_id, after, 1)  # 404 before the stream starts

    async def stream(seen: int) -> AsyncIterator[str]:
        for _tick in range(600):
            with session_scope(rt.engine) as s:
                done = s.get_one(m.Investigation, investigation_id).status in FINISHED
            for e in _events(rt, investigation_id, seen, 200):
                seen = e.seq
                yield f"id: {e.seq}\nevent: progress\ndata: {e.model_dump_json()}\n\n"
            if done or await request.is_disconnected():
                return
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(after), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )


@router.post("/investigations/{investigation_id}/cancel", status_code=202)
def cancel(rt: Rt, actor: Actor, investigation_id: str) -> x.InvestigationOut:
    rt.queue.cancel(investigation_id, actor)
    return investigation(rt, actor, investigation_id)


def _evidence(e: EvidenceRecord) -> x.EvidenceOut:
    return x.EvidenceOut(
        **e.model_dump(include=set(x.EvidenceOut.model_fields) - {"statement"}),
        statement=describe(e),
    )


@router.get("/investigations/{investigation_id}/evidence")
def evidence(
    rt: Rt, _: Actor, investigation_id: str, limit: Limit = 50, offset: Offset = 0
) -> x.Page[x.EvidenceOut]:
    with session_scope(rt.engine) as s:
        _need(s.get(m.Investigation, investigation_id))
    rows = EvidenceLedger(rt.engine, investigation_id).all()
    page = [_evidence(e) for e in rows[offset : offset + limit]]
    return x.Page(items=page, total=len(rows), limit=limit, offset=offset)


@router.get("/investigations/{investigation_id}/evidence/{evidence_id}")
def evidence_item(rt: Rt, _: Actor, investigation_id: str, evidence_id: str) -> x.EvidenceOut:
    rows = EvidenceLedger(rt.engine, investigation_id).all()
    return _evidence(_need(next((e for e in rows if e.evidence_id == evidence_id), None)))


@router.get("/investigations/{investigation_id}/tool-calls")
def tool_calls(rt: Rt, _: Actor, investigation_id: str) -> x.ToolCallsOut:
    with session_scope(rt.engine) as s:
        _need(s.get(m.Investigation, investigation_id))
        rows = s.scalars(
            select(m.ToolCall)
            .where(m.ToolCall.investigation_id == investigation_id)
            .order_by(m.ToolCall.seq)
        ).all()
    return x.ToolCallsOut(
        items=[
            x.ToolCallOut(**{k: getattr(r, k) for k in x.ToolCallOut.model_fields}) for r in rows
        ]
    )


# -- reports -----------------------------------------------------------------


def _report(s: Session, r: m.Report) -> x.ReportOut:
    base = r.report_id.rsplit("-v", 1)[0]
    reviews = s.scalars(
        select(m.Review)
        .where(m.Review.report_id.startswith(f"{base}-v", autoescape=True))
        .order_by(m.Review.created_us)
    ).all()
    return x.ReportOut(
        report_id=r.report_id, investigation_id=r.investigation_id, revision=r.revision,
        disposition=r.disposition, status=r.status, origin=r.origin,
        created=from_us(r.created_us), payload=r.payload,
        reviews=[
            x.ReviewOut(review_id=v.review_id, reviewer=v.reviewer, decision=v.decision, note=v.note, at=from_us(v.created_us))
            for v in reviews
        ],
    )  # fmt: skip


@router.get("/investigations/{investigation_id}/reports")
def reports(rt: Rt, _: Actor, investigation_id: str) -> x.ReportsOut:
    with session_scope(rt.engine) as s:
        _need(s.get(m.Investigation, investigation_id))
        rows = s.scalars(
            select(m.Report)
            .where(m.Report.investigation_id == investigation_id)
            .order_by(m.Report.revision)
        ).all()
        return x.ReportsOut(items=[_report(s, r) for r in rows])


@router.post("/reports/{report_id}/reviews", status_code=202)
def review(
    rt: Rt, actor: Actor, report_id: str, body: x.ReviewRequest, key: Key
) -> x.ReviewAccepted:
    """Record a decision about the report. This never changes an operated system."""
    review_id = submit_review(
        rt.engine, rt.queue, report_id, body.revision, actor, body.decision, body.note, key,
        [e.model_dump() for e in body.edits], body.as_of,
    )  # fmt: skip
    with session_scope(rt.engine) as s:
        inv = s.get_one(m.Report, report_id).investigation_id
    return x.ReviewAccepted(
        review_id=review_id, investigation_id=inv, status_url=f"/api/v1/investigations/{inv}"
    )


@router.get("/reports/{report_id}/export", response_model=None)
def export(
    rt: Rt, _: Actor, report_id: str, format: Literal["md", "json"] = "md"
) -> PlainTextResponse:
    with session_scope(rt.engine) as s:
        out = _report(s, _need(s.get(m.Report, report_id)))
    if format == "json":
        text, media = json.dumps(out.model_dump(mode="json"), indent=2), "application/json"
    else:
        notes = [v.model_dump(mode="json") for v in out.reviews]
        text, media = render_markdown(out.payload, notes, out.status), "text/markdown"
    name = f'attachment; filename="{out.report_id}.{format}"'
    return PlainTextResponse(text, media_type=media, headers={"Content-Disposition": name})


def _approved(rt: Runtime, report_id: str) -> tuple[m.Report, m.Incident]:
    with session_scope(rt.engine) as s:
        report = _need(s.get(m.Report, report_id))
        inv = s.get_one(m.Investigation, report.investigation_id)
        if report.status != "approved":
            raise HTTPException(409, "only an approved report can become a postmortem")
        return report, s.get_one(m.Incident, inv.incident_id)


@router.get("/reports/{report_id}/postmortem")
def postmortem_draft(rt: Rt, _: Actor, report_id: str) -> x.PostmortemDraft:
    """Suggested sanitized text. An engineer edits it before anything is published."""
    report, inc = _approved(rt, report_id)
    causes = {k: v.description for k, v in rt.policy.causes.items()}
    events = rt.incidents.events(inc.incident_id)
    confirmed = [e.detail["cause_id"] for e in events if e.kind == "cause_confirmed"]
    return x.PostmortemDraft(
        title=postmortems.sanitize(inc.title), body=postmortems.draft(report.payload, causes, confirmed)
    )  # fmt: skip


@router.post("/reports/{report_id}/postmortem", status_code=202)
def publish_postmortem(
    rt: Rt, actor: Actor, report_id: str, body: x.PostmortemIn, key: Key
) -> x.PostmortemOut:
    """Publish the edited text as a new document revision and rebuild the index."""
    report, inc = _approved(rt, report_id)
    require_space(rt.settings.data_root)
    folder = rt.settings.data_root / postmortems.FOLDER
    base = hashlib.sha256(report.investigation_id.encode()).hexdigest()[:10]
    doc_id = f"postmortem-{base}"
    scoped, request = f"postmortem:{actor}:{key}", [report_id, body.title, body.body]
    with session_scope(rt.engine) as s:
        job = rt.queue.existing(s, scoped, request)
        if job is None:
            revision = len(list(folder.glob(f"{doc_id}-r*.md"))) + 1
            job = rt.queue.enqueue(s, "index", scoped, request, None, {"revision": revision})
            try:
                postmortems.write(
                    folder, doc_id, revision, body.title, body.body, list(inc.services), actor,
                    "approved incident report", utcnow(),
                )  # fmt: skip
            except DocumentError as exc:
                raise HTTPException(422, str(exc)) from None
            audit(s, actor, report_id, "postmortem.publish", document=doc_id, revision=revision)
        return x.PostmortemOut(
            doc_id=doc_id, revision=job.payload["revision"], index_job=job.job_id
        )


# -- knowledge and evaluation ------------------------------------------------


@router.get("/knowledge/documents")
def documents(rt: Rt, _: Actor) -> x.DocumentsOut:
    with session_scope(rt.engine) as s:
        rows = s.scalars(select(m.Document).order_by(m.Document.doc_id, m.Document.revision)).all()
        active = s.scalar(select(m.IndexVersion).where(m.IndexVersion.active))
    return x.DocumentsOut(
        index={
            "version": active.version if active else None,
            "created": iso(from_us(active.created_us)) if active else None,
            "manifest": active.manifest if active else {},
        },
        items=[
            x.DocumentOut(
                doc_id=d.doc_id, revision=d.revision, title=d.title, kind=d.kind, status=d.status,
                services=d.services, owner=d.owner, valid_from=from_us(d.valid_from_us),
                valid_until=_opt(d.valid_until_us), checksum=d.checksum,
            )
            for d in rows
        ],
    )  # fmt: skip


@router.post("/knowledge/index-jobs", status_code=202)
def index_job(rt: Rt, actor: Actor, key: Key) -> x.JobOut:
    scoped = f"index:{actor}:{key}"
    with session_scope(rt.engine) as s:
        job = rt.queue.existing(s, scoped, ["index"]) or rt.queue.enqueue(
            s, "index", scoped, ["index"]
        )
        return x.JobOut(job_id=job.job_id, kind=job.kind, status=job.status, error=job.error)


@router.get("/knowledge/index-jobs/{job_id}")
def index_job_status(rt: Rt, _: Actor, job_id: str) -> x.JobOut:
    with session_scope(rt.engine) as s:
        job = _need(s.get(m.Job, job_id))
        if job.kind != "index":
            raise HTTPException(404, "not found")
        return x.JobOut(job_id=job.job_id, kind=job.kind, status=job.status, error=job.error)


@router.get("/evaluation")
def evaluation(rt: Rt, _: Actor) -> x.EvaluationOut:
    """Published benchmark summary. Absent results are reported, never invented."""
    path = rt.settings.results_file
    if not path.is_file():
        return x.EvaluationOut(available=False, summary=None)
    return x.EvaluationOut(available=True, summary=json.loads(path.read_text(encoding="utf-8")))
