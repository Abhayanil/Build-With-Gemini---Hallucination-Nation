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
| text | `{"type": "confirm", "id": "...", "kind": "ticket" \| "fault" \| "fault_to_visit" \| "rma" \| "consumables_reorder", "details": {...}, "say_as": {...}, "expires_in": 120}`. The agent proposes a write. Nothing is saved until the user says yes or the browser answers with a `confirm` frame. A new `confirm` replaces the previous one. For a ticket or fault, `details` is the record to be saved; `say_as` (faults only) gives `device_id` and `fault_code` in the short groups the agent reads back, e.g. `"P12, 48, 39, 01"`. Any other `kind` is a workflow plan and `details` is the plan card below. |
| text | `{"type": "confirm_done", "id": "...", "outcome": "confirmed" \| "declined" \| "expired" \| "replaced"}`. That proposal is closed. `replaced`: the plan changed and no longer matches the card, or it can no longer be done at all (a `plan_refused` frame follows). |
| text | `{"type": "plan_refused", "plan_id": "PLN-0001", "workflow": "rma", "reasons": ["delivered 629 days ago, past the 10-day return window"], "sources": [{"entry_id", "version", "title"}]}`. The request cannot be done as asked, for the reasons given; nothing was saved and there is no card to confirm. Sent each time `propose_plan` returns `rejected`. |
| text | `{"type": "plan_step", "plan_id": "PLN-0001", "step": "create_ticket", "status": "started" \| "done" \| "failed" \| "compensated", "ref": "TKT-0001", "detail": "..."}`. Progress of a confirmed plan, one frame as each step starts and one as it ends. `compensated`: a step that was done and then undone because a later one failed. `ref` and `detail` are present when there is something to show. No `plan_step` frames are sent for a plan that goes to `pending_approval`: its steps run later, on the server, when it is approved. |
| text | `{"type": "action", "kind": "ticket" \| "fault" \| "plan", "record": {...}}`. A confirmed action was taken. For `plan`, `record` is `{id, workflow, title, status: "done" \| "partial" \| "failed" \| "pending_approval", results: [{step, status, ref, detail}], say, created_at}`. With `pending_approval` nothing has been done yet: `results` is empty and `record.approval` is `{reason, approver_role, requested_at}`. The outcome can be read later from `GET /api/plans/{id}`. |
| text | `{"type": "gap", "question": "..."}`. An unanswered question was logged. |
| text | `{"type": "lookup_failed", "question": "..."}`. The lookup itself broke (for example the text model did not answer in time), so nothing was checked and nothing was logged as a gap. |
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

Every card has `title`, `fields`, `steps`, `charges`, `chargeable_inr`, `reasons`, `sources`
and `readback`. Fields that only some cards have:

| Field | On | Meaning |
| --- | --- | --- |
| `labour_quote_needed` | `fault_to_visit` | Labour is chargeable and no rate is on record, so it will be quoted. |
| `amount_to_be_quoted` | `rma` | True for a refund: the amount is not on record. The card never shows a refund figure; a field labelled "Refund" says "To be quoted" and gives the restocking fee percentage if one applies. |
| `lines` | `consumables_reorder` | `[{part, name, qty, unit_inr, line_inr, say_as, stock: "in stock" \| "backorder likely"}]`. Prices are from the knowledge base. |
| `total_excludes` | `consumables_reorder` | `["delivery", "taxes"]`: `chargeable_inr` is the items only; the knowledge base has no delivery or tax figure, so those are to be quoted. |
| `approval` | any plan that needs sign-off | `{required: true, reason, approver_role: "supervisor"}`. Show it before the user confirms: after their yes the plan waits for an approver and nothing is done until then. |

## Agent tools (Live model function calls)

