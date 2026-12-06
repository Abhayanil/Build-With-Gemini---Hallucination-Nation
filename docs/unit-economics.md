# Unit economics

What one voice conversation costs, written as formulas over quantities the app measures,
so the numbers can be replaced with real ones.

**Read this first.** The Gemini prices in section 3 were checked against the Vertex AI
pricing page on 6 December 2026; the Cloud Run and Firestore prices were not, and stay
ASSUMPTIONS. Model prices change often, so check them again before quoting a figure.
Sections 4 and 5 were written before any measurement and use estimated quantities; section 8
has the measured token counts and section 9 the cost per answered question that follows
from them.

## 1. What is paid for

| Cost | Driver | Where in the code |
|---|---|---|
| Live voice model | Tokens of audio in and out, plus text tokens (system instruction, tool declarations, tool results, transcripts) | `src/voice_agent/live/session.py` |
| Text model | Two calls per answered lookup: draft, then verify | `GroundedAnswerer._pipeline` in `src/voice_agent/live/answering.py` |
| Embeddings, serving | One query embedding per lookup | `VectorIndex.query` in `src/voice_agent/kb/index.py` |
| Embeddings, index build | Every chunk of every approved entry, once per rebuild | `VectorIndex.rebuild`, run by `scripts/build_index.py` |
| Cloud Run | CPU and memory while a voice session (one long request) is open | `scripts/deploy.sh` |
| Firestore | One write per ticket, fault, unanswered question or tip, plus one read to pick the next ticket or fault number | `src/voice_agent/ticketing/firestore_store.py`, `src/voice_agent/kb/knowledge_base.py` |
| Image build | One Cloud Build run per deploy | `gcloud run deploy --source` in `scripts/deploy.sh` |

Facts about the current code that drive cost:

- The browser sends microphone audio for the whole session, silence included
  (`onMicChunk` in `web/app.js` sends every chunk). Audio-in seconds therefore equal
  session seconds, not speech seconds.
- A session is closed after `MAX_SESSION_SECONDS` (default 180), so that is the most one
  session can cost.
- A lookup that finds no passage scoring at least 0.62 stops after the embedding: no text
  call is made.
- The text calls run with thinking turned off (`thinking_budget=0`).
- When the Live model calls the lookup tool without speaking first, the bridge answers
  `lookup_started` and the model calls the tool a second time (`_Bridge._dispatch`). That
  is one extra model turn per lookup. The lookup itself runs once.

## 2. What the app logs

`src/voice_agent/live/usage.py` writes one JSON line per event to the logger
`voice_agent.usage` (to stdout when no logging is configured, which is the case on Cloud
Run). The lines carry counts, model names and the random session id. They never carry
questions, answers, transcripts, credentials or the project id.

| `kind` | When | Fields |
|---|---|---|
| `text_call` | After each draft or verify call | `session_id`, `model`, `reported`, `prompt_tokens`, `output_tokens`, `thoughts_tokens`, `cached_tokens`, `total_tokens` |
| `live_message` | For each Live server message that has `usage_metadata` | `session_id`, `model`, `prompt_tokens`, `response_tokens`, `tool_use_prompt_tokens`, `thoughts_tokens`, `cached_tokens`, `total_tokens`, `prompt_tokens_by_modality`, `response_tokens_by_modality` |
| `session_total` | Once, when a voice session ends (also after an error) | `session_id`, `live_model`, `duration_seconds`, `audio_in_seconds`, `audio_out_seconds`, `lookups`, `text_calls`, `text{...}` sums, `live_usage_messages`, `live{...}` sums, `live_last_total_tokens` |

The token fields are copied from the google-genai SDK (version 3.7.0 in `uv.lock`):
`GenerateContentResponseUsageMetadata` for text calls and `UsageMetadata` on
`LiveServerMessage` for the Live session. A count the service does not report is logged as
0; `reported: false` on a `text_call` means the response had no usage metadata at all.
`audio_in_seconds` and `audio_out_seconds` are computed from the bytes relayed
(16-bit mono PCM at 16 kHz in, 24 kHz out), so they do not depend on the service.

Example (values invented):

