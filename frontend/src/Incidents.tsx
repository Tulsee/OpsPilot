import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, newKey, type Endpoints, type Incident, type IncidentDetail, type Run, type Services } from "./api";
import { cause, DISPOSITIONS, quantity, SIGNALS, utcTime, words } from "./format";
import { Signals } from "./Signals";
import { Loaded, Problem, Status, useApi, When } from "./ui";

// datetime-local inputs are used as UTC; labels say so.
const toInput = (iso: string) => new Date(iso).toISOString().slice(0, 19);
const fromInput = (v: string) => new Date(`${v}Z`).toISOString();

function ManualForm({ close }: { close: () => void }) {
  const runs = useApi<{ items: Run[] }>("/runs");
  const services = useApi<Services>("/services");
  const go = useNavigate();
  const [runId, setRun] = useState("");
  const [title, setTitle] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const run = runs.data?.items.find((r) => r.run_id === runId) ?? runs.data?.items[0];
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const create = useMutation({
    mutationFn: () => api<Incident>("/incidents", { method: "POST", body: { run_id: run!.run_id, services: picked, title, start: fromInput(start || toInput(run!.start!)), end: fromInput(end || toInput(run!.end!)) } }),
    onSuccess: (i) => go(`/incidents/${i.incident_id}`),
  });
  if (!run?.start || !run.end) return <p className="notice">Ingest a recording before creating an incident.</p>;
  return (
    <form className="panel form" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <h2>Create an incident</h2>
      <label>What was reported <input required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
      <label>Recording <select value={run.run_id} onChange={(e) => { setRun(e.target.value); setStart(""); setEnd(""); }}>{runs.data!.items.map((r) => <option key={r.run_id}>{r.run_id}</option>)}</select></label>
      <fieldset>
        <legend>Affected services</legend>
        {services.data?.items.map((s) => (
          <label key={s.id} className="check"><input type="checkbox" checked={picked.includes(s.id)} onChange={() => setPicked(picked.includes(s.id) ? picked.filter((p) => p !== s.id) : [...picked, s.id])} /> {s.id}</label>
        ))}
      </fieldset>
      <label>Start (UTC) <input type="datetime-local" step={1} value={start || toInput(run.start)} min={toInput(run.start)} max={toInput(run.end)} onChange={(e) => setStart(e.target.value)} /></label>
      <label>End (UTC) <input type="datetime-local" step={1} value={end || toInput(run.end)} min={toInput(run.start)} max={toInput(run.end)} onChange={(e) => setEnd(e.target.value)} /></label>
      {create.error && <Problem error={create.error} />}
      <div className="actions">
        <button className="primary" disabled={!picked.length || create.isPending}>Create incident</button>
        <button type="button" onClick={close}>Cancel</button>
      </div>
    </form>
  );
}

