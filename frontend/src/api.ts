import type { components } from "./api-types";

type S = components["schemas"];
export type Incident = S["IncidentOut"];
export type IncidentDetail = S["IncidentDetail"];
export type Endpoints = S["EndpointsOut"];
export type Investigation = S["InvestigationOut"];
export type Evidence = S["EvidenceOut"];
export type Report = S["ReportOut"];
export type Services = S["ServicesOut"];
export type Metrics = S["MetricsOut"];
export type ToolCall = S["ToolCallOut"];
export type ProgressEvent = S["EventOut"];
export type Documents = S["DocumentsOut"];
export type Evaluation = S["EvaluationOut"];
export type Run = S["RunOut"];

export interface Finding {
  cause_id: string;
  description: string;
  affected_component: string;
  verdict: string;
  strength: string;
  origin: string;
  reasoning_summary: string;
  model_text?: boolean;
  supporting_evidence_ids: string[];
  counterevidence_ids: string[];
  guidance_ids: string[];
  missing_information: string[];
  human_edited?: boolean;
}
export interface Cell {
  state: string;
  value: number | null;
  baseline: number | null;
  unit: string;
  evidence_id: string;
}
export interface Payload {
  disposition: string;
  hypotheses: Finding[];
  alternatives: string[];
  missing_information: string[];
  next_checks: { id: string; text: string }[];
  impact: { statement: string; sample_count: number; evidence_id: string }[];
  timeline: { time: string; text: string; evidence_id: string }[];
  matrix: Record<string, Record<string, Cell>>;
  data_quality: { statement: string; evidence_id: string }[];
  guidance: { evidence_id: string; title: string; revision: number; section: string; excerpt: string }[];
  warnings: string[];
  limitations: string[];
  run: Record<string, unknown>;
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

const BASE = `${import.meta.env.VITE_API_BASE ?? ""}/api/v1`;
const TIMEOUT_MS = 15_000;

export async function api<T>(path: string, init: { method?: string; body?: unknown; key?: string } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.key) headers["Idempotency-Key"] = init.key;
  const token = sessionStorage.getItem("opspilot-token");
  if (token) headers.Authorization = `Bearer ${token}`;
  let r: Response;
  try {
    r = await fetch(BASE + path, {
      method: init.method ?? "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch (e) {
    const slow = e instanceof DOMException && e.name === "TimeoutError";
    throw new ApiError(0, slow ? "timeout" : "offline", slow ? "OpsPilot did not answer within 15 seconds." : "OpsPilot cannot be reached. Check that the server is running.");
  }
  if (!r.ok) {
    const e = (await r.json().catch(() => null))?.error;
    throw new ApiError(r.status, e?.code ?? "error", e?.message ?? `Request failed (${r.status})`);
  }
  return (await r.json()) as T;
}

/** Fetch with auth and hand the file to the browser. */
export async function download(reportId: string, format: "md" | "json"): Promise<void> {
  const token = sessionStorage.getItem("opspilot-token");
  const r = await fetch(`${BASE}/reports/${reportId}/export?format=${format}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!r.ok) throw new ApiError(r.status, "error", "The report could not be exported.");
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `${reportId}.${format}` });
  a.click();
  URL.revokeObjectURL(url);
}

export const newKey = () => crypto.randomUUID();
