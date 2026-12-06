# Architecture

Bolo is a voice-to-voice Knowledge & Decision Agent for field and support teams.
Speak in Hindi, Kannada, Tamil or a mix with English; get a spoken, sourced
answer from one approved knowledge base; confirm by voice to raise a ticket or
log a device fault.

## Flow

```
Browser (web/)                 Backend (src/voice_agent/)               Google
┌──────────────┐  WebSocket   ┌───────────────────────────┐  Live API  ┌────────┐
│ mic 16 kHz   │─────────────▶│ live/  session bridge     │───────────▶│ Gemini │
│ speaker 24k  │◀─────────────│        tool dispatch      │◀───────────│ Live   │
│ transcript   │              │        answering+verifier │            └────────┘
│ sources      │              │                           │  text + embeddings
└──────────────┘              │ kb/        retrieval (RAG)│───────────▶ Gemini
                              │ ticketing/ mock REST API  │
                              └───────────────────────────┘
                                 knowledge/entries/*.md  (approved, versioned in Git)
```

1. The browser streams microphone audio to `/ws/live`; the bridge relays it to a Gemini Live session.
2. For any factual question the Live model must call `answer_from_knowledge`.
3. The tool retrieves passages from approved entries, a text model drafts an answer from those passages only, and a verifier checks every claim against them.
4. Verified: the answer and its sources go back to the Live model, which speaks it in the user's language. Not verified or nothing retrieved: the agent says it does not know and the question is logged as a content gap.
5. For actions, the agent reads the details back, waits for an explicit yes, then calls the mock ticketing API.

## Components and ownership

| Path | Responsibility |
| --- | --- |
| `knowledge/entries/` | Approved knowledge entries drawn from documents, resolved tickets, wiki pages and chat threads (see [contracts.md](contracts.md)) |
| `knowledge/drafts/` | Captured tips awaiting review; never indexed |
| `src/voice_agent/contracts.py` | Shared models and interfaces |
| `src/voice_agent/config.py` | Settings from environment / `.env` |
| `src/voice_agent/genai_client.py` | The one place a Gemini client is created (Vertex AI or API key) |
| `src/voice_agent/kb/` | Entry loading, validation, chunking, embeddings, vector index, gaps, tips |
| `src/voice_agent/ticketing/` | Mock ticketing store and REST routes |
| `src/voice_agent/workflows/` | Plan engine for multi-step actions, entitlement from facts, slot checks, mock operations systems, audit log |
| `src/voice_agent/live/` | Gemini Live bridge, tools, system prompt, answering and verifier |
| `src/voice_agent/app.py` | FastAPI app wiring everything together |
| `web/` | Static browser client (no build step) |
| `scripts/` | `validate_kb.py`, `build_index.py` |
| `tests/` | One folder per component |
| `data/` | Runtime files (vector index, ticket database); git-ignored |

Components depend on `contracts.py`, `config.py` and `genai_client.py` only, never on each other. `app.py` is the one place they meet. The one exception: `live/` calls `workflows/`, because every write the agent makes goes through the plan engine.

## Actions: the model proposes, the server decides

The Live model fills slots and speaks. Everything else is plain Python in `workflows/`, with no model call:

- **Plan** (`propose_plan`): slots are checked against the records (a serial against the asset register, a fault code against the knowledge base), entitlement is worked out from dated facts, and the server writes the one sentence to read back. Nothing is saved.
- **Confirm**: `execute_plan` runs only if the confirmation gate (`live/confirmation.py`) saw the agent speak and then the user agree to exactly that plan. A changed slot is a new plan and needs a new yes.
- **Execute** (`workflows/engine.py`): steps run in order, each under an idempotency key, so a repeat or a retry returns the stored result. If a critical step fails, finished steps are undone newest first (the ticket is cancelled, the part and the slot released). If an optional step fails, the plan ends `partial` and the ticket carries a note. The clinic is messaged last, so it is never told about something that was undone.
- **Audit** (`workflows/audit.py`): a create-only, hash-chained log per plan, citing the knowledge entries and versions each decision used.

Tickets and plain fault logs take the same path as one-step plans. The asset register, parts stock, engineer diary and SMS outbox are mocks (`workflows/backends.py`) stored through one small document store that runs on SQLite and on Firestore.

Not built yet: the `rma` and `consumables_reorder` workflows, roles and supervisor approval, and a worker that sends the queued messages.

## Guardrails

- **Grounding:** answers come only from retrieved, approved passages.
- **Verification before speech:** a second model pass checks the draft answer against the passages.
- **Honest unknowns:** no passage or failed verification means "I don't know" plus a logged gap.
- **Provenance:** every answer carries entry id, title, version and origin system (document, ticket, wiki or chat), shown in the client.
- **Confirmed actions:** tickets, fault logs and plans need a spoken read-back and an explicit yes, checked by the server.
- **Deterministic entitlement:** warranty, plan cover and charges come from versioned facts and dates, never from the model or from prose.