export function Incidents() {
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [service, setService] = useState("");
  const [creating, setCreating] = useState(false);
  const services = useApi<Services>("/services");
  const q = new URLSearchParams(Object.entries({ status, severity, service }).filter(([, v]) => v));
  const list = useApi<{ items: Incident[]; total: number }>(`/incidents?${q}`, 5000);
  const pick = (label: string, value: string, set: (v: string) => void, options: string[]) => (
    <label>{label} <select value={value} onChange={(e) => set(e.target.value)}><option value="">Any</option>{options.map((o) => <option key={o} value={o}>{words(o)}</option>)}</select></label>
  );
  return (
    <>
      <div className="title"><h1>Incidents</h1>{!creating && <button onClick={() => setCreating(true)}>Create incident</button>}</div>
      {creating && <ManualForm close={() => setCreating(false)} />}
      <div className="filters">
        {pick("Status", status, setStatus, ["OPEN", "ACKNOWLEDGED", "REOPENED", "RESOLVED", "MERGED"])}
        {pick("Severity", severity, setSeverity, ["low", "medium", "high"])}
        {pick("Service", service, setService, services.data?.items.map((s) => s.id) ?? [])}
      </div>
      <Loaded query={list}>
        {(d) => !d.items.length ? <p className="empty">No incidents match. Change the filters, or create an incident from a customer report.</p> : (
          <div className="scroll">
            <table className="wide">
              <thead><tr><th>Incident</th><th>Severity</th><th>Services</th><th>Began</th><th>Status</th><th>Latest investigation</th></tr></thead>
              <tbody>
                {d.items.map((i) => {
                  const v = i.latest_investigation as { investigation_id: string; status: string; disposition: string | null } | null;
                  return (
                    <tr key={i.incident_id}>
                      <td><Link to={`/incidents/${i.incident_id}`}>{i.incident_id}</Link><br />{i.title}</td>
                      <td><Status value={i.severity} /></td><td>{i.services.join(", ")}</td><td><When at={i.start} /></td><td><Status value={i.status} /></td>
                      <td>{v ? <Link to={`/investigations/${v.investigation_id}`}>{v.disposition ? DISPOSITIONS[v.disposition]?.[0] : words(v.status)}</Link> : <span className="soft">Not started</span>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Loaded>
    </>
  );
}

function StartInvestigation({ d }: { d: IncidentDetail }) {
  const [mode, setMode] = useState("agentic");
  const [cutoff, setCutoff] = useState(toInput(d.default_cutoff));
  const [key] = useState(newKey); // stable, so a double click cannot queue twice
  const go = useNavigate();
  const start = useMutation({
    mutationFn: () => api<{ investigation_id: string }>(`/incidents/${d.incident_id}/investigations`, { method: "POST", key: `${key}-${mode}-${cutoff}`, body: { mode, as_of: fromInput(cutoff) } }),
    onSuccess: (r) => go(`/investigations/${r.investigation_id}`),
  });
  return (
    <form className="panel form" onSubmit={(e) => { e.preventDefault(); start.mutate(); }}>
      <h2>Investigate</h2>
      <label>Evidence cutoff (UTC)
        <input type="datetime-local" step={1} value={cutoff} min={toInput(d.start)} max={toInput(d.interval.cutoff_max!)} onChange={(e) => setCutoff(e.target.value)} />
      </label>
      <p className="soft">Only measurements that had arrived by this time are used.</p>
      <label>Method
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="agentic">Local model picks the checks</option>
          <option value="playbook">Fixed checks, no model</option>
        </select>
      </label>
      {start.error && <Problem error={start.error} />}
      <button className="primary" disabled={start.isPending}>Start investigation</button>
    </form>
  );
}

type Act = (path: string, body: Record<string, unknown>) => void;

function EndpointList({ id }: { id: string }) {
  const query = useApi<Endpoints>(`/incidents/${id}/endpoints`, 30_000);
  return (
    <Loaded query={query}>
      {(e) => {
        if (!e.measured) return <p className="empty">No requests were measured per endpoint in this incident.</p>;
        const several = new Set(e.items.map((r) => r.service)).size > 1;
        const limit = e.slow_ms === null ? "" : `, or whose slowest 5% took more than ${quantity(e.slow_ms, "ms")}`;
        return (
          <>
            {!e.items.length ? <p className="empty">None of the {e.measured} endpoints called in this incident failed or was slow.</p> : (
              <div className="scroll"><table><thead><tr>{several && <th>Service</th>}<th>Endpoint</th><th>State</th><th>Requests</th><th>Errors</th><th>Response time, p95</th></tr></thead><tbody>
                {e.items.map((r) => (
                  <tr key={`${r.service} ${r.route}`}>
                    {several && <td>{r.service}</td>}
                    <td className="wrap"><code>{r.route}</code></td>
                    <td>{r.errors > 0 && <Status value="high" label="Failing" />} {e.slow_ms !== null && (r.p95_ms ?? 0) > e.slow_ms && <Status value="medium" label="Slow" />}</td>
                    <td>{r.requests}</td>
                    <td>{r.errors > 0 ? `${r.errors} (${quantity(r.error_rate, "ratio")})` : "0"}</td>
                    <td>{quantity(r.p95_ms, "ms")}</td>
                  </tr>
                ))}
              </tbody></table></div>
            )}
            <p className="soft">{e.hidden > 0 && `${e.hidden} more not shown. `}Endpoints that answered with 5xx{limit}. From {utcTime(e.start)} to {utcTime(e.end)} UTC, at most the last hour of the incident.</p>
          </>
        );
      }}
    </Loaded>
  );
}

function Alerts({ d, act }: { d: IncidentDetail; act: Act }) {
  const [picked, setPicked] = useState<string[]>([]);
  const rows = d.alerts as Record<string, string>[];
  const chosen = picked.filter((i) => rows.some((a) => a.alert_id === i));
  if (!rows.length) return <p className="empty">No detector alert covers this incident.</p>;
  return (
    <>
      <div className="scroll"><table><thead><tr>{rows.length > 1 && <th>Select</th>}<th>Began (UTC)</th><th>Service</th><th>Signal</th><th>Severity</th></tr></thead><tbody>
        {rows.map((a) => {
          const id = a.alert_id!, name = SIGNALS[a.metric!] ?? words(a.signal!);
          return (
            <tr key={id}>
              {rows.length > 1 && <td><input type="checkbox" aria-label={`Select ${name} in ${a.service}`} checked={chosen.includes(id)} onChange={(e) => setPicked(e.target.checked ? [...chosen, id] : chosen.filter((x) => x !== id))} /></td>}
              <td>{utcTime(a.start!)}</td><td>{a.service}</td><td>{name}</td><td><Status value={a.severity!} /></td>
            </tr>
          );
        })}
      </tbody></table></div>
      {chosen.length > 0 && (
        <p><button disabled={chosen.length === rows.length} onClick={() => act("split", { alert_ids: chosen })}>Move selected alerts to a new incident</button>
          {chosen.length === rows.length && <span className="soft"> Leave at least one alert here.</span>}</p>
      )}
    </>
  );
}

function Merge({ d, act }: { d: IncidentDetail; act: Act }) {
  const others = useApi<{ items: Incident[] }>(`/incidents?run_id=${encodeURIComponent(d.run_id)}&limit=100`);
  const [id, setId] = useState("");
  const list = (others.data?.items ?? []).filter((i) => i.incident_id !== d.incident_id && i.status !== "MERGED");
  const other = list.find((i) => i.incident_id === id);
  if (!list.length) return null;
  return (
    <form className="form" onSubmit={(e) => { e.preventDefault(); if (other) act("merge", { other_id: other.incident_id, other_version: other.version }); }}>
      <label>Merge another incident into this one
        <select value={id} onChange={(e) => setId(e.target.value)}><option value="">Choose an incident</option>{list.map((i) => <option key={i.incident_id} value={i.incident_id}>{i.incident_id}: {i.title}</option>)}</select>
      </label>
      <button disabled={!other}>Merge incidents</button>
    </form>
  );
}

function ConfirmCause({ d, act }: { d: IncidentDetail; act: Act }) {
  const [id, setId] = useState("");
  const [service, setService] = useState(d.services[d.services.length - 1] ?? "");
  const [basis, setBasis] = useState("");
  return (
    <details>
      <summary>Record a confirmed cause</summary>
      <form className="form" onSubmit={(e) => { e.preventDefault(); act("confirm-cause", { cause_id: id, service, basis }); }}>
        <p className="soft">Use this after checking the cause outside OpsPilot. Reports stay as they were.</p>
        <label>Cause <select required value={id} onChange={(e) => setId(e.target.value)}><option value="">Choose a cause</option>{d.cause_options.map((c) => <option key={c} value={c}>{cause(c)}</option>)}</select></label>
        <label>Service <select value={service} onChange={(e) => setService(e.target.value)}>{Object.keys(d.topology).map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>How it was confirmed <textarea required rows={3} maxLength={2000} value={basis} onChange={(e) => setBasis(e.target.value)} /></label>
        <button disabled={!id || !basis.trim()}>Record confirmed cause</button>
      </form>
    </details>
  );
}

export function IncidentPage() {
  const { id } = useParams();
  const query = useApi<IncidentDetail>(`/incidents/${id}`, 5000);
  const client = useQueryClient();
  const [note, setNote] = useState("");
  const go = useNavigate();
  const act = useMutation({
    mutationFn: (a: { action: string; body: Record<string, unknown> }) => api<Incident>(`/incidents/${id}/${a.action}`, { method: "POST", body: a.body }),
    onSuccess: (r, a) => { if (a.action === "split") go(`/incidents/${r.incident_id}`); },
    onSettled: () => client.invalidateQueries(),
  });
  return (
    <Loaded query={query}>
      {(d) => {
        const open = !["RESOLVED", "MERGED"].includes(d.status);
        const merged = (d.events as { kind: string; detail: { into?: string } }[]).find((e) => e.kind === "merged" && e.detail.into);
        const change: Act = (action, body) => act.mutate({ action, body: { version: d.version, ...body } });
        return (
          <>
            <p><Link to="/incidents">All incidents</Link></p>
            <div className="title"><h1>{d.incident_id}: {d.title}</h1><Status value={d.status} /></div>
            <p className="soft">Began <When at={d.start} />, last seen <When at={d.last_seen} />. Severity {d.severity}. {d.origin === "manual" ? "Created by an engineer." : "Opened by a detector."}</p>
            {d.status === "MERGED" && merged && <p className="notice">This incident was merged into <Link to={`/incidents/${merged.detail.into}`}>{merged.detail.into}</Link>. Its history stays readable here.</p>}
            {act.error && <Problem error={act.error} />}
            {d.confirmed_causes.length > 0 && (
              <section className="panel"><h2>Confirmed by an engineer</h2>
                <ul className="plain">{(d.confirmed_causes as Record<string, string>[]).map((c) => <li key={c.at}><strong>{cause(c.cause_id!)} in {c.service}</strong>, {c.actor}, <When at={c.at!} />: {c.basis}</li>)}</ul>
              </section>
            )}
            <div className="split">
              <div>
                <section>
                  <h2>Measurements</h2>
                  <Signals runId={d.run_id} services={Object.keys(d.topology)} start={d.interval.data_start!} end={d.interval.data_end!} band={[Date.parse(d.start), Date.parse(d.last_seen)]} bandLabel="Incident interval" />
                </section>
                <section>
                  <h2>Failing and slow endpoints</h2>
                  <EndpointList id={d.incident_id} />
                </section>
                <section>
                  <h2>Alerts</h2>
                  <Alerts d={d} act={change} />
                </section>
              </div>
              <aside>
                {d.status !== "MERGED" && <StartInvestigation key={d.incident_id} d={d} />}
                <section>
                  <h2>Investigations</h2>
                  {!d.investigations.length ? <p className="soft">None yet.</p> : (
                    <ul className="plain">{(d.investigations as Record<string, string>[]).map((v) => <li key={v.investigation_id}><Link to={`/investigations/${v.investigation_id}`}>{v.disposition ? DISPOSITIONS[v.disposition]?.[0] : words(v.status!)}</Link> <span className="soft">cutoff {utcTime(v.as_of!)}, {v.mode}</span></li>)}</ul>
                  )}
                </section>
                <section>
                  <h2>Who calls whom</h2>
                  <ul className="plain">{Object.entries(d.topology).map(([s, deps]) => <li key={s} className={d.services.includes(s) ? "affected" : ""}><strong>{s}</strong> {deps.length ? `calls ${deps.join(", ")}` : "calls nothing"}{d.services.includes(s) && " (affected)"}</li>)}</ul>
                </section>
                <section>
                  <h2>Recent changes</h2>
                  {!d.changes.length ? <p className="soft">No release was recorded.</p> : <ul className="plain">{(d.changes as Record<string, string>[]).map((c) => <li key={c.version! + c.at}>{utcTime(c.at!)} {c.service} {c.version}: {c.summary}</li>)}</ul>}
                </section>
                {open && (
                  <section>
                    <h2>Incident record</h2>
                    <div className="actions">
                      {d.status !== "ACKNOWLEDGED" && <button onClick={() => change("acknowledge", {})}>Acknowledge</button>}
                    </div>
                    <label>Resolution note <textarea rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
                    <button onClick={() => change("resolve", { note })}>Mark resolved</button>
                    <p className="soft">This updates the record only.</p>
                  </section>
                )}
                {d.status !== "MERGED" && <section><h2>Corrections</h2><Merge key={`m${d.incident_id}`} d={d} act={change} /><ConfirmCause key={`c${d.version}`} d={d} act={change} /></section>}
                <section>
                  <h2>History</h2>
                  <ul className="plain">{(d.events as Record<string, string>[]).map((e, i) => <li key={i}>{words(e.kind!)} by {e.actor}</li>)}</ul>
                </section>
              </aside>
            </div>
          </>
        );
      }}
    </Loaded>
  );
}