```json
{"severity": "INFO", "event": "usage", "kind": "session_total", "session_id": "9f2c...", "live_model": "gemini-3.8-live", "duration_seconds": 92.4, "audio_in_seconds": 90.1, "audio_out_seconds": 23.0, "lookups": 2, "text_calls": 4, "text": {"prompt_tokens": 3300, "output_tokens": 220, "thoughts_tokens": 0, "cached_tokens": 0, "total_tokens": 3520}, "live_usage_messages": 5, "live": {"prompt_tokens": 7400, "response_tokens": 610, "tool_use_prompt_tokens": 0, "thoughts_tokens": 0, "cached_tokens": 0, "total_tokens": 8010, "prompt_tokens_by_modality": {"AUDIO": 5200, "TEXT": 2200}, "response_tokens_by_modality": {"AUDIO": 610}}, "live_last_total_tokens": 1900}
```

In Cloud Logging, a filter such as `jsonPayload.event="usage" AND
jsonPayload.kind="session_total"` should select the totals. This relies on Cloud Run
turning a JSON line on stdout into a structured entry; check it once after the first deploy.

Not logged yet:

- **Embedding tokens.** The query embedding is made inside `src/voice_agent/kb/`. Use
  `lookups` as the number of query embeddings and estimate their tokens from question
  length (section 4).
- **Whether the Live counts are per turn or running totals.** The `live{...}` sums assume
  each `usage_metadata` message reports new usage. If the first sessions show
  `total_tokens` only ever growing from message to message, the service is reporting a
  running total: use `live_last_total_tokens` and ignore the sums. This has not been
  checked against the live service.
- **The intake structurer** in `okf-poc/okf_tools/llm.py`, Cloud Run and Firestore usage.
  The last two are on the Cloud Billing report.

`scripts/run_eval.py` uses the same text model, so it also writes `text_call` lines, with
`session_id` null. That gives measured tokens per draft and verify call without any audio.

## 3. Prices: ASSUMPTIONS to replace

The values below came from the audit note in GitHub issue #7. On 6 December 2026 the
Gemini rows (the Live model, both text models, the embedding model and `R_audio`) were
checked against https://cloud.google.com/vertex-ai/generative-ai/pricing and match: Gemini
3.8 Live API at 0.75 text in, 3.00 audio in, 4.50 text out and 12.00 audio out; Gemini 3.5
Flash, non-global, at 1.65 in and 9.90 out; Gemini 3.5 Flash-Lite, non-global, at 0.33 in
and 2.75 out (the verify call runs on this model); Gemini Embedding at 0.15; 25 tokens per
second of audio. The Cloud Run, Firestore and Cloud Build rows were **not verified**.

| Symbol | Meaning | ASSUMPTION (USD, dated 2026-12-06, unverified) | Replace from |
|---|---|---|---|
| `P_live_audio_in` | Live model, audio input, per 1M tokens | 3.00 | Vertex AI generative AI pricing page |
| `P_live_audio_out` | Live model, audio output, per 1M tokens | 12.00 | same |
| `P_live_text_in` | Live model, text input, per 1M tokens | 0.75 | same |
| `P_live_text_out` | Live model, text output, per 1M tokens | 4.50 | same |
| `R_audio` | Audio tokens per second of audio | 25 | Live API documentation; or measure it (section 6) |
| `P_text_in` | Text model input, per 1M tokens | 1.65 | Vertex AI pricing page, the row for the model in `TEXT_MODEL` / `DEFAULT_VERTEX_TEXT_MODEL` |
| `P_text_out` | Text model output, per 1M tokens | 9.90 | same |
| `P_embed` | Embedding model input, per 1M tokens | 0.15 | Vertex AI pricing page, embeddings |
| `P_cpu` | Cloud Run, per vCPU-second | 0.000024 | Cloud Run pricing page, the region in `REGION` |
| `P_mem` | Cloud Run, per GiB-second | 0.0000025 | same |
| `P_fs_write` | Firestore, per document write | 0.0000009 | Firestore pricing page, the database's location |
| `P_fs_read` | Firestore, per document read | 0.0000003 | same |
| `P_build` | Cloud Build, per build-minute | not assumed | Cloud Build pricing page |

Other assumptions the model rests on, also unverified:

- Text tokens are estimated as characters divided by 4 wherever a size is taken from the
  code rather than from a log.
- How the Live API bills a multi-turn session: the pricing page (read 6 December 2026) says
  each turn is charged for every token in the session context window, so tokens from
  earlier turns are billed again on each new turn, and that transcription text is charged
  at the text output rate. Section 4 keeps the effect as an explicit factor, `K_live`.
