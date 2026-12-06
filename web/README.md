# Browser client

Static files, no build step and no dependencies. The backend serves this folder
at `/`; the page talks to `/ws/live` on the same origin (`ws://` on http,
`wss://` on https) and reads `/api/health`. The Anek fonts in `fonts/` are self-hosted under the SIL Open
Font License (`fonts/OFL.txt`), so the page needs no outside network.
The wire format is the "Browser WebSocket protocol" in
[`docs/contracts.md`](../docs/contracts.md).

| File | Role |
| --- | --- |
| `index.html`, `styles.css` | Single page, mobile first, light and dark |
| `app.js` | Session state, WebSocket protocol, rendering |
| `audio-capture.js` | Microphone and worklet lifecycle |
| `pcm-capture-worklet.js` | AudioWorklet: resample to 16 kHz, emit PCM16 chunks |
| `audio-player.js` | Gapless 24 kHz playback and barge-in flush |

## Audio pipeline

**Capture.** `getUserMedia` (mono, echo cancellation, noise suppression, auto
gain) feeds a `MediaStreamAudioSourceNode` on an `AudioContext` running at the
hardware rate (48 kHz or 44.1 kHz on most devices). The worklet resamples to
16 kHz with a windowed-sinc interpolator (Blackman window, 16 zero crossings a
side, cutoff at 0.43 of the output rate), which is also the anti-alias filter.
Output positions are computed as exact fractions of the input rate, so
44.1 kHz and other non-integer ratios work and nothing drifts over a long
session. Samples are packed as 16-bit little-endian PCM in 20 ms chunks (640
bytes) and sent as binary frames once the server has sent `ready`. If the
socket backs up beyond 256 kB, microphone chunks are dropped rather than
delayed.

**Playback.** Each binary frame (PCM16 LE mono 24 kHz) becomes an
`AudioBuffer` scheduled at the end of the previous one on a 24 kHz
`AudioContext`, so chunks join without gaps. After silence the first chunk
starts 60 ms ahead to absorb network jitter. On `interrupted` the output node
is disconnected and every queued source stopped, so barge-in is silent at once.

Both contexts are created inside the tap on the talk button (mobile browsers
require a user gesture) and closed on stop, along with the microphone tracks
and the worklet.

## Behaviour worth knowing

- The language choice is sent once, in the `start` frame, so it is locked while
  a session is live.
- `transcript` frames are deltas: chunks are appended to the open bubble for
  that role until `final`, `turn_complete`, `interrupted` or a transcript from
  the other role closes it.
- The microphone is asked for only when the talk button is pressed. Typing a
  question (or tapping an example) opens a text-only session with no permission
  prompt; the agent's replies are still spoken. In a text-only session the talk
  button turns the microphone on, and "End session" closes the session.
- A blocked, missing or stopped microphone is not an error: the session carries
  on as text and the status line under the talk button says why. Pressing the
  talk button tries the microphone again.
- The server ends a session after `MAX_SESSION_SECONDS` (default 180) and sends
  the limit as `max_seconds` in `ready`. A bar counts down the last 30 seconds
  (the server's `session_ending` notice re-times it). When the limit is reached
  the bar says so and offers "Start a new session", which reopens the session
  the way it was (voice or text); the transcript stays.
- Each finished answer carries its own source chips (number, entry title and
  version). Pressing one opens Evidence on that answer's sources, also after a
  later answer has replaced the panel ("Sources for an earlier answer").
- Each finished answer shows two timings: "First audio" (end of the user's
  speech, or the typed send, to the first sound of the reply; often the holding
  phrase) and "Lookup" (the `answer_from_knowledge` call, `started` to `done`).
  The Speed panel keeps the latest of each and the average first audio.
- A server `error` followed by a socket close, or an unexpected close, ends the
  session and shows the reason. Tap the button to start again; no reload needed.
- All server-provided text is written with `textContent`.

## Manual test

1. Start the backend (see the top-level README) and open `http://localhost:<port>/`.
   The microphone needs a secure context: `localhost` or HTTPS. To test from a
   phone, put the server behind HTTPS (for example a tunnel); a plain
   `http://<lan-ip>` page can only use the text box.
2. Pick a language, tap the talk button, allow the microphone. The status goes
   Connecting, then Listening, and the ring around the button follows your voice.
3. Ask a question that is in the knowledge base. Expect your words and the
   agent's reply in the transcript, speech without clicks or gaps, and the entry
   title, version and path under Evidence, and as numbered chips under the answer.
4. Talk over the agent mid-answer. Its audio must stop at once and the reply is
   marked "interrupted".
5. Ask something that is not in the knowledge base. Expect the amber "Not in
   the approved knowledge base" notice and no sources.
6. Ask it to raise a ticket or log a device fault and confirm by voice. The
   record appears at the top of Actions. Reload: it is still there (REST).
7. Reload, then type a question and press Send without touching the talk
   button. Expect no microphone prompt, "Live, text only" in the header, a
   spoken and written answer, and an "End session" button. Tap the talk button:
   the microphone prompt appears now, and the status goes to Listening.
8. Tap stop: the browser's microphone indicator goes away. Tap again to start
   a new session.
9. Failure paths: block the microphone in site settings and tap the talk button
   (no red banner; the status line explains and typing still works); stop the
   backend mid-session (error shown, button turns to "try again").
10. Session limit: run the backend with `MAX_SESSION_SECONDS=45`. Expect the
    countdown bar for the last 30 seconds, then "reached the 45 seconds time limit"
    with "Start a new session", no red banner, and the transcript kept.
11. Ask two questions that have sources. Each answer keeps its own chips and
    "First audio" / "Lookup" badges; pressing a chip on the first answer shows
    that answer's sources under "Sources for an earlier answer".
12. Check a 360 px wide viewport and the dark theme in the browser's device
    toolbar.

## Languages

The language menu sets both the language hint sent to the agent and the language of the
page itself. Interface text lives in `i18n.js` (English, Hindi, Kannada, Tamil) and
`i18n-regional.js` (Marathi, Bengali, Malayalam, Odia, Konkani, Bhojpuri). A key missing
from a language falls back to a related language, then English. The translations were
machine-written and need a review by a native speaker of each language.