| Tool | Purpose |
| --- | --- |
| `answer_from_knowledge(question, as_of?)` | Retrieve, synthesise and verify. Returns a `GroundedAnswer`. The model speaks only this answer, in the user's language, or says it does not know. `as_of` (`YYYY-MM-DD`, optional) is the date the answer must be valid for; left out, it is today in India. The system prompt states today's date so the model can turn "from January" into a date. A value that is not a date fails the call instead of being answered for today. |
| `create_ticket(summary, description, customer, priority)` | Only after a spoken read-back and an explicit yes. |
| `log_device_fault(device_id, fault_code, description, location)` | Only after a spoken read-back and an explicit yes. The serial and fault code are checked against the records first; a mismatch returns `{"status": "invalid_details", "invalid_slots": [{name, heard, candidates, say_as}]}` and proposes nothing. |
| `propose_plan(workflow, slots, plan_id?)` | Plan a multi-step job: `fault_to_visit`, `rma` or `consumables_reorder` (see [Workflows](#workflows)). Saves nothing. Returns `{plan_id, status: "collecting" \| "awaiting_confirmation" \| "rejected", missing_slots, invalid_slots, steps, readback, sources}`, plus `entitlement` (visits), `eligibility` (returns), `refused_reasons` (when `rejected`) and `approval` (when the plan needs sign-off). Called again with the same `plan_id` as slots are learned. For a plan that has already run or is with an approver it returns that plan's outcome instead. |
| `execute_plan(plan_id)` | Run the plan. Refused with `{"status": "not_confirmed"}` unless the server saw the read-back and then the user's yes to exactly this plan. Returns `{status: "done" \| "partial" \| "failed" \| "pending_approval", results, say}`. `pending_approval`: the yes was recorded, nothing has been done, and the plan waits for an approver (see [Sign-off](#sign-off)). |
| `cancel_plan(plan_id)` | Drop a plan that has not run, including one waiting for approval. |
| `get_status(ref)` | `{kind, ref, status, summary}` for a `TKT-`, `FLT-`, `PLN-`, `RSV-`, `VIS-`, `NTF-`, `RMA-`, `PCK-` or `ORD-` id. A reservation whose hold has run out reads `expired`. |
| `capture_tip(text)` | Save a spoken tip as a draft entry for review. |

Unanswered questions are logged as content gaps inside `answer_from_knowledge`, not by a separate tool.
The model has no tool that approves a plan.

## Workflows

Code: `src/voice_agent/workflows/` (`registry.py`, `rma.py`, `reorder.py`, listed in
`catalog.py`). The model fills slots; the server checks them, decides, and writes the
read-back. Derived values (clinic, charges, decision, totals) cannot be sent by the model:
unknown slots and anything starting with `_` are dropped.

| Workflow | Slots from the model | Steps, in order |
| --- | --- | --- |
| `fault_to_visit` | `serial`, `fault_code`, `symptom`, `part`, `preferred_window`, `customer_consent` | `log_fault`, `check_entitlement`, `create_ticket`, `reserve_part`\*, `book_visit`\*, `notify_clinic` |
| `rma` | `serial`, `reason` (`doa` \| `faulty` \| `unwanted`), `box_and_accessories_kept`, `sealed_box`, `pickup_window` | `check_entitlement`, `create_ticket`, `create_rma`, `reserve_replacement`\* (replacements only), `schedule_pickup`\*, `notify_clinic` |
| `consumables_reorder` | `clinic_id` (id or name) or `serial`, `items: [{part_number, qty}]`, `delivery_address` | `price_lookup`, `check_stock`\*, `create_order`, `notify_clinic` |

\* not critical: if it fails the plan carries on and ends `partial`, with a note on the
ticket. If any other step fails, the completed steps are undone newest first (ticket
cancelled, return voided, order cancelled, holds and bookings released) and the plan ends
`failed`. `notify_clinic` is always last, so a clinic is never told about something that was
then undone.

Where the numbers come from:

- **Returns.** `entitlement.check_return` reads the return policy's facts and the delivery
  date on the asset register (the model cannot supply a date): replacement within `doa_days`
  if the box and accessories were kept; refund within `return_days`, in full if still sealed,
  less `restocking_fee_percent` if opened; no refund on a subsidy device. `faulty` is judged
  by the dead-on-arrival rule, because the policy has no other rule for replacing a device.
  A request the policy does not allow comes back `rejected` with the reasons. A device with
  a return already open is refused too. Eligibility is judged on the day the request is
  confirmed, so a plan is not refused because the window closed while it waited for approval.
- **Refund amount.** Not on record (the register does not hold what was paid), so it is never
  stated: the read-back says "amount to be quoted" and gives only the fee percentage.
- **Order prices.** From the consumables facts, as of today. `price_lookup` prices the order
  again when it runs; if the total differs from the one read back, nothing is ordered.
- **Delivery and tax on an order.** Not in the knowledge base. The total is given "before
  delivery and taxes" and those are said to be quoted.
- **Engine settings, not knowledge:** at most 50 of one part per order, the 72-hour part
  hold, the ticket priority of a return (medium), and the sign-off limits below.

Plan statuses: `collecting`, `rejected` (cannot be done as asked; the slots can still be
corrected), `awaiting_confirmation`, `pending_approval`, `executing`, then one of `done`,
`partial`, `failed`, `cancelled`, `declined`.

### Sign-off

Some plans need a second person. From the role table of the design:

| Plan | Needs a supervisor's approval when the requester is |
| --- | --- |
| `rma` ending in a refund | anyone but a supervisor |
| `consumables_reorder` above Rs 20,000 | a field engineer |
| everything else | nobody |

Such a plan says so in its read-back and on its card. After the user's yes, `execute_plan`
records the yes and parks the plan as `pending_approval`; no step runs. An approver then
approves it (the steps run) or declines it (the plan ends `declined`).

**There is no sign-in, so this is not access control.** Every session acts as one
placeholder requester, `demo-user`, in the role set by `DEMO_ACTOR_ROLE` (default
`field_engineer`); every decision is recorded under one placeholder approver,
`demo-supervisor`. Both are stored with `verified: false`, and approval events in the audit
log carry `identity_verified: false`.

Enforced in code, whoever is asking:

- a plan that needs sign-off never runs without a recorded approval, and can only become
  `pending_approval` through the confirmation gate (the user's yes to exactly that plan);
- only a plan in `pending_approval` can be approved or declined; it cannot be changed while
  it waits;
- the approver's role must be `supervisor` and the approver's id must differ from the
  requester's;
- a plan gets one decision, even if two are attempted at once.

Not enforced: that the requester or the approver is who the record says, or that the role
in `DEMO_ACTOR_ROLE` is true of the person speaking.

The approver's interface is a command run on the server, not a web route:

```bash
uv run python -m voice_agent.workflows.approvals list
uv run python -m voice_agent.workflows.approvals approve PLN-0007 --note "ok"
uv run python -m voice_agent.workflows.approvals decline PLN-0007 --reason "too many"
```

It is not a route because an approval makes a plan run, and without sign-in a route would
let anyone who can open the site run it. Approving therefore takes access to the server and
its database. `GET /api/approvals` shows what is waiting, read-only. A plan has no approval
deadline: it waits until someone decides or the requester cancels it.

### Later work: part holds and the outbox

`PlanEngine.sweep()` does two things, both timed by the engine's clock:

- **Part holds.** A part reserved for an engineer visit is held for 72 hours
  (`reservations.expires_at`). After that the sweep sets the reservation to `expired`, puts
  the unit back in stock, adds a note to the ticket and a `hold_expired` event to the plan's
  audit log. The same check runs whenever a part is reserved, so stock whose hold has run out
  is never refused to the next request, and `get_status` reports `expired` from the moment
  the hold runs out. Stock allocated to an order or a replacement device does not expire.
- **Outbox.** `notify_clinic` only queues a row. The sweep sends each queued row once: a try
  is claimed first, so two workers do not both make it. A failed try leaves the row `queued`
  with `next_attempt_at` (60 s, doubling); after 5 tries it is `failed`. A sent row has
  `sent_at` and `sent_via`. The sender in this repo is a demo sender: **no message leaves the
  server**, and the row says `sent_via: "demo (nothing left the server)"`.

The app runs the sweep every `OPS_SWEEP_SECONDS` (default 60; 0 turns it off).
`uv run python -m voice_agent.workflows.worker` does one pass, for a scheduler to call where
the app only gets CPU while it serves a request.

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
| `GET /api/plans/{plan_id}` | The stored plan: `workflow, slots, steps, status, hash, readback, sources, results, say, session_id, created_at, confirmed_at, finished_at`, plus `actor: {id, role, verified}` (who asked), `approval` (`null`, or `{required, reason, approver_role, state: "not_requested" \| "pending" \| "approved" \| "declined", requested_at, decided_by, decided_at, note}`) and `refused` (the reasons, for a `rejected` plan). |
| `GET /api/audit?plan_id=PLN-0001` | `{plan_id, intact, events}`: the plan's audit events, oldest first, and whether the hash chain is unbroken. Each event has `event_id, ts, plan_id, event, prev_hash, hash` and, where they apply, `step, idempotency_key, request_hash, outcome_ref, kb_sources, confirm_utterance, session_id, detail, actor, role, approval_needed, identity_verified`. |
| `GET /api/status/{ref}` | The same lookup as the `get_status` tool. |
| `GET /api/approvals` | `{identity_verified: false, note, approver: {id, role, verified}, pending: [{plan_id, workflow, readback, reason, requested_by, requested_at, steps, sources}]}`: the plans waiting for sign-off, oldest first. It shows them; it cannot decide them. |
| `GET /api/outbox` | `{messages: [{id, channel, to, template, payload, plan_id, status: "queued" \| "sent" \| "failed", attempts, created_at, sent_at, sent_via, next_attempt_at, last_error}]}`. `to` is masked to its last two digits. |
| `GET /api/workflows` | `{workflows: [{workflow, model_may_start, slots, steps: [{name, critical, can_be_undone}]}]}`. |
| `PATCH /api/tickets/{ticket_id}` | Body `{"status": "open" \| "cancelled", "note": "..."}`. Tickets are cancelled, never deleted. |

Audit events, in the order a plan can produce them: `refused` (a request the rules do not
allow, with the reasons and sources), `proposed`, `confirmed`, `approval_requested`,
`approved` or `declined`, then per step `step_attempt` and `step_done` or `step_failed`
(`notified` instead of `step_done` for `notify_clinic`), `compensated` for each step undone,
`cancelled`, and later `message_sent` or `message_failed` and `hold_expired`. A plan that
needed sign-off always shows `confirmed`, `approval_requested`, `approved` before its first
`step_attempt`.

No route executes a plan, and none approves one. A plan runs only after the voice session's
confirmation gate has seen the user's yes; one that needs sign-off also needs the approver's
decision, which is given on the server (see [Sign-off](#sign-off)).
