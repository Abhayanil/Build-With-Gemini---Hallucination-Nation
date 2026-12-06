# Contracts between components

Python interfaces live in [`src/voice_agent/contracts.py`](../src/voice_agent/contracts.py).
This page covers the two contracts that are not Python: the knowledge entry file
format and the browser WebSocket protocol.

## Knowledge entry (Open Knowledge Format)

One Markdown file per entry under `knowledge/entries/<category>/<id>.md`:

```markdown
---
id: pm-kisan-eligibility
title: PM-KISAN eligibility rules
version: 1.2.0
status: approved          # draft | approved | retired
language: en
category: scheme          # product | pricing | scheme | troubleshooting | policy
source_type: document     # document | ticket | wiki | chat (default: document)
source_ref: TKT-2291      # optional id or link in the origin system
tags: [eligibility, farmers]
owner: schemes-team
approved_by: a.sharma
updated: 2026-11-20
effective_from: 2026-10-01   # optional: first day the entry applies
effective_to: 2026-12-31     # optional: last day the entry applies
generated_from: okf-poc/kb/pricing_scheme/price.md   # only on entries synced from OKF
---

Body in Markdown. Use `##` headings; retrieval chunks on them.
```

Rules:

- `id` equals the file name without `.md` and is unique.
- Only `status: approved` entries are indexed and can be spoken.
- `approved_by` is required when `status` is `approved`.
- A content change bumps `version`. Git history plus pull-request review is the approval gate.
- `source_type` records which enterprise system the knowledge came from. Tickets, wiki pages and chat threads are reviewed and approved like documents before they can be spoken.
- Captured tips are written to `knowledge/drafts/` with `status: draft` and never indexed.
- An approved entry with `effective_from` / `effective_to` is spoken only on the days inside
  that window. A new price list can be approved ahead of time and takes over on its start date.

### Entries that come from the OKF knowledge base

`okf-poc/kb` is the source of truth for the entries it holds. `scripts/sync_okf.py` writes
each one here as a generated file, marked with `generated_from`, with the OKF facts in a
"Facts" section so exact values reach the answer. Do not edit a generated file: change the OKF
entry and run the sync again.

```bash
uv run python scripts/sync_okf.py           # write the changes, then rebuild the index
uv run python scripts/sync_okf.py --check   # exit 1 if the two have drifted (runs in CI and in the tests)
```

| OKF | Agent entry |
| --- | --- |
| `type` | `category`: product_spec to product, warranty to policy, troubleshooting to troubleshooting, pricing_scheme to scheme (if it has a `scheme_name` fact) or pricing |
| `status` | approved to approved, draft to draft, superseded or deprecated to retired |
| `version` N | `version` N.0.0 |
| `source.doc`, `source.section` | `source_ref` as `doc#section` |
| `effective_from`, `effective_to` | same keys; `updated` is `effective_from` |
| `facts` | "Facts" section in the body, raw value and unit |

Entries without `generated_from` are written by the team and the sync never touches them.

## Browser WebSocket protocol

Endpoint: `GET /ws/live` (WebSocket).

### Client to server

| Frame | Payload |
| --- | --- |
| text | `{"type": "start", "language": "hi"}`. First frame. `language` is a hint: `hi`, `kn`, `ta`, `en` or `auto`. |
| binary | Microphone audio: raw PCM, 16-bit little-endian, mono, 16 kHz. Any chunk size. |
| text | `{"type": "text", "text": "..."}`. Typed question (debugging aid). At most 500 characters; a longer one is dropped and answered with a `notice`. |
| text | `{"type": "confirm", "id": "...", "accept": true \| false}`. The Confirm or Cancel button for the open proposal with that id. |
| text | `{"type": "end"}`. Close the session. |

### Server to client

| Frame | Payload |
| --- | --- |
| text | `{"type": "ready", "session_id": "..."}`. Session is live; start streaming audio. |
| binary | Agent audio: raw PCM, 16-bit little-endian, mono, 24 kHz. |
| text | `{"type": "transcript", "role": "user" \| "agent", "text": "...", "final": false}`. `text` is an incremental chunk: append it to the current utterance for that role until `final` is true. |
| text | `{"type": "interrupted"}`. User barged in; the client must drop queued audio at once. |
| text | `{"type": "turn_complete"}` |
| text | `{"type": "tool", "name": "...", "status": "started" \| "done" \| "failed"}` |
| text | `{"type": "sources", "sources": [{"entry_id", "title", "version", "path", "source_type", "source_ref"}]}` |
| text | `{"type": "confirm", "id": "...", "kind": "ticket" \| "fault" \| "fault_to_visit", "details": {...}, "say_as": {...}, "expires_in": 120}`. The agent proposes a write. Nothing is saved until the user says yes or the browser answers with a `confirm` frame. A new `confirm` replaces the previous one. For a ticket or fault, `details` is the record to be saved; `say_as` (faults only) gives `device_id` and `fault_code` in the short groups the agent reads back, e.g. `"P12, 48, 39, 01"`. Any other `kind` is a workflow plan and `details` is the plan card below. |
| text | `{"type": "confirm_done", "id": "...", "outcome": "confirmed" \| "declined" \| "expired" \| "replaced"}`. That proposal is closed. `replaced`: the plan changed and no longer matches the card. |
| text | `{"type": "plan_step", "plan_id": "PLN-0001", "step": "create_ticket", "status": "started" \| "done" \| "failed" \| "compensated", "ref": "TKT-0001", "detail": "..."}`. Progress of a confirmed plan, one frame as each step starts and one as it ends. `compensated`: a step that was done and then undone because a later one failed. `ref` and `detail` are present when there is something to show. |
| text | `{"type": "action", "kind": "ticket" \| "fault" \| "plan", "record": {...}}`. A confirmed action was taken. For `plan`, `record` is `{id, workflow, title, status: "done" \| "partial" \| "failed", results: [{step, status, ref, detail}], say, created_at}`. |
| text | `{"type": "gap", "question": "..."}`. An unanswered question was logged. |
| text | `{"type": "notice", "message": "..."}`. Something the user should see; the session carries on. |
| text | `{"type": "error", "message": "..."}`. Sent before the server closes the socket on a failure. |

