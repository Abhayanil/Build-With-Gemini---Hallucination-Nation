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
facts: {list_price_inr: 38000}       # optional: exact values by key (number, true/false or text)
fact_units: {list_price_inr: INR}    # optional: the unit of a fact, by the same key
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
- "The day" is today in India (Asia/Kolkata) unless the question is about another date; see
  `as_of` under [Agent tools](#agent-tools-live-model-function-calls).
- When an entry used for an answer stops applying within 60 days, the entry that replaces it
  is looked up too, so the answer can add what changes and when: "38,000 now; 41,500 from
  1 January 2027". An entry that is not yet in force is never the whole answer.

### Search (Python)

`KnowledgeBase.search(query, *, top_k, category, whole_entries, as_of)` returns
`RetrievedChunk`s. `as_of` is a `datetime.date`; `None` means today in India. Each chunk, and
each `Source` built from it, carries the entry's `effective_from` and `effective_to` as ISO
dates, or `null` where the entry has no start or no end. Both fields are optional and default
to `null`, so code written before them keeps working.

Each chunk also carries the entry's typed `facts` (`{"list_price_inr": 38000}`: whole numbers
as `int`, `true`/`false` as `bool`) and `fact_units` (`{"list_price_inr": "INR"}`), both `{}`
for an entry without them or an index built before they existed. Code that decides something
reads a number from `facts`, never from the text. `Source.facts` holds the same values for
code in this process, but is left out of `model_dump`: it is in neither the
`answer_from_knowledge` tool result nor the `sources` frame, because only the verified answer
text may be spoken.

In the drafter and verifier prompts a passage with facts has them on its own line under the
header, `Facts: list_price_inr=38000 INR; in_stock=true`, and the drafter is told to take
numbers from that line as written and to say the unit.

`unsupported_numbers(answer, passages, day, question)` in `live/answering.py` is the
deterministic number guard, on when `VERIFIER_NUMBER_CHECK=true` (off by default). It refuses
a draft that states, in digits, a number that is in none of its cited passages (text, Facts
line, validity header), the day asked about, or the question. It can only refuse; a draft that
passes still needs the verifier. Because both can only refuse, it runs before the verifier:
the answers are the same as running it after, with one model call saved. The same value in
another form is not refused: `38,000`, `1,45,000`, `38000.00`, `1.45 lakh`, `38 thousand`,
or `2` where the passage says "two". A converted value is refused ("2 years" for 24 months).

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
| `entity` | a tag, and the first body line: `About: vireo-ecg-3` |
| `source.doc`, `source.section`, `source.page` | `source_ref` as `doc#section`, then ` (page N)` when the page is known |
| `effective_from`, `effective_to` | same keys |
| `approved_on` | `updated`; an entry without it uses `effective_from` |
| `facts` | "Facts" section in the body, raw value and unit; the same values typed in `facts` and `fact_units` |

Entries without `generated_from` are written by the team and the sync never touches them.

## Browser WebSocket protocol

Endpoint: `GET /ws/live` (WebSocket).

### Client to server

| Frame | Payload |
| --- | --- |
| text | `{"type": "start", "language": "hi", "profile": "noisy", "resume": "..."}`. First frame. `language` is a hint: one of the language codes in the web client's menu (`hi`, `kn`, `ta`, `en`, `mr`, `bn`, `ml`, `or`, `kok`, `bho`) or `auto`. `profile` is optional: `quiet`, `noisy` or `ptt` (hold-to-talk); without it the server uses `VOICE_PROFILE`. `resume` is optional: the latest `resumption` handle of a session whose connection dropped, to carry that conversation on. |
| binary | Microphone audio: raw PCM, 16-bit little-endian, mono, 16 kHz. Any chunk size. In the `ptt` profile, audio outside `activity_start` ... `activity_end` is dropped. |
| text | `{"type": "audio_end"}`. No audio follows until someone speaks again: the client's voice gate closed (when `ready` had `"vad_gate": true`), or the client began dropping audio because its uplink is backed up. The server tells the Live API the stream paused. Ignored in the `ptt` profile. |
| text | `{"type": "activity_start"}` and `{"type": "activity_end"}`. The hold-to-talk button went down or up; the audio between them is one utterance, and `activity_start` interrupts the agent. Ignored outside the `ptt` profile. |
| text | `{"type": "text", "text": "..."}`. Typed question; a session can be text only, with no audio sent. At most 500 characters; a longer one is dropped and answered with a `notice`. |
| text | `{"type": "confirm", "id": "...", "accept": true \| false}`. The Confirm or Cancel button for the open proposal with that id. |
| text | `{"type": "ping", "t": 1234.5}`. Round-trip probe for the client's network indicator. `t` is any number the client chooses. Answered with `pong`; it is not activity and is never passed to the model. |
| text | `{"type": "end"}`. Close the session. |

