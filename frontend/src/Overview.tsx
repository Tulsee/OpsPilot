import { useState } from "react";
import { Link } from "react-router-dom";
import type { Run, Services } from "./api";
import { quantity, words } from "./format";
import { Signals } from "./Signals";
import { Loaded, useApi, When } from "./ui";

const HEALTH: Record<string, [string, string, string]> = {
  ok: ["good", "✓", "Healthy"], incident: ["alarm", "▲", "Incident open"],
  stale: ["watch", "◆", "Telemetry stale"], unknown: ["quiet", "?", "Health unknown"],
};

export function Overview() {
  const [chosen, setChosen] = useState("");
  const runs = useApi<{ items: Run[] }>("/runs");
  const services = useApi<Services>(`/services${chosen ? `?run_id=${chosen}` : ""}`, 5000);
  return (
    <Loaded query={services}>
      {(d) => {
        const run = runs.data?.items.find((r) => r.run_id === d.run_id);
        return (
          <>
            <div className="title">
              <h1>Services</h1>
              {!!runs.data?.items.length && (
                <label>
                  Recording{" "}
                  <select value={d.run_id ?? ""} onChange={(e) => setChosen(e.target.value)}>
                    {runs.data.items.map((r) => <option key={r.run_id}>{r.run_id}</option>)}
                  </select>
                </label>
              )}
            </div>
            {!d.run_id ? (
              <div className="notice">
                <p>No telemetry has been ingested yet. Run <code>uv run opspilot demo</code> to load a recorded incident.</p>
              </div>
            ) : (
              <p className="soft">
                {words(d.source_kind ?? "")}. Last measured minute ends <When at={d.window_end} />.{" "}
                <Link to="/incidents">{d.open_incidents === 1 ? "1 open incident" : `${d.open_incidents} open incidents`}</Link>
              </p>
            )}
            <div className="services">
              {d.items.map((s) => {
                const [tone, icon, label] = HEALTH[s.health]!;
                return (
                  <article key={s.id} aria-label={s.id} className={`service ${tone}`}>
                    <h2>{s.id}</h2>
                    <span className={`status ${tone}`}><span aria-hidden="true">{icon}</span> <span>{label}</span></span>
                    <dl>
                      <div><dt>Requests</dt><dd>{quantity(s.request_rate, "rps")}</dd></div>
                      <div><dt>Errors</dt><dd>{quantity(s.error_rate, "ratio")}</dd></div>
                      <div><dt>Response, p95</dt><dd>{quantity(s.p95_latency_ms, "ms")}</dd></div>
                    </dl>
                    <p className="soft">
                      Coverage {quantity(s.coverage, "ratio")}
                      {s.missing_streams.length > 0 && `. Missing ${s.missing_streams.join(", ")}`}
                    </p>
                    <p className="soft">Calls {s.dependencies.join(", ") || "no other service"}</p>
                  </article>
                );
              })}
            </div>
            {run?.start && run.end && (
              <section>
                <h2>Whole recording</h2>
                <Signals runId={run.run_id} services={d.items.map((s) => s.id)} start={run.start} end={run.end} />
              </section>
            )}
          </>
        );
      }}
    </Loaded>
  );
}