Plan card (`details` of a `confirm` frame for a workflow):

```json
{
  "title": "Engineer visit for P12-483901",
  "fields": [{"label": "Device", "value": "P12-483901", "say_as": "P12, 48, 39, 01"}],
  "steps": [{"name": "reserve_part", "summary": "reserve battery pack BP-52", "chargeable": true}],
  "charges": [{"label": "part BP-52", "inr": 2900}],
  "chargeable_inr": 2900,
  "labour_quote_needed": true,
  "reasons": ["the 12-month battery warranty ended on 14 March 2026"],
  "sources": [{"entry_id": "warranty-policy", "version": "2.0.0", "title": "..."}],
  "readback": "For P12, 48, 39, 01 at Sharma Clinic: I will ..."
}
```

## Agent tools (Live model function calls)

| Tool | Purpose |
| --- | --- |
| `answer_from_knowledge(question)` | Retrieve, synthesise and verify. Returns a `GroundedAnswer`. The model speaks only this answer, in the user's language, or says it does not know. |
| `create_ticket(summary, description, customer, priority)` | Only after a spoken read-back and an explicit yes. |
| `log_device_fault(device_id, fault_code, description, location)` | Only after a spoken read-back and an explicit yes. The serial and fault code are checked against the records first; a mismatch returns `{"status": "invalid_details", "invalid_slots": [{name, heard, candidates, say_as}]}` and proposes nothing. |
| `propose_plan(workflow, slots, plan_id?)` | Plan a multi-step job (`fault_to_visit`). Saves nothing. Returns `{plan_id, status: "collecting" \| "awaiting_confirmation", missing_slots, invalid_slots, steps, entitlement, readback, sources}`. Called again with the same `plan_id` as slots are learned. |
| `execute_plan(plan_id)` | Run the plan. Refused with `{"status": "not_confirmed"}` unless the server saw the read-back and then the user's yes to exactly this plan. Returns `{status: "done" \| "partial" \| "failed", results, say}`. |
| `cancel_plan(plan_id)` | Drop a plan that has not run. |
| `get_status(ref)` | `{kind, ref, status, summary}` for a `TKT-`, `FLT-`, `PLN-`, `RSV-`, `VIS-` or `NTF-` id. |
| `capture_tip(text)` | Save a spoken tip as a draft entry for review. |

Unanswered questions are logged as content gaps inside `answer_from_knowledge`, not by a separate tool.

## Facts for decisions

`scripts/sync_okf.py` also writes `knowledge/compiled/facts.json`: every OKF entry's facts as
typed values. `--check` fails if it is out of step, like a generated entry.

```json
{"entry_id": "warranty-vireo-ecg-3-v2", "version": "1.0.0", "title": "...", "type": "warranty",
 "entity": "vireo-ecg-3", "status": "approved", "effective_from": "2026-10-01",
 "effective_to": null, "facts": {"warranty_months": 12, "battery_warranty_months": 6}}
```

Entitlement (`src/voice_agent/workflows/entitlement.py`) reads its numbers only from these
records, picked by date: warranty terms as of the invoice date, service plan terms as of the
plan's start. Hand-written entries have no OKF facts yet, so their numbers are mirrored in
`src/voice_agent/workflows/facts_seed.json`, in the same record shape; a test fails if a seed
record's version or numbers differ from its entry. A record in `facts.json` replaces a seed
record with the same `entry_id`.

## Workflow REST routes (read-only)

| Route | Returns |
| --- | --- |
| `GET /api/plans/{plan_id}` | The stored plan: slots, steps, status, results. |
| `GET /api/audit?plan_id=PLN-0001` | `{plan_id, intact, events}`: the plan's audit events, oldest first, and whether the hash chain is unbroken. Each event has `event_id, ts, plan_id, event, prev_hash, hash` and, where they apply, `step, idempotency_key, request_hash, outcome_ref, kb_sources, confirm_utterance, session_id, detail`. |
| `GET /api/status/{ref}` | The same lookup as the `get_status` tool. |
| `PATCH /api/tickets/{ticket_id}` | Body `{"status": "open" \| "cancelled", "note": "..."}`. Tickets are cancelled, never deleted. |

No route executes a plan: that needs the voice session's confirmation gate.
