import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { copyFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const run = (file, args, env = {}) =>
  spawn(process.execPath, ["--require", file, ...args], { cwd: root, env: { ...process.env, ...env } });

test("measures requests, queries and calls of an unchanged service", { timeout: 60_000 }, async (t) => {
  const child = run("./opspilot-auto.cjs", ["test/app.mjs"], { METRICS_PORT: "9479", METRICS_TOKEN: "secret" });
  t.after(() => child.kill());
  const port = await new Promise((done, fail) => {
    child.stdout.once("data", (text) => done(Number(text)));
    child.once("exit", (code) => fail(new Error(`stopped with ${code}`)));
  });
  assert.equal((await fetch(`http://127.0.0.1:${port}/orders/7`)).status, 200);
  assert.equal((await fetch(`http://127.0.0.1:${port}/orders/8`)).status, 200);
  assert.equal((await fetch(`http://127.0.0.1:${port}/break`)).status, 500);

  assert.equal((await fetch("http://127.0.0.1:9479/metrics")).status, 401);
  const page = await fetch("http://127.0.0.1:9479/metrics", { headers: { authorization: "Bearer secret" } });
  const text = await page.text();
  assert.match(text, /http_requests_total\{route="\/orders\/:id",status="200"\} 2/);
  assert.match(text, /http_requests_total\{route="\/break",status="500"\} 1/);
  assert.match(text, /db_query_duration_seconds_count 2/);
  assert.match(text, /dependency_requests_total\{dependency="127\.0\.0\.1:\d+",status="503"\} 2/);
  assert.doesNotMatch(text, /orders\/7/);
});

test("a missing package does not stop the application", { timeout: 60_000 }, async () => {
  const folder = mkdtempSync(path.join(tmpdir(), "opspilot-"));
  const copy = path.join(folder, "opspilot-auto.cjs");
  copyFileSync(path.join(root, "opspilot-auto.cjs"), copy);
  const child = run(copy, ["-e", "console.log('still runs')"]);
  let out = "", err = "";
  child.stdout.on("data", (x) => (out += x));
  child.stderr.on("data", (x) => (err += x));
  assert.equal(await new Promise((done) => child.once("close", done)), 0);
  assert.match(out, /still runs/);
  assert.match(err, /metrics are off/);
});
