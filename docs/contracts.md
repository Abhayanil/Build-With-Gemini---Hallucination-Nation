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

## Browser WebSocket protocol

Endpoint: `GET /ws/live` (WebSocket).

### Client to server

| Frame | Payload |
| --- | --- |
| text | `{"type": "start", "language": "hi"}`. First frame. `language` is a hint: `hi`, `kn`, `ta`, `en` or `auto`. |
| binary | Microphone audio: raw PCM, 16-bit little-endian, mono, 16 kHz. Any chunk size. |
| text | `{"type": "text", "text": "..."}`. Typed question (debugging aid). At most 500 characters; a longer one is dropped and answered with a `notice`. |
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
| text | `{"type": "action", "kind": "ticket" \| "fault", "record": {...}}`. A confirmed action was taken. |
| text | `{"type": "gap", "question": "..."}`. An unanswered question was logged. |
| text | `{"type": "notice", "message": "..."}`. Something the user should see; the session carries on. |
| text | `{"type": "error", "message": "..."}`. Sent before the server closes the socket on a failure. |

## Agent tools (Live model function calls)

| Tool | Purpose |
| --- | --- |
| `answer_from_knowledge(question)` | Retrieve, synthesise and verify. Returns a `GroundedAnswer`. The model speaks only this answer, in the user's language, or says it does not know. |
| `create_ticket(summary, description, customer, priority)` | Only after a spoken read-back and an explicit yes. |
| `log_device_fault(device_id, fault_code, description, location)` | Only after a spoken read-back and an explicit yes. |
| `capture_tip(text)` | Save a spoken tip as a draft entry for review. |

Unanswered questions are logged as content gaps inside `answer_from_knowledge`, not by a separate tool.
