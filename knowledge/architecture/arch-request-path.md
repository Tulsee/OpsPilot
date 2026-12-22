---
doc_id: arch-request-path
revision: 1
status: approved
services: [gateway, orders, payments]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: lab-maintainer
source: fictional-lab-architecture
---
# Order request path

## Call chain
The gateway accepts POST /orders and forwards it to orders. Orders waits in a bounded queue,
validates the body, acquires a simulated pool connection, runs one simulated statement and then
calls payments at POST /authorize.

## Failure propagation
A payments failure becomes HTTP_502 at orders and again at the gateway. A pool timeout becomes
HTTP_503 at orders and HTTP_502 at the gateway. Latency adds up along the chain, so the gateway
shows the sum of every stage below it.
