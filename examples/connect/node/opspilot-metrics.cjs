// Metrics for OpsPilot. Works with Express, NestJS, Next.js with a custom server, and plain Node http.
// Needs: npm install prom-client
const { timingSafeEqual } = require("node:crypto");
const client = require("prom-client");

const register = new client.Registry();
const requests = new client.Counter({
  name: "http_requests_total", help: "Finished requests", labelNames: ["route", "status"], registers: [register],
});
const duration = new client.Histogram({
  name: "http_request_duration_seconds", help: "Request time", labelNames: ["route"], registers: [register],
});
const queries = new client.Histogram({
  name: "db_query_duration_seconds", help: "Database query time", registers: [register],
});
const calls = new client.Counter({
  name: "dependency_requests_total", help: "Calls to other services", labelNames: ["dependency", "status"], registers: [register],
});
const callDuration = new client.Histogram({
  name: "dependency_request_duration_seconds", help: "Time of calls to other services", labelNames: ["dependency"], registers: [register],
});
// Exist from the start, so an idle service is not mistaken for one without measurements.
requests.inc({ route: "unmatched", status: "200" }, 0);
duration.zero({ route: "unmatched" });

const seconds = (since) => Number(process.hrtime.bigint() - since) / 1e9;

function allowed(req) {
  const token = process.env.METRICS_TOKEN;
  if (!token) return true;
  const given = Buffer.from(req.headers.authorization ?? "");
  const wanted = Buffer.from(`Bearer ${token}`);
  return given.length === wanted.length && timingSafeEqual(given, wanted);
}

/** Middleware: answers GET /metrics and measures every other request. Register it before anything else. */
function metrics(req, res, next) {
  const path = (req.originalUrl ?? req.url).split("?")[0];
  if (path === "/metrics") {
    if (!allowed(req)) {
      res.statusCode = 401;
      res.end();
      return;
    }
    register.metrics().then((text) => {
      res.setHeader("Content-Type", register.contentType);
      res.end(text);
    }, next);
    return;
  }
  const started = process.hrtime.bigint();
  // "close" also fires when the client gives up, so requests that hang are counted too (as 499).
  res.once("close", () => {
    // The route pattern (/users/:id), never the real URL: IDs would create endless series.
    const pattern = req.route?.path;
    const route = typeof pattern === "string" ? `${req.baseUrl ?? ""}${pattern}` : "unmatched";
    requests.inc({ route, status: String(res.writableFinished ? res.statusCode : 499) });
    duration.observe({ route }, seconds(started));
  });
  next();
}

/** Measures one database query: const user = await timeQuery(() => User.findById(id)); */
async function timeQuery(run) {
  const started = process.hrtime.bigint();
  try {
    return await run();
  } finally {
    queries.observe(seconds(started));
  }
}

/** Measures one call to another service: await callDependency("payments", () => fetch(url)); */
async function callDependency(dependency, run) {
  const started = process.hrtime.bigint();
  let status = 200;
  try {
    const result = await run();
    if (typeof result?.status === "number") status = result.status; // fetch and axios
    return result;
  } catch (error) {
    status = error?.response?.status ?? 503; // axios throws on 4xx and 5xx; no answer counts as 503
    throw error;
  } finally {
    calls.inc({ dependency, status: String(status) });
    callDuration.observe({ dependency }, seconds(started));
  }
}

module.exports = { metrics, timeQuery, callDependency };
