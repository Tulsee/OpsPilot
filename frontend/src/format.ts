const pad = (n: number) => String(n).padStart(2, "0");

export const utcTime = (v: string | number | Date) => {
  const d = new Date(v);
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
};
export const utcDateTime = (v: string | Date) => {
  const d = new Date(v);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${utcTime(d)} UTC`;
};
export const localTime = (v: string) => new Date(v).toLocaleString();

export function quantity(v: number | null | undefined, unit: string): string {
  if (v === null || v === undefined) return "no data";
  if (unit === "ratio") return `${(v * 100).toFixed(1)}%`;
  const n = v >= 100 ? Math.round(v).toLocaleString("en") : String(Math.round(v * 100) / 100);
  return unit ? `${n} ${unit}` : n;
}

export const words = (id: string) => {
  const t = id.replaceAll("_", " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
};

const CAUSES: Record<string, string> = {
  payment_latency: "Slow payment service", payment_errors: "Payment service errors",
  db_pool_contention: "Connection pool contention", db_query_latency: "Slow storage statements",
  application_regression: "Regression after a release", traffic_queueing: "Traffic above capacity",
  link_saturation: "Link saturation", link_impairment: "Link impairment",
  telemetry_missing: "Missing telemetry", other_unknown: "Unknown cause",
};
export const cause = (id: string) => CAUSES[id] ?? words(id);

export const SIGNALS: Record<string, string> = {
  http_p95_latency: "Response time, p95",
  http_error_rate: "Error rate",
  http_request_rate: "Request rate",
  db_pool_wait_p95: "Pool wait, p95",
  db_query_p95: "Statement time, p95",
  queue_delay_p95: "Queue delay, p95",
  dependency_p95_latency: "Dependency time, p95",
  dependency_error_rate: "Dependency errors",
  link_utilization: "Utilization",
  link_packet_loss: "Packet loss",
  link_latency: "Link latency",
};

export const DISPOSITIONS: Record<string, [string, string]> = {
  supported_hypothesis: ["Supported hypothesis", "The evidence supports one cause. It has not been independently confirmed."],
  multiple_plausible_causes: ["More than one plausible cause", "The evidence fits several causes and cannot rank them safely."],
  insufficient_evidence: ["Insufficient evidence", "The available measurements cannot identify a cause."],
  conflicting_evidence: ["Conflicting evidence", "Observations contradict each other. An engineer needs to decide."],
  no_anomaly_observed: ["No anomaly observed", "Covered signals stayed within their reference range."],
  investigation_error: ["Investigation incomplete", "No usable observations were collected."],
};
