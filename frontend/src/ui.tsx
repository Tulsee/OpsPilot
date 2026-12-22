import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api, ApiError } from "./api";
import { localTime, utcDateTime, words } from "./format";

export function useApi<T>(path: string | null, refetchInterval: number | false = false) {
  return useQuery<T>({ queryKey: [path], queryFn: () => api<T>(path!), enabled: path !== null, refetchInterval });
}

const TONES: Record<string, [string, string]> = {
  OPEN: ["alarm", "▲"], REOPENED: ["alarm", "▲"], ACKNOWLEDGED: ["watch", "◆"], RESOLVED: ["good", "✓"], MERGED: ["quiet", "–"],
  high: ["alarm", "▲"], critical: ["alarm", "▲"], medium: ["watch", "◆"], low: ["quiet", "•"],
  QUEUED: ["quiet", "…"], RUNNING: ["info", "▶"], AWAITING_REVIEW: ["watch", "◆"], COMPLETED: ["good", "✓"],
  FAILED: ["alarm", "✕"], CANCELLED: ["quiet", "–"], approved: ["good", "✓"], rejected: ["alarm", "✕"],
  draft: ["watch", "◆"], superseded: ["quiet", "–"], retired: ["quiet", "–"], expired: ["quiet", "–"],
};
const LABELS: Record<string, string> = { AWAITING_REVIEW: "Review required", draft: "Draft, needs review" };

export function Status({ value, label }: { value: string; label?: string }) {
  const [tone, icon] = TONES[value] ?? ["quiet", "•"];
  return (
    <span className={`status ${tone}`}>
      <span aria-hidden="true">{icon}</span> <span>{label ?? LABELS[value] ?? words(value)}</span>
    </span>
  );
}

export const When = ({ at }: { at: string | null | undefined }) =>
  at ? <time dateTime={at} title={`Local time: ${localTime(at)}`}>{utcDateTime(at)}</time> : <span>not recorded</span>;

function Token() {
  const [value, set] = useState("");
  const client = useQueryClient();
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        sessionStorage.setItem("opspilot-token", value);
        void client.invalidateQueries();
      }}
    >
      <label>
        Access token <input type="password" autoComplete="off" value={value} onChange={(e) => set(e.target.value)} />
      </label>
      <button type="submit">Use token</button>
    </form>
  );
}

export function Problem({ error }: { error: unknown }) {
  const e = error instanceof ApiError ? error : new ApiError(0, "error", "Something went wrong in this page. Reload it.");
  return (
    <div className="notice alarm" role="alert">
      <p>{e.message}</p>
      {e.status === 401 && <Token />}
    </div>
  );
}

export function Loaded<T>({ query, children }: { query: { data: T | undefined; error: unknown }; children: (d: T) => ReactNode }) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (query.error) return <Problem error={query.error} />;
  return <p className="soft" role="status">Loading</p>;
}

export function Cite({ ids, onOpen }: { ids: string[]; onOpen: (id: string) => void }) {
  if (!ids.length) return <span className="soft">none</span>;
  return (
    <span className="cites">
      {ids.map((id) => (
        <button key={id} type="button" className={`cite ${id.startsWith("D") ? "doc" : ""}`} onClick={() => onOpen(id)} title={`Open ${id}`}>
          {id}
        </button>
      ))}
    </span>
  );
}