### Server to client

| Frame | Payload |
| --- | --- |
| text | `{"type": "ready", "session_id": "...", "max_seconds": 180, "profile": "auto" \| "quiet" \| "noisy" \| "ptt", "vad_gate": false}`. Session is live; start streaming audio. `max_seconds` is the time limit (`MAX_SESSION_SECONDS`) after which the server ends the session. `profile` is the one in force. `vad_gate` true asks the client to send audio only around speech and to say `audio_end` when it stops. |
| text | `{"type": "resumption", "handle": "..."}`. The newest handle for this conversation. Keep only the latest; send it as `resume` in `start` to come back after a dropped connection. |
| text | `{"type": "status", "state": "reconnecting" \| "resumed"}`. The server lost its connection to the model and is resuming the conversation; audio and typed text sent in between are not delivered. |
| text | `{"type": "holding"}`. A knowledge lookup started without the agent saying a holding phrase: the client plays a short tone until agent audio arrives. Sent only with `HOLDING_GUARD=tone`. |
| binary | Agent audio: raw PCM, 16-bit little-endian, mono, 24 kHz. |
| text | `{"type": "transcript", "role": "user" \| "agent", "text": "...", "final": false}`. `text` is an incremental chunk: append it to the current utterance for that role until `final` is true. |
| text | `{"type": "interrupted"}`. User barged in; the client must drop queued audio at once. |
| text | `{"type": "false_barge_in", "count": 2}`. The last `interrupted` was followed by 1.5 seconds without a word from the user (spoken, typed or a button), so it was probably a noise. `count` is the number of these in the session. After the first one the agent is asked to say "Sorry, go on", once per session (`FALSE_BARGE_IN_REPLY`). Never sent in the `ptt` profile. |
| text | `{"type": "pong", "t": 1234.5}`. Answer to `ping`, with the same `t` (`null` if it was not a number). |
| text | `{"type": "turn_complete"}` |
| text | `{"type": "tool", "name": "...", "status": "started" \| "done" \| "failed"}` |
| text | `{"type": "sources", "sources": [{"entry_id", "title", "version", "path", "source_type", "source_ref", "effective_from", "effective_to"}]}`. `effective_from` and `effective_to` are ISO dates (`"2026-12-31"`) or `null`; the page shows them as "valid until 31 Dec 2026", or "valid from ..." for an entry that has not started. |
| text | `{"type": "confirm", "id": "...", "kind": "ticket" \| "fault" \| "fault_to_visit", "details": {...}, "say_as": {...}, "expires_in": 120}`. The agent proposes a write. Nothing is saved until the user says yes or the browser answers with a `confirm` frame. A new `confirm` replaces the previous one. For a ticket or fault, `details` is the record to be saved; `say_as` (faults only) gives `device_id` and `fault_code` in the short groups the agent reads back, e.g. `"P12, 48, 39, 01"`. Any other `kind` is a workflow plan and `details` is the plan card below. |
| text | `{"type": "confirm_done", "id": "...", "outcome": "confirmed" \| "declined" \| "expired" \| "replaced"}`. That proposal is closed. `replaced`: the plan changed and no longer matches the card. |
| text | `{"type": "plan_step", "plan_id": "PLN-0001", "step": "create_ticket", "status": "started" \| "done" \| "failed" \| "compensated", "ref": "TKT-0001", "detail": "..."}`. Progress of a confirmed plan, one frame as each step starts and one as it ends. `compensated`: a step that was done and then undone because a later one failed. `ref` and `detail` are present when there is something to show. |
| text | `{"type": "action", "kind": "ticket" \| "fault" \| "plan", "record": {...}}`. A confirmed action was taken. For `plan`, `record` is `{id, workflow, title, status: "done" \| "partial" \| "failed", results: [{step, status, ref, detail}], say, created_at}`. |
| text | `{"type": "gap", "question": "..."}`. An unanswered question was logged. |
| text | `{"type": "notice", "message": "..."}`. Something the user should see; the session carries on. |
| text | `{"type": "notice", "code": "session_ending", "seconds_left": 30, "message": "..."}`. Sent once, 30 seconds before the time limit (not sent if the limit is 30 seconds or less). |
| text | `{"type": "error", "message": "..."}`. Sent before the server closes the socket on a failure and after `IDLE_CLOSE_SECONDS` without activity. A client must not reconnect after an `error`. |
| text | `{"type": "error", "code": "session_limit", "message": "..."}`. The time limit was reached; the socket closes next. An expected end, not a fault. |

