import { useEffect, useRef } from "react";
import type { Evidence } from "./api";
import { quantity, SIGNALS, words } from "./format";
import { When } from "./ui";

export function EvidencePanel({ id, item, close }: { id: string; item: Evidence | undefined; close: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    return () => before?.focus?.();
  }, [id]);
  const f = (item?.facts ?? {}) as Record<string, any>;
  return (
    <div className="drawer" role="dialog" aria-label={`Evidence ${id}`} tabIndex={-1} ref={ref} onKeyDown={(e) => e.key === "Escape" && close()}>
      <div className="title"><h2>{id}</h2><button onClick={close}>Close</button></div>
      {!item ? <p className="notice">This observation is not in the stored ledger.</p> : (
        <>
          <p className="statement">{item.statement}</p>
          {item.kind === "document" && <p className="notice">Guidance from a runbook. It is not an observation of this incident.</p>}
          <dl className="facts">
            <div><dt>Type</dt><dd>{words(item.kind)}</dd></div>
            <div><dt>Source</dt><dd>{words(item.source)}, {words(item.source_kind).toLowerCase()}</dd></div>
            {item.service && <div><dt>Service</dt><dd>{item.service}</dd></div>}
            {item.window_start && <div><dt>Interval</dt><dd><When at={item.window_start} /> to <When at={item.window_end} /></dd></div>}
            <div><dt>Evidence cutoff</dt><dd><When at={item.as_of} /></dd></div>
            <div><dt>Collection</dt><dd>{words(item.status)}</dd></div>
            {f.metric && <div><dt>Signal</dt><dd>{SIGNALS[f.metric] ?? f.metric}</dd></div>}
            {"value" in f && <div><dt>Value</dt><dd>{quantity(f.value, f.unit)}</dd></div>}
            {"baseline" in f && <div><dt>Reference</dt><dd>{quantity(f.baseline, f.unit)}</dd></div>}
            {"sample_count" in f && <div><dt>Samples</dt><dd>{f.sample_count}</dd></div>}
            {typeof f.coverage === "number" && <div><dt>Coverage</dt><dd>{Math.round(f.coverage * 100)}%</dd></div>}
          </dl>
          {f.excerpt && <blockquote>{f.excerpt}</blockquote>}
          <details><summary>Stored facts and query</summary>
            <pre>{JSON.stringify(f, null, 2)}</pre>
            <p className="soft wrap">Tool {item.tool}. Query {item.query_id}. Digest {item.digest}</p>
          </details>
        </>
      )}
    </div>
  );
}