- Free tiers, credits and committed-use discounts are ignored.
- The Cloud Run service is assumed to have 1 vCPU; `scripts/deploy.sh` sets 1 GiB of memory
  and does not set CPU or concurrency, so the platform defaults apply.
- Prices for the Gemini Developer API (the API-key path used in local development) differ
  from Vertex AI; this document models the deployed Vertex AI path only.

## 4. Formulas

### 4.1 From the logs (preferred)

With a `session_total` line, no estimate of audio or prompts is needed:

```
C_live  = ( live.prompt_tokens_by_modality.AUDIO   * P_live_audio_in
          + live.prompt_tokens_by_modality.TEXT    * P_live_text_in
          + live.response_tokens_by_modality.AUDIO * P_live_audio_out
          + live.response_tokens_by_modality.TEXT  * P_live_text_out ) / 1,000,000

C_text  = ( text.prompt_tokens * P_text_in
          + (text.output_tokens + text.thoughts_tokens) * P_text_out ) / 1,000,000

C_embed = lookups * E_query * P_embed / 1,000,000

C_run   = duration_seconds * (vCPU * P_cpu + GiB * P_mem) / sessions_sharing_the_instance

C_store = writes * P_fs_write + reads * P_fs_read

C_session = C_live + C_text + C_embed + C_run + C_store
```

If the modality breakdown is empty, use `live.prompt_tokens` and `live.response_tokens`
with the audio prices as an upper bound. Tokens the service reports as cached may be
billed at a different rate; `cached_tokens` is logged so that can be applied.

### 4.2 Before there are logs (estimate)

Quantities:

| Symbol | Meaning | How to get it |
|---|---|---|
| `S_in` | Seconds of audio sent to the model | `audio_in_seconds`; today equal to session length |
| `S_out` | Seconds of audio spoken by the agent | `audio_out_seconds` |
| `K_live` | Live tokens actually billed, divided by the single-pass audio tokens `(S_in + S_out) * R_audio` | Unknown until measured; 1 is the floor |
| `N` | Lookups in the session | `lookups` |
| `E_query` | Tokens in one query embedding | Question characters / 4 |
| `D_in`, `D_out` | Draft call input and output tokens | `text_call` lines |
| `V_in`, `V_out` | Verify call input and output tokens | `text_call` lines |
| `a` | Share of lookups that reach the text model (a passage scored 0.62 or more) | Roughly `text_calls / (2 * lookups)` |

```
C_live_floor = (S_in * R_audio * P_live_audio_in + S_out * R_audio * P_live_audio_out) / 1,000,000
C_live       = K_live * C_live_floor

C_lookup     = ( E_query * P_embed
               + a * (D_in * P_text_in + D_out * P_text_out)
               + a * (V_in * P_text_in + V_out * P_text_out) ) / 1,000,000

C_session    = C_live + N * C_lookup + C_run + C_store
```

A lookup whose draft is not answerable skips the verify call, so this slightly overstates
the text cost.

Sizes taken from the repository on 2026-12-06 (characters, counted offline):

| Item | Size | Tokens at chars/4 (ASSUMPTION) |
|---|---|---|
| System instruction (`build_system_instruction`) | 4,705 | about 1,180 |
| Tool declarations (4 tools, as JSON) | 2,683 | about 670 |
| Draft prompt without question and passages | 894 | about 220 |
| Verify prompt without question, answer and passages | 442 | about 110 |
| One approved entry, all sections (mean; largest 1,684) | 926 | about 230 |
| Index: 32 approved entries, 119 chunks | 29,633 | about 7,400 |

The draft call receives the whole text of every entry that has a passage in the top 4, so
between one and four entries: `D_in` is roughly 450 to 1,200 tokens with today's entries.
The verify call receives only the entries the draft cited.

### 4.3 Index rebuild per merge

The index is rebuilt in full whenever entries change (`scripts/build_index.py`, run by
`scripts/deploy.sh`), and the new index ships in a new image:

```
C_rebuild = index_tokens * P_embed / 1,000,000 + build_minutes * P_build
```

`index_tokens` is the total text of all chunks of approved entries, about 7,400 tokens
today at chars/4. This cost scales with the number of merges and the size of the knowledge
base, not with traffic. On Vertex AI the build makes one embedding request per chunk
(`batch_size=1` in `make_embedder`), so it is 119 requests today.

## 5. Worked example

Everything here follows from the section 3 placeholder prices and the stated quantities.
It shows how the formula is used; it is not a measured cost.