### Voice profiles

The profile sets the Live API's turn detection (`RealtimeInputConfig`) for the session.

| Profile | Start / end sensitivity | Prefix padding | Silence that ends a turn | For |
| --- | --- | --- | --- | --- |
| `auto` | Live API defaults | default | default | The server default unless `VOICE_PROFILE` says otherwise |
| `quiet` | high / high | 100 ms | 600 ms | A desk or a headset |
| `noisy` | low / low | 300 ms | 900 ms | Clinics, workshops, roadsides: a cough does not interrupt, a pause while reading a serial does not end the turn |
| `ptt` | detection off | n/a | n/a | Hold-to-talk: the client marks each utterance |

### Speech settings

- **Voice locale.** `speech_config.language_code` is the hinted language's Indian locale
  (`hi-IN`, `kn-IN`, ...). `auto` sets no locale, so the voice is not pinned to one language while
  the agent follows what the user speaks. Konkani and Bhojpuri have no locale on the Live
  API and are left unset.
- **Transcription hints** (`TRANSCRIPTION_HINTS=true`, off by default). The input
  `AudioTranscriptionConfig` gets `language_codes` (the hinted locale and `en-IN`; for
  `auto` and languages without a locale `hi-IN`, `kn-IN`, `ta-IN`, `en-IN`) and
  `custom_vocabulary`: up to 100 terms from `knowledge/vocabulary.txt`, which
  `scripts/build_vocabulary.py` generates from the approved entries. Both fields exist in
  google-genai 3.7 and serialise for the Developer API and Vertex AI. Whether a given Live
  model accepts them has not been checked against the live service, which is why the
  setting is off by default: if the connection cannot be set up with them, the server
  retries once without them and the session carries on with plain transcription.

### Reconnecting

Two connections can drop, and each is resumed with the Live API's session resumption handle:

- **Server to model** (a `GoAway` before the model service recycles the connection, or a
  drop). The server opens a new connection with the latest handle, waiting 0.5, 1, 2, 4 and
  8 seconds between failed tries, and tells the browser with `status`. After a `GoAway` it
  moves between turns, so an answer is not cut off. The browser's socket stays open and the
  session keeps its id, its pending confirmation and its time limit.
- **Browser to server.** The browser reopens `/ws/live` with the same waits and sends the
  handle as `resume`. This is a new server session (new id, new time limit) on the same
  conversation: a confirmation that was pending is dropped, never saved.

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
| `answer_from_knowledge(question, as_of?)` | Retrieve, synthesise and verify. Returns a `GroundedAnswer`. The model speaks only this answer, in the user's language, or says it does not know. `as_of` (`YYYY-MM-DD`, optional) is the date the answer must be valid for; left out, it is today in India. The system prompt states today's date so the model can turn "from January" into a date. A value that is not a date fails the call instead of being answered for today. |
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

## Ticketing REST routes

| Route | Returns |
| --- | --- |
| `GET /api/tickets?limit=50&before=TKT-0042` | One page of tickets, newest first, as a JSON list. |
| `GET /api/faults?limit=50&before=FLT-0042` | One page of device faults, newest first, as a JSON list. |
| `GET /api/tickets/{id}`, `GET /api/faults/{id}` | One record, or 404. |
| `POST /api/tickets`, `POST /api/faults` | Create a record (201). |

Paging: `limit` is 1 to 200 and defaults to 50; anything else is a 422. When older records
remain, the response carries an `X-Next-Cursor` header holding the id of the last record on
the page; pass it as `before` to get the next page. No header means that was the last page.
A `before` that is not an id of that kind is a 400. The body is a plain list, as it was
before the routes were paged, so a client that ignores the header still works and sees the
newest 50.

## Workflow REST routes (read-only)

| Route | Returns |
| --- | --- |
| `GET /api/plans/{plan_id}` | The stored plan: slots, steps, status, results. |
| `GET /api/audit?plan_id=PLN-0001` | `{plan_id, intact, events}`: the plan's audit events, oldest first, and whether the hash chain is unbroken. Each event has `event_id, ts, plan_id, event, prev_hash, hash` and, where they apply, `step, idempotency_key, request_hash, outcome_ref, kb_sources, confirm_utterance, session_id, detail`. |
| `GET /api/status/{ref}` | The same lookup as the `get_status` tool. |
| `PATCH /api/tickets/{ticket_id}` | Body `{"status": "open" \| "cancelled", "note": "..."}`. Tickets are cancelled, never deleted. |

No route executes a plan: that needs the voice session's confirmation gate.
