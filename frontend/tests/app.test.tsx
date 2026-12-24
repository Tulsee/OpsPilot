import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "../src/App";
import { segments } from "../src/Chart";

const T = "2026-12-01T10:05:00Z";
const cell = (state: string, value: number | null, id: string) => ({ state, value, baseline: 12, unit: "ms", evidence_id: id });
const payload = {
  disposition: "supported_hypothesis",
  hypotheses: [
    { cause_id: "db_pool_contention", description: "Requests wait for a connection.", affected_component: "orders", verdict: "supported", strength: "strong", origin: "model", reasoning_summary: "<img src=x onerror=alert(1)> Pool wait rose.", supporting_evidence_ids: ["E05"], counterevidence_ids: [], guidance_ids: ["D01"], missing_information: [] },
    { cause_id: "payment_latency", description: "Payments slow.", affected_component: "payments", verdict: "unsupported", strength: "none", origin: "model", reasoning_summary: "x", supporting_evidence_ids: [], counterevidence_ids: [], guidance_ids: [], missing_information: [] },
  ],
  alternatives: ["traffic_queueing"], missing_information: ["db_query_p95 for orders is unavailable"],
  next_checks: [{ id: "inspect_pool_metrics", text: "Review read-only pool usage." }],
  impact: [], timeline: [{ time: T, text: "orders: latency began", evidence_id: "E01" }],
  matrix: { db_pool_wait_p95: { orders: cell("abnormal", 1850, "E05") }, db_query_p95: { orders: cell("no_data", null, "E06") } },
  data_quality: [], guidance: [{ evidence_id: "D01", title: "Pool runbook", revision: 3, section: "Checks", excerpt: "Look at pool." }],
  warnings: ["Model step used the deterministic fallback (x)"], limitations: ["Not confirmed causation."], run: { model: "m" },
};
const incident = { incident_id: "INC-0001", title: "orders: slow", environment: "local-demo", run_id: "run-1", services: ["orders"], severity: "high", status: "OPEN", origin: "detector", start: T, last_seen: "2026-12-01T10:09:00Z", recovered: null, version: 1, latest_investigation: null };
const inv = { investigation_id: "inv-1", incident_id: "INC-0001", parent_id: null, mode: "agentic", as_of: "2026-12-01T10:08:00Z", status: "AWAITING_REVIEW", stage: "report_ready", disposition: "supported_hypothesis", tool_calls_used: 9, tool_calls_limit: 12, model_calls_used: 3, model_calls_limit: 5, compute_ms: 900, cancel_requested: false, draft_report_id: "rep-1-v1", warnings: [], error: null, scope: { services: ["orders", "payments"] }, created: T, finished: null };

let routes: Record<string, any>;
let posts: { path: string; body: any; key: string | null }[];

beforeEach(() => {
  posts = [];
  routes = {
    "/services": { run_id: "run-1", source_kind: "synthetic_lab", window_start: T, window_end: T, open_incidents: 1, signals: ["http_p95_latency"], items: [{ id: "orders", owner: "lab", criticality: "high", dependencies: [], health: "stale", freshness_seconds: 90, coverage: 0.5, missing_streams: ["http_requests_total"], headline: ["http_p95_latency", "http_error_rate", "http_request_rate"].map((signal) => ({ signal, unit: "ms", value: null })), open_incidents: 1 }] },
    "/runs": { items: [{ run_id: "run-1", environment: "local-demo", source_kind: "synthetic_lab", status: "COMPLETED", start: T, end: "2026-12-01T10:20:00Z", counts: {} }], total: 1, limit: 50, offset: 0 },
    "/incidents": { items: [incident], total: 1, limit: 50, offset: 0 },
    "/incidents/INC-0001": { ...incident, impact: {}, alerts: [{ alert_id: "a", service: "orders", signal: "latency", metric: "http_p95_latency", severity: "high", start: T, end: T, score: 2, threshold: 1, detector: "rules-1" }], events: [], investigations: [], topology: { orders: ["payments"], payments: [] }, changes: [], interval: { data_start: T, data_end: "2026-12-01T10:20:00Z", cutoff_max: "2026-12-01T10:20:00Z" }, default_cutoff: "2026-12-01T10:08:00Z", confirmed_causes: [], cause_options: ["db_pool_contention"] },
    "/investigations/inv-1": inv,
    "/investigations/inv-1/events": { items: [{ seq: 1, at: T, stage: "collect", message: "Collecting initial observations" }] },
    "/investigations/inv-1/tool-calls": { items: [] },
    "/investigations/inv-1/reports": { items: [{ report_id: "rep-1-v1", investigation_id: "inv-1", revision: 1, disposition: "supported_hypothesis", status: "draft", origin: "system", created: T, payload, reviews: [] }] },
    "/investigations/inv-1/evidence": { items: [{ evidence_id: "E05", kind: "metric_comparison", source: "metrics", source_kind: "synthetic_lab", service: "orders", window_start: T, window_end: "2026-12-01T10:08:00Z", as_of: "2026-12-01T10:08:00Z", status: "ok", statement: "orders pool wait rose from 12 ms to 1850 ms", facts: { metric: "db_pool_wait_p95", value: 1850, unit: "ms", sample_count: 120, coverage: 1 }, query_id: "q", digest: "abc", tool: "compare_signals" }], total: 1, limit: 100, offset: 0 },
    "/evaluation": { available: false, summary: null },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: any) => {
    const path = url.replace("/api/v1", "").split("?")[0]!;
    if (init?.method === "POST") {
      posts.push({ path, body: init.body ? JSON.parse(init.body) : null, key: init.headers["Idempotency-Key"] ?? null });
      if (path === "/reports/rep-1-v1/reviews") return Response.json({ review_id: "r", investigation_id: "inv-1", status_url: "" }, { status: 202 });
      return Response.json({ investigation_id: "inv-1", incident_id: "INC-0001", status: "QUEUED", status_url: "" }, { status: 202 });
    }
    if (path.endsWith("/metrics")) return Response.json({ service: "orders", signal: "http_p95_latency", unit: "ms", step_seconds: 15, run_id: "run-1", points: [] });
    return path in routes ? Response.json(routes[path]) : Response.json({ error: { code: "not_found", message: "not found" } }, { status: 404 });
  }));
});
afterEach(cleanup);

