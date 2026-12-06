title: HTTP API implementing the OpenAPI contract
labels: feature,agent-ready,day-2
milestone: Day 2
---
**Goal:** a local server exposing `/search`, `/entry/{id}`, `/health` exactly as `openapi/search-api.yaml`. Framework: use whatever the spikes did not rule out; default to the simplest option you can run offline.

**Acceptance criteria**
- Responses validate against the OpenAPI schemas (add a contract test that checks them).
- `as_of` defaults to today; invalid dates return 422.
- `/entry/{id}` returns 404 for unknown or not-yet/no-longer eligible entries.
- Starts with one command documented in the README.
- The voice-agent teammate can call it: include a `curl` example for each endpoint in `docs/API-EXAMPLES.md`.