Assumed conversation: 90 seconds long, 2 questions, both answered. Per question the agent
speaks a 1.5 s holding phrase and a 10 s answer. No ticket is raised.

| Quantity | Value | Basis |
|---|---|---|
| `S_in` | 90 s | microphone streams for the whole session |
| `S_out` | 23 s | 2 x (1.5 + 10) |
| `R_audio` | 25 tokens/s | ASSUMPTION |
| `E_query` | 20 tokens | an 80-character question |
| `D_in`, `D_out` | 1,000 and 80 tokens | ASSUMPTION, within the range in 4.2 |
| `V_in`, `V_out` | 650 and 30 tokens | ASSUMPTION |
| `a` | 1 | both questions answered |
| Cloud Run | 1 vCPU, 1 GiB, one session on the instance | worst case for sharing |

```
Audio in tokens   = 90 * 25 = 2,250      -> 2,250 * 3.00  / 1e6 = $0.00675
Audio out tokens  = 23 * 25 =   575      ->   575 * 12.00 / 1e6 = $0.00690
C_live_floor                                                     = $0.01365

Draft   = (1,000 * 1.65 + 80 * 9.90) / 1e6                       = $0.00244
Verify  = (  650 * 1.65 + 30 * 9.90) / 1e6                       = $0.00137
Embed   =     20 * 0.15 / 1e6                                    = $0.000003
C_lookup                                                         = $0.00381
Two lookups                                                      = $0.00763

C_run   = 90 * (0.000024 + 0.0000025)                            = $0.00239
C_store = 0 (no ticket, no unanswered question)
```