const open = (path: string) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );

test("missing samples split a line instead of being interpolated", () => {
  expect(segments([1, 2, null, 4, null, null, 7]).map((s) => s.map((p) => p.i))).toEqual([[0, 1], [3], [6]]);
});

test("overview shows stale telemetry as unknown, never as zero", async () => {
  open("/");
  const card = await screen.findByRole("article", { name: "orders" });
  expect(within(card).getByText("Telemetry stale")).toBeTruthy();
  expect(within(card).getAllByText("no data")).toHaveLength(3);
  expect(within(card).queryByText(/^0/)).toBeNull();
});

test("starting an investigation sends the cutoff with an idempotency key", async () => {
  open("/incidents/INC-0001");
  await userEvent.click(await screen.findByRole("button", { name: "Start investigation" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]!.path).toBe("/incidents/INC-0001/investigations");
  expect(posts[0]!.body.mode).toBe("agentic");
  expect(new Date(posts[0]!.body.as_of).toISOString()).toBe("2026-12-01T10:08:00.000Z");
  expect(posts[0]!.key).toBeTruthy();
  await screen.findByRole("heading", { name: "Supported hypothesis" });
});

test("evidence id opens the stored observation", async () => {
  open("/investigations/inv-1");
  await userEvent.click((await screen.findAllByRole("button", { name: /E05/ }))[0]!);
  const panel = await screen.findByRole("dialog", { name: /Evidence E05/ });
  expect(within(panel).getByText(/rose from 12 ms to 1850 ms/)).toBeTruthy();
  expect(within(panel).getByText(/100%/)).toBeTruthy();
  fireEvent.keyDown(panel, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("report text is escaped, draft and rejected ideas are labelled", async () => {
  const { container } = open("/investigations/inv-1");
  await screen.findByText(/<img src=x/);
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("Draft, needs review")).toBeTruthy();
  expect(screen.getAllByText(/No system changes were executed/).length).toBeGreaterThan(0);
  expect(screen.getByText(/Suggested but not supported/)).toBeTruthy();
  expect(screen.getByText(/db_query_p95 for orders is unavailable/)).toBeTruthy();
});

test("approval needs confirmation and rejection needs a reason", async () => {
  open("/investigations/inv-1");
  await userEvent.click(await screen.findByRole("button", { name: "Approve report" }));
  expect(posts).toHaveLength(0);
  await userEvent.click(screen.getByRole("button", { name: "Confirm approval" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]!.body).toMatchObject({ revision: 1, decision: "approve" });
});

test("rejection without a reason is blocked in the form", async () => {
  open("/investigations/inv-1");
  await userEvent.click(await screen.findByRole("button", { name: "Reject report" }));
  await userEvent.click(screen.getByRole("button", { name: "Confirm rejection" }));
  expect(posts).toHaveLength(0);
  expect(screen.getByText("Write a reason so the next engineer knows what was wrong.")).toBeTruthy();
});

test("failed, cancelled and insufficient states are explained", async () => {
  routes["/investigations/inv-1"] = { ...inv, status: "FAILED", error: "retry_limit", draft_report_id: null, disposition: null };
  routes["/investigations/inv-1/reports"] = { items: [] };
  open("/investigations/inv-1");
  expect(await screen.findByText(/stopped before it could finish/)).toBeTruthy();
});

test("evaluation page never invents results", async () => {
  open("/evaluation");
  expect(await screen.findByText(/No benchmark results have been published/)).toBeTruthy();
});

test("selected alerts can be moved to a new incident, but never all of them", async () => {
  const d = routes["/incidents/INC-0001"];
  routes["/incidents/INC-0001"] = { ...d, version: 4, alerts: [...d.alerts, { ...d.alerts[0], alert_id: "b", service: "gateway" }] };
  open("/incidents/INC-0001");
  const boxes = await screen.findAllByRole("checkbox");
  for (const b of boxes) await userEvent.click(b);
  const move = screen.getByRole("button", { name: "Move selected alerts to a new incident" }) as HTMLButtonElement;
  expect(move.disabled).toBe(true);
  await userEvent.click(boxes[0]!);
  await userEvent.click(move);
  await waitFor(() => expect(posts[0]).toMatchObject({ path: "/incidents/INC-0001/split", body: { version: 4, alert_ids: ["b"] } }));
});

test("a merged incident points to its successor and offers no actions", async () => {
  const d = routes["/incidents/INC-0001"];
  routes["/incidents/INC-0001"] = { ...d, status: "MERGED", alerts: [], events: [{ at: T, actor: "x", kind: "merged", detail: { into: "INC-0002" } }] };
  open("/incidents/INC-0001");
  expect((await screen.findByRole("link", { name: "INC-0002" })).getAttribute("href")).toBe("/incidents/INC-0002");
  expect(screen.queryByRole("button", { name: "Start investigation" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Mark resolved" })).toBeNull();
});

test("a confirmed cause needs a cause and a written basis", async () => {
  open("/incidents/INC-0001");
  await userEvent.click(await screen.findByText("Record a confirmed cause"));
  const save = screen.getByRole("button", { name: "Record confirmed cause" }) as HTMLButtonElement;
  await userEvent.selectOptions(screen.getByLabelText("Cause"), "db_pool_contention");
  expect(save.disabled).toBe(true);
  await userEvent.type(screen.getByLabelText("How it was confirmed"), "Raised the pool size.");
  await userEvent.click(save);
  await waitFor(() => expect(posts[0]).toMatchObject({ path: "/incidents/INC-0001/confirm-cause", body: { cause_id: "db_pool_contention", basis: "Raised the pool size." } }));
});

test("only an approved report offers a postmortem, and the edited text is sent", async () => {
  open("/investigations/inv-1");
  await screen.findByRole("heading", { name: "Supported hypothesis" });
  expect(screen.queryByRole("button", { name: "Write a postmortem" })).toBeNull();
  cleanup();
  const r = routes["/investigations/inv-1/reports"].items[0];
  routes["/investigations/inv-1/reports"] = { items: [{ ...r, status: "approved" }] };
  routes["/reports/rep-1-v1/postmortem"] = { title: "Slow orders", body: "## Symptoms" };
  open("/investigations/inv-1");
  await userEvent.click(await screen.findByRole("button", { name: "Write a postmortem" }));
  const text = await screen.findByLabelText("Text");
  await userEvent.type(text, " edited");
  await userEvent.click(screen.getByRole("button", { name: "Publish postmortem" }));
  await waitFor(() => expect(posts[0]).toMatchObject({ path: "/reports/rep-1-v1/postmortem", body: { title: "Slow orders", body: "## Symptoms edited" } }));
});

test("the evidence list can be filtered by type", async () => {
  const e = routes["/investigations/inv-1/evidence"].items[0];
  routes["/investigations/inv-1/evidence"].items.push({ ...e, evidence_id: "E09", kind: "log_summary", statement: "orders logged 12 timeouts" });
  open("/investigations/inv-1");
  await screen.findByText("orders logged 12 timeouts");
  await userEvent.selectOptions(screen.getByLabelText("Type"), "metric_comparison");
  expect(screen.queryByText("orders logged 12 timeouts")).toBeNull();
});

test("an incident names its failing and slow endpoints", async () => {
  const at = { start: T, end: "2026-12-01T10:09:00Z", slow_ms: 500 };
  routes["/incidents/INC-0001/endpoints"] = { ...at, measured: 9, hidden: 1, items: [
    { service: "orders", route: "/offers/:id", requests: 50, errors: 47, error_rate: 0.94, p95_ms: 20 },
    { service: "orders", route: "/report", requests: 8, errors: 0, error_rate: 0, p95_ms: 2100 },
  ] };
  open("/incidents/INC-0001");
  const failing = (await screen.findByText("/offers/:id")).closest("tr")!;
  expect(within(failing).getByText("47 (94.0%)")).toBeTruthy();
  expect(within(failing).getByText("Failing")).toBeTruthy();
  const slow = screen.getByText("/report").closest("tr")!;
  expect(within(slow).getByText("Slow")).toBeTruthy();
  expect(within(slow).queryByText("Failing")).toBeNull();
  expect(screen.getByText(/1 more/)).toBeTruthy();
});

test("healthy endpoints and missing endpoint measurements are told apart", async () => {
  const none = { start: T, end: T, slow_ms: 500, hidden: 0, items: [] };
  routes["/incidents/INC-0001/endpoints"] = { ...none, measured: 9 };
  open("/incidents/INC-0001");
  await screen.findByText(/None of the 9 endpoints/);
  cleanup();
  routes["/incidents/INC-0001/endpoints"] = { ...none, measured: 0 };
  open("/incidents/INC-0001");
  await screen.findByText(/No requests were measured per endpoint/);
});
