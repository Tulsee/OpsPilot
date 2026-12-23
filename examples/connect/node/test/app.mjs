// A small service that knows nothing about metrics.
import http from "node:http";
import net from "node:net";
import express from "express";
import pg from "pg";

// Speaks just enough of the PostgreSQL protocol to answer every query with "done".
const message = (type, body) => Buffer.concat([Buffer.from(type), Buffer.from([0, 0, 0, body.length + 4]), Buffer.from(body)]);
const ready = message("Z", "I");
const database = net.createServer((socket) => {
  let greeted = false;
  socket.on("error", () => {});
  socket.on("data", (data) => {
    if (!greeted) {
      greeted = true;
      socket.write(Buffer.concat([message("R", [0, 0, 0, 0]), ready]));
    } else if (data[0] === 0x51) socket.write(Buffer.concat([message("C", "SELECT 0\0"), ready]));
  });
});
await new Promise((done) => database.listen(0, "127.0.0.1", done));
const pool = new pg.Pool({ host: "127.0.0.1", port: database.address().port, user: "x", database: "x" });

const other = http.createServer((req, res) => {
  res.statusCode = req.headers.traceparent ? 400 : 503; // no header may be added to outgoing calls
  res.end();
});
await new Promise((done) => other.listen(0, "127.0.0.1", done));

const app = express();
app.get("/orders/:id", async (req, res) => {
  await pool.query("select 1");
  await fetch(`http://127.0.0.1:${other.address().port}/`);
  res.json({ id: req.params.id });
});
app.get("/break", () => {
  throw new Error("test");
});
const server = app.listen(0, "127.0.0.1", () => console.log(server.address().port));
