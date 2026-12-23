// Automatic metrics for OpsPilot: load this file before your application, and change nothing else.
//   node --require ./opspilot-auto.cjs server.js
// Measures every incoming request, every PostgreSQL, MongoDB and MySQL query, and every outgoing HTTP call.
// Settings: METRICS_PORT (9464), METRICS_HOST (127.0.0.1), METRICS_TOKEN (none).
const http = require("node:http");
const nodeModule = require("node:module");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { timingSafeEqual } = require("node:crypto");

const ABORTED = "opspilot.aborted"; // the client left before the answer
const warn = (message) => console.warn(`[opspilot] ${message}`);

try {
  start();
} catch (error) {
  // Missing measurements must never stop the application.
  warn(`metrics are off: ${error.message}`);
}

function start() {
  const client = require("prom-client");
  const { SpanKind } = require("@opentelemetry/api");
  const { NodeTracerProvider } = require("@opentelemetry/sdk-trace-node");
  const { registerInstrumentations } = require("@opentelemetry/instrumentation");
  const { HttpInstrumentation } = require("@opentelemetry/instrumentation-http");
  const { UndiciInstrumentation } = require("@opentelemetry/instrumentation-undici");
  const { ExpressInstrumentation, ExpressLayerType } = require("@opentelemetry/instrumentation-express");
  const { PgInstrumentation } = require("@opentelemetry/instrumentation-pg");
  const { MongoDBInstrumentation } = require("@opentelemetry/instrumentation-mongodb");
  const { MySQL2Instrumentation } = require("@opentelemetry/instrumentation-mysql2");

  const register = new client.Registry();
  const make = (Kind, name, help, labelNames = []) => new Kind({ name, help, labelNames, registers: [register] });
  const requests = make(client.Counter, "http_requests_total", "Finished requests", ["route", "status"]);
  const duration = make(client.Histogram, "http_request_duration_seconds", "Request time", ["route"]);
  const queries = make(client.Histogram, "db_query_duration_seconds", "Database query time");
  const poolWait = make(client.Histogram, "db_pool_wait_seconds", "Wait for a database connection (PostgreSQL)");
  const calls = make(client.Counter, "dependency_requests_total", "Outgoing calls", ["dependency", "status"]);
  const callDuration = make(client.Histogram, "dependency_request_duration_seconds", "Outgoing call time", ["dependency"]);
  // Exist from the start, so an idle service is not mistaken for one without measurements.
  requests.inc({ route: "unmatched", status: "200" }, 0);
  duration.zero({ route: "unmatched" });

  // Every new label value is a new series for Prometheus, so their number is limited.
  const limited = (max) => {
    const known = new Set();
    return (value) => {
      if (known.has(value) || known.size < max) return known.add(value), value;
      return "other";
    };
  };
  const routes = limited(300);
  const hosts = limited(50);

  function record(span) {
    const a = span.attributes;
    const seconds = span.duration[0] + span.duration[1] / 1e9;
    const status = a["http.response.status_code"] ?? a["http.status_code"];
    if (span.kind === SpanKind.SERVER) {
      const route = routes(a["http.route"] || "unmatched");
      requests.inc({ route, status: String(a[ABORTED] ? 499 : (status ?? 499)) });
      duration.observe({ route }, seconds);
    } else if (a["db.system"] ?? a["db.system.name"]) {
      if (span.name === "pg-pool.connect") poolWait.observe(seconds);
      else if (span.name !== "pg.connect") queries.observe(seconds);
    } else if (span.kind === SpanKind.CLIENT) {
      const host = a["server.address"] ?? a["net.peer.name"] ?? "unknown";
      const peer = Number(a["server.port"] ?? a["net.peer.port"] ?? 443);
      const dependency = hosts(peer === 80 || peer === 443 ? String(host) : `${host}:${peer}`);
      calls.inc({ dependency, status: String(status ?? 503) }); // 503: no answer
      callDuration.observe({ dependency }, seconds);
    }
  }

  const port = Number(process.env.METRICS_PORT ?? 9464);
  const provider = new NodeTracerProvider({
    spanProcessors: [{
      onStart() {},
      onEnd(span) {
        try {
          record(span);
        } catch (error) {
          warn(error.message);
        }
      },
      forceFlush: async () => {},
      shutdown: async () => {},
    }],
  });
  provider.register({ propagator: null }); // adds no headers to outgoing requests
  watchImports();
  registerInstrumentations({
    tracerProvider: provider,
    instrumentations: [
      new HttpInstrumentation({
        ignoreIncomingRequestHook: (req) => req.socket.localPort === port,
        applyCustomAttributesOnSpan(span, _, res) {
          if (res instanceof http.ServerResponse && !res.writableFinished) span.setAttribute(ABORTED, true);
        },
      }),
      new UndiciInstrumentation(),
      new ExpressInstrumentation({ ignoreLayersType: [ExpressLayerType.MIDDLEWARE] }),
      new PgInstrumentation(),
      new MongoDBInstrumentation({ requireParentSpan: false }),
      new MySQL2Instrumentation(),
    ],
  });

  // Tools such as npm and nodemon load this file too. Only a process that serves HTTP gets a metrics page.
  const listen = http.Server.prototype.listen;
  http.Server.prototype.listen = function (...args) {
    http.Server.prototype.listen = listen;
    serve(register, port);
    return listen.apply(this, args);
  };
}

/** Packages loaded with `import` need an extra hook. A CommonJS application can load such packages too (NestJS 12). */
function watchImports() {
  const include = ["http", "https", "node:http", "node:https", "express", "pg", "pg-pool", "mongodb", "mysql2"];
  // The copy that the instrumentation itself uses, or the two would not know about each other.
  const from = nodeModule.createRequire(require.resolve("@opentelemetry/instrumentation"));
  const [major] = process.versions.node.split(".").map(Number);
  if (major >= 22 && typeof nodeModule.registerHooks === "function") {
    const hooks = from("import-in-the-middle/register-hooks.mjs");
    if (hooks.supportsSyncHooks()) return hooks.register({ include });
  }
  if (!usesImport()) return; // the older hook costs more, so only where it is certainly needed
  nodeModule.register("import-in-the-middle/hook.mjs", pathToFileURL(from.resolve("import-in-the-middle")), {
    data: { include },
  });
}

function usesImport() {
  const entry = process.argv[1] ?? "";
  if (/\.(mjs|mts)$/.test(entry)) return true;
  if (/\.(cjs|cts)$/.test(entry)) return false;
  for (let folder = path.dirname(path.resolve(entry)); ; folder = path.dirname(folder)) {
    try {
      return require(path.join(folder, "package.json")).type === "module";
    } catch {
      if (folder === path.dirname(folder)) return false;
    }
  }
}

function serve(register, port) {
  const token = process.env.METRICS_TOKEN;
  const wanted = Buffer.from(`Bearer ${token}`);
  const server = http.createServer(async (req, res) => {
    const given = Buffer.from(req.headers.authorization ?? "");
    if (token && !(given.length === wanted.length && timingSafeEqual(given, wanted))) {
      res.writeHead(401).end();
    } else if (req.url !== "/metrics") {
      res.writeHead(404).end();
    } else {
      res.writeHead(200, { "Content-Type": register.contentType }).end(await register.metrics());
    }
  });
  server.on("error", (error) => warn(`no metrics page on port ${port}: ${error.message}. Set METRICS_PORT.`));
  server.listen(port, process.env.METRICS_HOST ?? "127.0.0.1");
  server.unref();
}
