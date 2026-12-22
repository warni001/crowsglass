# Crew deployment visualizer — future-state plan (shelved Dec 22, 2026)

## Purpose
Realtime visualization of a deployed agent crew: topology diagram of
containers/jobs/roles reflecting actual instantiation (replicas, scale
state, active stage), click any node for its internal logging formatted
for readability. General tool other people could use, not Varsity-only.

## Decisions made Dec 22, 2026
- Runs on the viewer's Mac (John is the viewer); local backend, own
  cloud login, no shipped credentials, localhost only.
- Frontend replaceable: vanilla HTML/CSS/SVG first, nicer framework
  later without backend rework.
- Modular: state poller, log query, log parser/formatter, event bus,
  transport are separate modules behind small interfaces.
- Streaming push to browser: SSE first (stdlib, auto-reconnect);
  websocket only if browser-to-server commands arrive. Transport
  module swappable.
- Event bus: asyncio queues in-process first (stdlib, objects not
  bytes). ZeroMQ is the upgrade path if multi-process/multi-machine
  collectors or other-people distribution becomes real: brokerless
  pub/sub, conceptually RabbitMQ/Kafka/TIBCO family, bytes on wire so
  JSON schema + versioning become our problem. Bus interface hides
  implementation either way.
- Everything config-defined: container architecture, cloud platform,
  log formatting. Engine renders whatever config describes.

## Config schema sketch
One TOML/YAML file per deployment:
- platform adapter name + connection params (azure-container-apps
  first; adapter interface: list_nodes, node_state, query_logs)
- nodes: id, kind (app/job/role/queue/store), label, platform ref,
  log selector (query template), parser name
- edges: from, to, label (topology rendering + flow highlight)
- roles: model/effort display, stage names mapping to log markers
- parsers: named regex/field extraction + highlight rules (cost,
  error, stage) for readable log formatting
- poll intervals per source; realtime tolerance declared, not assumed

## Modules
1. config loader + validation (fail loud, named errors)
2. platform adapters (Azure via az CLI first; SDK later if CLI slow)
3. pollers publishing state/log events to bus
4. event bus (asyncio; ZeroMQ adapter behind same interface)
5. log parser/formatter registry (config-named)
6. transport (SSE; websocket adapter later)
7. frontend (vanilla SVG topology; framework swap later)

## Current prototype
~/workspace/crew-viz/server.py + index.html: stdlib, VM-run, hardcoded
Varsity nodes, az subprocess, 15s poll, click-for-logs, cost/error
highlight. Verified live Dec 22, 2026. Throwaway proof, not the engine.

## Shelved until
John says build. Prerequisite order: config schema, bus interface,
Azure adapter, transport, frontend. Ponytail throughout; no module
exists before its consumer.
