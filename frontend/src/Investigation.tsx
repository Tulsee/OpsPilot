import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, download, newKey, type Evidence, type Finding, type Investigation, type Payload, type ProgressEvent, type Report, type ToolCall } from "./api";
import { EvidencePanel } from "./Evidence";
import { cause, DISPOSITIONS, quantity, SIGNALS, utcTime, words } from "./format";
import { Cite, Loaded, Problem, Status, useApi, When } from "./ui";

const ACTIVE = ["QUEUED", "RUNNING"];
const KEPT = ["supported", "conflicting", "plausible", "secondary", "undetermined"];

function Matrix({ p, services, open }: { p: Payload; services: string[]; open: (id: string) => void }) {
  const rows = Object.keys(SIGNALS).filter((m) => p.matrix[m]);
  if (!rows.length) return <p className="empty">No signal comparison was collected.</p>;
  return (
    <div className="scroll">
      <table className="matrix">
        <thead><tr><th>Signal</th>{services.map((s) => <th key={s}>{s}</th>)}</tr></thead>
        <tbody>
          {rows.map((m) => (
            <tr key={m}>
              <th scope="row">{SIGNALS[m]}</th>
              {services.map((s) => {
                const c = p.matrix[m]?.[s];
                if (!c) return <td key={s} className="cell none"><span>Not checked</span></td>;
                if (c.state === "not_applicable") return <td key={s} className="cell none"><span>Not emitted</span></td>;
                const label = c.state === "abnormal" ? "Abnormal" : c.state === "normal" ? "Normal" : "No data";
                return (
                  <td key={s} className={`cell ${c.state}`}>
                    <button type="button" onClick={() => open(c.evidence_id)} title={`Open ${c.evidence_id}`}>
                      <span className="sr">{c.evidence_id} </span><strong>{quantity(c.value, c.unit)}</strong>
                      <small>{label}{c.baseline !== null && `, was ${quantity(c.baseline, c.unit)}`}</small>
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FindingCard({ f, open }: { f: Finding; open: (id: string) => void }) {
  const by = f.human_edited ? "Edited by a reviewer" : f.origin === "model" ? "Proposed by the local model" : f.origin === "verifier" ? "Added by the evidence rules" : "Proposed by the fixed checks";
  return (
    <article className={`finding ${f.verdict}`}>
      <h3>{cause(f.cause_id)} in {f.affected_component}</h3>
      <p><strong>{words(f.verdict)}</strong>, {f.strength === "none" ? "no supporting evidence" : `${f.strength} evidence`}. {by}.</p>
      <p>{f.model_text && <strong>Model explanation, not verified: </strong>}{f.reasoning_summary}</p>
      <dl className="facts">
        <div><dt>Supports</dt><dd><Cite ids={f.supporting_evidence_ids} onOpen={open} /></dd></div>
        <div><dt>Contradicts</dt><dd><Cite ids={f.counterevidence_ids} onOpen={open} /></dd></div>
        <div><dt>Guidance</dt><dd><Cite ids={f.guidance_ids} onOpen={open} /></dd></div>
      </dl>
    </article>
  );
}

function Review({ r, inv }: { r: Report; inv: Investigation }) {
  const p = r.payload as unknown as Payload;
  const [action, setAction] = useState<"" | "approve" | "reject" | "edit" | "request_more_evidence">("");
  const [note, setNote] = useState("");
  const [missing, setMissing] = useState(false);
  const [cutoff, setCutoff] = useState(new Date(inv.as_of).toISOString().slice(0, 19));
  const editable = p.hypotheses.filter((h) => KEPT.includes(h.verdict));
  const [text, setText] = useState<Record<string, string>>({});
  const [key] = useState(newKey);
  const client = useQueryClient();
  const send = useMutation({
    mutationFn: () => api(`/reports/${r.report_id}/reviews`, {
      method: "POST", key: `${key}-${action}-${note.length}`,
      body: {
        revision: r.revision, decision: action, note,
        ...(action === "edit" && { edits: editable.filter((h) => text[h.cause_id] !== undefined).map((h) => ({ cause_id: h.cause_id, reasoning_summary: text[h.cause_id], supporting_evidence_ids: h.supporting_evidence_ids })) }),
        ...(action === "request_more_evidence" && { as_of: new Date(`${cutoff}Z`).toISOString() }),
      },
    }),
    onSuccess: () => client.invalidateQueries(),
  });
  const CONFIRM = { approve: "Confirm approval", reject: "Confirm rejection", edit: "Save edits and approve", request_more_evidence: "Start follow-up" } as const;
  return (
    <section className="panel review" aria-label="Review">
      <h2>Your review</h2>
      <p className="soft">Approval covers this report only. No system changes were executed, and approving will not execute any.</p>
      <div className="actions">
        {([["approve", "Approve report"], ["edit", "Edit findings"], ["request_more_evidence", "Request more evidence"], ["reject", "Reject report"]] as const).map(([a, label]) => (
          <button key={a} type="button" aria-pressed={action === a} onClick={() => { setAction(a); setMissing(false); }}>{label}</button>
        ))}
      </div>
      {action && (
        <form className="form" onSubmit={(e) => { e.preventDefault(); if (action === "reject" && !note.trim()) return setMissing(true); send.mutate(); }}>
          {action === "edit" && (editable.length ? editable.map((h) => (
            <label key={h.cause_id}>{cause(h.cause_id)}<textarea rows={3} maxLength={600} value={text[h.cause_id] ?? h.reasoning_summary} onChange={(e) => setText({ ...text, [h.cause_id]: e.target.value })} /></label>
          )) : <p>There is no finding to edit.</p>)}
          {action === "request_more_evidence" && <label>New evidence cutoff (UTC)<input type="datetime-local" step={1} min={new Date(inv.as_of).toISOString().slice(0, 19)} value={cutoff} onChange={(e) => setCutoff(e.target.value)} /></label>}
          <label>{action === "reject" ? "Reason" : "Note (optional)"}<textarea rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
          {missing && <p className="notice alarm" role="alert">Write a reason so the next engineer knows what was wrong.</p>}
          {send.error && <Problem error={send.error} />}
          <button className="primary" disabled={send.isPending || (action === "edit" && !Object.keys(text).length)}>{CONFIRM[action]}</button>
        </form>
      )}
    </section>
  );
}

/** Publishing is a separate, edited step. Approval alone never adds knowledge. */
function Postmortem({ reportId }: { reportId: string }) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState<string | null>(null);
  const [body, setBody] = useState<string | null>(null);
  const [key] = useState(newKey);
  const suggestion = useApi<{ title: string; body: string }>(open ? `/reports/${reportId}/postmortem` : null);
  const send = useMutation({ mutationFn: () => api<{ doc_id: string; revision: number }>(`/reports/${reportId}/postmortem`, { method: "POST", key, body: { title: title ?? suggestion.data!.title, body: body ?? suggestion.data!.body } }) });
  if (send.data) return <p className="notice" role="status">Published as {send.data.doc_id}, revision {send.data.revision}. Later investigations can find it once the index is rebuilt, usually within seconds. <Link to="/knowledge">Open knowledge</Link></p>;
  if (!open) return <button onClick={() => setOpen(true)}>Write a postmortem</button>;
  return (
    <section className="panel" aria-label="Postmortem">
      <h2>Postmortem</h2>
      <Loaded query={suggestion}>
        {(s) => (
          <form className="form" onSubmit={(e) => { e.preventDefault(); send.mutate(); }}>
            <p className="soft">Remove names and anything private before publishing. Later investigations can read this text as guidance.</p>
            <label>Title <input required minLength={3} maxLength={150} value={title ?? s.title} onChange={(e) => setTitle(e.target.value)} /></label>
            <label>Text <textarea required rows={14} maxLength={20000} value={body ?? s.body} onChange={(e) => setBody(e.target.value)} /></label>
            {send.error && <Problem error={send.error} />}
            <div className="actions"><button className="primary" disabled={send.isPending}>Publish postmortem</button><button type="button" onClick={() => setOpen(false)}>Cancel</button></div>
          </form>
        )}
      </Loaded>
    </section>
  );
}

function Ledger({ items, open }: { items: Evidence[]; open: (id: string) => void }) {
  const [kind, setKind] = useState("");
  const shown = items.filter((e) => !kind || e.kind === kind);
  return (
    <section>
      <h2>All evidence</h2>
      <label>Type <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All types ({items.length})</option>{[...new Set(items.map((e) => e.kind))].map((k) => <option key={k} value={k}>{words(k)} ({items.filter((e) => e.kind === k).length})</option>)}</select></label>
      <ul className="plain">{shown.map((e) => <li key={e.evidence_id}><Cite ids={[e.evidence_id]} onOpen={open} /> {e.statement}</li>)}</ul>
    </section>
  );
}

function ReportView({ r, inv, open }: { r: Report; inv: Investigation; open: (id: string) => void }) {
  const p = r.payload as unknown as Payload;
  const services = ((inv.scope as { services?: string[] }).services ?? []).slice();
  const kept = p.hypotheses.filter((h) => KEPT.includes(h.verdict));
  const supported = kept.filter((h) => h.verdict === "supported");
  const rejected = p.hypotheses.filter((h) => !KEPT.includes(h.verdict));
  const [head, sub] = DISPOSITIONS[r.disposition] ?? [words(r.disposition), ""];
  return (
    <>
      <section className={`verdict ${r.disposition}`}>
        <h2>{head}</h2>
        {supported.length > 0 && <p className="lead">{supported.map((h) => `${cause(h.cause_id)} in ${h.affected_component}`).join("; ")}</p>}
        <p>{sub}</p>
        <p><Status value={r.status} label={r.origin === "human_edit" && r.status === "approved" ? "Approved with edits" : undefined} /> <span className="soft">No system changes were executed.</span></p>
      </section>
      <section>
        <h2>Where the signals moved</h2>
        <p className="soft">Incident window compared with the reference window before it. Select a value to open its stored observation.</p>
        <Matrix p={p} services={services} open={open} />
      </section>
      <section>
        <h2>Findings</h2>
        {!kept.length && <p className="empty">No candidate cause met the evidence rules.</p>}
        {kept.map((f) => <FindingCard key={f.cause_id} f={f} open={open} />)}
        {rejected.length > 0 && (
          <details><summary>Suggested but not supported ({rejected.length})</summary>
            {rejected.map((f) => <FindingCard key={f.cause_id} f={f} open={open} />)}
          </details>
        )}
        <p><strong>Not excluded:</strong> {p.alternatives.map(cause).join(", ") || "no other catalogued cause"}</p>
      </section>
      <div className="two">
        <section><h2>Missing observations</h2>{p.missing_information.length ? <ul>{p.missing_information.map((x) => <li key={x}>{x}</li>)}</ul> : <p className="soft">None recorded.</p>}</section>
        <section><h2>Next checks</h2>{p.next_checks.length ? <ul>{p.next_checks.map((x) => <li key={x.id}>{x.text}</li>)}</ul> : <p className="soft">None needed.</p>}</section>
      </div>
      <section>
        <h2>Timeline (UTC)</h2>
        <ol className="timeline">{p.timeline.map((t, i) => <li key={i}><time>{utcTime(t.time)}</time><span>{t.text.replaceAll("_", " ")}</span><Cite ids={[t.evidence_id]} onOpen={open} /></li>)}</ol>
      </section>
      {p.guidance.length > 0 && <section><h2>Guidance used</h2><ul className="plain">{p.guidance.map((g) => <li key={g.evidence_id}><Cite ids={[g.evidence_id]} onOpen={open} /> {g.title}, revision {g.revision}</li>)}</ul></section>}
      <section>
        <h2>Limits of this report</h2>
        <ul>{[...p.warnings, ...p.limitations].map((x) => <li key={x}>{x}</li>)}</ul>
      </section>
      {r.reviews.length > 0 && <section><h2>Reviews</h2><ul className="plain">{r.reviews.map((v) => <li key={v.review_id}><strong>{words(v.decision)}</strong> by {v.reviewer}, <When at={v.at} />{v.note && `: ${v.note}`}</li>)}</ul></section>}
      <div className="actions"><button onClick={() => void download(r.report_id, "md")}>Export Markdown</button><button onClick={() => void download(r.report_id, "json")}>Export JSON</button></div>
    </>
  );
}

export function InvestigationPage() {
  const { id } = useParams();
  const base = `/investigations/${id}`;
  const [openId, setOpen] = useState<string | null>(null);
  const [revision, setRevision] = useState<number | null>(null);
  const poll = (q: { state: { data?: Investigation } }) => (!q.state.data || ACTIVE.includes(q.state.data.status) ? 1500 : false);
  const inv = useApi<Investigation>(base, poll as unknown as number);
  const live = inv.data && ACTIVE.includes(inv.data.status) ? 1500 : false;
  const tag = inv.data?.status ?? "";
  const events = useApi<{ items: ProgressEvent[] }>(`${base}/events?view=${tag}`, live);
  const calls = useApi<{ items: ToolCall[] }>(`${base}/tool-calls?view=${tag}`, live);
  const reports = useApi<{ items: Report[] }>(`${base}/reports?view=${tag}`, live);
  const evidence = useApi<{ items: Evidence[] }>(`${base}/evidence?limit=100&view=${tag}`, live);
  const client = useQueryClient();
  const cancel = useMutation({ mutationFn: () => api(`${base}/cancel`, { method: "POST" }), onSettled: () => client.invalidateQueries({ queryKey: [base] }) });
  return (
    <Loaded query={inv}>
      {(v) => {
        const all = reports.data?.items ?? [];
        const report = all.find((r) => r.revision === revision) ?? all[all.length - 1];
        return (
          <div className={openId ? "with-drawer" : ""}>
            <p><Link to={`/incidents/${v.incident_id}`}>Back to {v.incident_id}</Link></p>
            <div className="title"><h1>Investigation of {v.incident_id}</h1><Status value={v.status} /></div>
            <p className="soft">Evidence cutoff <When at={v.as_of} />. {v.mode === "agentic" ? "Follow-up checks chosen by the local model." : "Fixed checks, no model."} {v.parent_id && <Link to={`/investigations/${v.parent_id}`}>Follows an earlier investigation</Link>}</p>
            <div className="split">
              <div>
                {v.status === "FAILED" && <div className="notice alarm" role="alert"><p>The investigation stopped before it could finish ({v.error ?? "unknown reason"}). Collected evidence is kept. Start a new investigation from the incident.</p></div>}
                {v.status === "CANCELLED" && <p className="notice">This investigation was cancelled. Collected evidence is kept.</p>}
                {ACTIVE.includes(v.status) && !report && (
                  <div className="notice" role="status"><p><strong>{v.status === "QUEUED" ? "Waiting for the worker" : words(v.stage)}</strong>. You can leave this page; the work continues.</p>
                    <button disabled={v.cancel_requested || cancel.isPending} onClick={() => cancel.mutate()}>{v.cancel_requested ? "Cancelling after this step" : "Cancel investigation"}</button></div>
                )}
                {all.length > 1 && <label>Report revision <select value={report?.revision} onChange={(e) => setRevision(Number(e.target.value))}>{all.map((r) => <option key={r.revision} value={r.revision}>{r.revision}, {r.origin === "human_edit" ? "edited" : "generated"}</option>)}</select></label>}
                {report && <ReportView key={report.report_id} r={report} inv={v} open={setOpen} />}
                {report?.status === "approved" && <Postmortem key={`p${report.report_id}`} reportId={report.report_id} />}
                {!!evidence.data?.items.length && <Ledger items={evidence.data.items} open={setOpen} />}
              </div>
              <aside>
                {report?.status === "draft" && v.status === "AWAITING_REVIEW" && <Review key={report.report_id} r={report} inv={v} />}
                <section>
                  <h2>Progress</h2>
                  <ol className="steps">{events.data?.items.map((e) => <li key={e.seq}><time>{utcTime(e.at)}</time> {e.message}</li>)}</ol>
                </section>
                <section>
                  <h2>Checks run</h2>
                  <p className="soft">{v.tool_calls_used} of {v.tool_calls_limit} checks, {v.model_calls_used} of {v.model_calls_limit} model calls</p>
                  <ul className="plain">{calls.data?.items.map((c) => <li key={c.seq}><strong>{words(c.tool.replace("get_", ""))}</strong> {String((c.arguments as Record<string, unknown>).service ?? "")}<br /><span className="soft">{c.purpose}{c.status !== "ok" && ` (${words(c.status)})`}</span> <Cite ids={c.evidence_ids.slice(0, 9)} onOpen={setOpen} /></li>)}</ul>
                </section>
              </aside>
            </div>
            {openId && <EvidencePanel id={openId} item={evidence.data?.items.find((e) => e.evidence_id === openId)} close={() => setOpen(null)} />}
          </div>
        );
      }}
    </Loaded>
  );
}