| `K_live` | Session | Per answered question |
|---|---|---|
| 1 (floor: each second of audio billed once, no text tokens) | $0.0237 | $0.012 |
| 3 (ASSUMPTION: context billed again on later turns, as the audit in issue #7 modelled) | $0.0510 | $0.025 |

With these placeholder numbers the Live session is 58% to 80% of the cost, the text
pipeline 15% to 32% and Cloud Run 5% to 10%. The real value of `K_live` decides where in
that range a session falls, which is why section 2 logs the Live token counts.

Index rebuild with the same placeholders: 7,400 tokens x 0.15 / 1e6 = about $0.001 of
embeddings per rebuild, plus the build minutes.

To scale up: `monthly cost = sessions per month * C_session + merges per month * C_rebuild`.
Fixed costs are near zero while `--min-instances` is 0.

## 6. Replacing assumptions with measurements

1. Deploy, hold a few real conversations, and read the `session_total` lines.
2. `R_audio`: divide `live.prompt_tokens_by_modality.AUDIO` by `audio_in_seconds` for a
   session with a single turn.
3. `K_live`: divide `live.total_tokens` (or `live_last_total_tokens`, see section 2) by
   `(audio_in_seconds + audio_out_seconds) * R_audio`.
4. `D_in`, `D_out`, `V_in`, `V_out`: average the `text_call` lines. They alternate draft,
   verify within a lookup; `scripts/run_eval.py` produces them without audio.
5. Compare `C_session` summed over a day with the Vertex AI lines of the Cloud Billing
   report for that day. If they differ, the prices or the billing rule assumed here are
   wrong; trust the bill.

## 7. Levers

Each lever is listed with the term it changes. The savings percentages quoted in issues #7
and #22 were modelled, not measured, so none is repeated here. What was measured is in
section 8.

| Lever | Term it moves | State |
|---|---|---|
| `MAX_SESSION_SECONDS` | Upper bound on `S_in`, `S_out`, `C_run` | In place (180) |
| Stop sending silence: gate the microphone on voice activity in the browser | `S_in` falls from session length to speech length | Built, off (`CLIENT_VAD_GATE`). 30 s of silence added no reported tokens (section 8), so no saving is shown; not tried with room noise |
| Close an idle session before the hard cap | `S_in`, `C_run` | In place (`IDLE_CLOSE_SECONDS`, 60) |
| Remove the second tool call that the holding-phrase guard causes | One model turn per lookup, so `K_live` | Built, off (`HOLDING_GUARD=tone`). No difference measured (section 8): the model spoke first by itself, so the guard never added a pass |
| Shorter system instruction and tool declarations | Text tokens in every Live turn, so `K_live` | Open |
| Context window compression in the Live config | `K_live` on long sessions, if earlier turns are billed again | Not configured; effect unverified |
| Cheaper model for the verify call | `V_in * P_text_in + V_out * P_text_out` | In place on Vertex AI (`gemini-3.5-flash-lite`, or `VERIFIER_MODEL`); eval 38/39, no wrong answer given |
| Text model choice (`TEXT_MODEL`) | `P_text_in`, `P_text_out` | Configurable today |
| Smaller entries, or fewer passages than `top_k=4` | `D_in`, `V_in` | Open; trades against answer accuracy |
| Thinking turned off for text calls | `thoughts_tokens` | In place |
| Cloud Run concurrency | Divides `C_run` among sessions on one instance | Platform default today |
| Batch knowledge merges into one deploy | Number of `C_rebuild` | Process choice |

Ticket and fault writes cost one Firestore read and one write each and add the audio
of the read-back and the confirmation (roughly 15 seconds, an estimate); that audio is in
`S_in` and `S_out` like any other.

## 8. Measurements (6 December 2026)

Taken with `scripts/measure_levers.py`: real sessions over `/ws/live` with typed questions,
read from each session's `session_total` line. They are token counts as the APIs report
them, not a bill, and each figure is from one or two sessions.

| What was compared | Live tokens | Finding |
|---|---|---|
| Two questions, `HOLDING_GUARD=speak` | 19,056 | |
| Two questions, `HOLDING_GUARD=tone` | 19,065 | No saving: the model said a holding phrase by itself, so the guard added no pass |
| One question | 8,783 and 8,896 | |
| 30 s of digital silence, then the same question | 8,782 and 8,570 | A silent open microphone added no reported tokens |

What the numbers say:

- Almost all Live input is text, not audio: about 8,000 text tokens per question against
  40 to 75 audio tokens. A question with a lookup is two model passes, and each pass
  carries the system instruction and the tool declarations (about 4,000 tokens together).
  The lever that matters most is therefore the size of those two, listed above as open.
- Input grows with the conversation: the second question's turn reported about 9,500
  prompt tokens against 8,000 for the first.
- The silence figure is for digital silence. Room noise that the Live API takes for speech
  may be counted differently, and whether the voice gate clips quiet speech is untested;
  both need a real microphone.
- Text calls: about 1,400 prompt tokens for a draft and 700 for a verify. With the verify
  call on `gemini-3.5-flash-lite` the eval scored 38 of 39, with all 7 refusals correct and
  no wrong answer given. The one miss is an answer that left out an expected word.

## 9. Cost per answered question, from the measurements

Section 8's token counts priced with the checked Gemini prices in section 3. One spoken
question, answered, first in its session, with hold-to-talk:

| Part | Tokens | Basis | USD |
|---|---|---|---|
| Live model, text in | 8,000 | measured (section 8) | 0.0060 |
| Live model, audio out | 290 | ESTIMATE: 11.5 s of speech at 25 tokens/s | 0.0035 |
| Live model, audio in | 150 | ESTIMATE: 6 s held at 25 tokens/s | 0.0005 |
| Draft, `gemini-3.5-flash` | 1,400 in, 80 out | prompt measured, output ESTIMATE | 0.0031 |
| Verify, `gemini-3.5-flash-lite` | 700 in, 30 out | prompt measured, output ESTIMATE | 0.0003 |
| Query embedding | 20 | ESTIMATE | 0.000003 |
| Cloud Run | 45 s of 1 vCPU and 1 GiB | ASSUMPTION (price and duration) | 0.0012 |
| **Total** | | | **about 0.015** |

What is and is not in this figure:

- The measurements used typed questions, so the audio rows are estimates and no spoken
  session has been priced from its own log yet. Transcription text is not included.
- A second question in the same session carried about 1,500 more prompt tokens (section
  8), which adds about $0.001. Longer sessions cost more per question for the same reason.
- With an open microphone instead of hold-to-talk, audio in is billed for the whole
  session: 45 s is 1,125 tokens, about $0.003 more.
- A multi-step action (for example fault to visit) makes no text-model call. It adds the
  propose and execute passes and about 15 s of read-back; at the same per-pass size that is
  roughly $0.01. This is an ESTIMATE; no action session has been measured.

Illustration of scale: 100 users asking 20 questions on each of 22 working days is 44,000
questions a month, about $660 a month or $6.60 per user. Fixed cost is near zero while
`--min-instances` is 0. Free tiers, credits and taxes are ignored.

About 40% of the figure is the system instruction and tool declarations sent on each Live
pass, so shortening them (section 7, open) is the lever with the most effect.
