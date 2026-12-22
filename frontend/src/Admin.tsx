import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, newKey, type Documents, type Evaluation as EvaluationData } from "./api";
import { Loaded, Problem, Status, useApi, When } from "./ui";

export function Knowledge() {
  const docs = useApi<Documents>("/knowledge/documents");
  const [job, setJob] = useState<string | null>(null);
  const client = useQueryClient();
  const state = useApi<{ status: string; error: string | null }>(job && `/knowledge/index-jobs/${job}`, 1500);
  const build = useMutation({
    mutationFn: () => api<{ job_id: string }>("/knowledge/index-jobs", { method: "POST", key: newKey() }),
    onSuccess: (r) => { setJob(r.job_id); void client.invalidateQueries({ queryKey: ["/knowledge/documents"] }); },
  });
  return (
    <>
      <div className="title"><h1>Knowledge</h1><button onClick={() => build.mutate()} disabled={build.isPending}>Rebuild index</button></div>
      {build.error && <Problem error={build.error} />}
      {state.data && <p className="notice" role="status">Index rebuild: <Status value={state.data.status} label={state.data.status === "DONE" ? "Finished" : undefined} /> {state.data.error}</p>}
      <Loaded query={docs}>
        {(d) => (
          <>
            <p className="soft">{d.index.version ? <>Active index {String(d.index.version)}, built <When at={d.index.created as string} />. Investigations use approved documents that were valid at the evidence cutoff.</> : "No index has been built. Rebuild it so investigations can use runbooks."}</p>
            <div className="scroll"><table className="wide"><thead><tr><th>Document</th><th>Revision</th><th>Status</th><th>Services</th><th>Valid from</th><th>Valid until</th><th>Owner</th></tr></thead><tbody>
              {d.items.map((x) => <tr key={`${x.doc_id}${x.revision}`}><td><strong>{x.title}</strong><br /><span className="soft">{x.doc_id}</span></td><td>{x.revision}</td><td><Status value={x.status} label={x.status === "draft" ? "Draft" : undefined} /></td><td>{x.services.join(", ") || "all"}</td><td><When at={x.valid_from} /></td><td>{x.valid_until ? <When at={x.valid_until} /> : "no end date"}</td><td>{x.owner}</td></tr>)}
            </tbody></table></div>
          </>
        )}
      </Loaded>
    </>
  );
}

interface Table { title: string; note: string; columns: string[]; rows: (string | number | null)[][] }
interface Summary { title: string; generated: string; facts: string[]; tables: Table[]; failures: { run: string; text: string }[]; limitations: string[] }

export function Evaluation() {
  const query = useApi<EvaluationData>("/evaluation");
  return (
    <>
      <h1>Evaluation</h1>
      <Loaded query={query}>
        {(d) => {
          if (!d.available || !d.summary) return <p className="empty">No benchmark results have been published. Run <code>uv run opspilot evaluate</code> to produce them.</p>;
          const s = d.summary as unknown as Summary;
          return (
            <>
              <p>{s.title}</p>
              <ul>{s.facts.map((f) => <li key={f}>{f}</li>)}</ul>
              {s.tables.map((t) => (
                <section key={t.title}><h2>{t.title}</h2><p className="soft">{t.note}</p>
                  <div className="scroll"><table className="wide"><thead><tr>{t.columns.map((c, i) => <th key={c} className={i ? "num" : ""}>{c}</th>)}</tr></thead>
                    <tbody>{t.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? "num" : ""}>{c ?? "not measured"}</td>)}</tr>)}</tbody></table></div>
                </section>
              ))}
              <section><h2>Failure examples</h2>{s.failures.length ? <ul>{s.failures.map((f) => <li key={f.run + f.text}><strong>{f.run}</strong>: {f.text}</li>)}</ul> : <p>None recorded.</p>}</section>
              <section><h2>Limits</h2><ul>{s.limitations.map((x) => <li key={x}>{x}</li>)}</ul></section>
            </>
          );
        }}
      </Loaded>
    </>
  );
}
