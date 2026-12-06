// Browser client for the voice Knowledge & Decision Agent.
// Protocol: docs/contracts.md, "Browser WebSocket protocol".
//
// Every string that comes from the server is written with textContent. Nothing
// from the network is ever parsed as HTML.

import { MicCapture, MicError, pcmPeak } from "./audio-capture.js";
import { PcmPlayer } from "./audio-player.js";

const READY_TIMEOUT_MS = 15000;
const MAX_BUFFERED_BYTES = 256 * 1024; // drop mic audio rather than lag behind
const VOICE_PEAK = 0.06; // mic peak above this counts as the user speaking
const MAX_TRANSCRIPT_ITEMS = 200;
const MAX_ACTIONS = 50;
const LANGUAGES = ["auto", "hi", "kn", "ta", "en"];

const $ = (id) => document.getElementById(id);
const dom = {
  body: document.body,
  conn: $("conn"),
  latency: $("latency"),
  langs: $("langs"),
  health: $("health"),
  alert: $("alert"),
  alertText: $("alert-text"),
  alertClose: $("alert-close"),
  scroller: $("scroller"),
  transcript: $("transcript"),
  transcriptEmpty: $("transcript-empty"),
  tool: $("tool"),
  gap: $("gap"),
  gapQuestion: $("gap-question"),
  sources: $("sources"),
  sourcesEmpty: $("sources-empty"),
  actionsBox: $("actions-box"),
  actions: $("actions"),
  actionsEmpty: $("actions-empty"),
  actionsCount: $("actions-count"),
  talk: $("talk"),
  talkLabel: $("talk-label"),
  status: $("status"),
  ask: $("ask"),
  askInput: $("ask-input"),
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

const str = (v) => (typeof v === "string" ? v : v === undefined || v === null ? "" : String(v));

// --------------------------------------------------------------------------
// State
// --------------------------------------------------------------------------

/**
 * The live session, or null when idle.
 * @type {null | {
 *   ws: WebSocket, capture: MicCapture, player: PcmPlayer,
 *   ready: boolean, mic: "pending"|"on"|"off", stopping: boolean,
 *   pendingText: string[], readyTimer: number, sessionId: string,
 *   serverError: string
 * }}
 */
let session = null;
let failed = false; // last session ended with an error; cleared on next start

const UI = {
  idle: { status: "Tap to talk", conn: "Not connected", label: "Start talking" },
  error: { status: "Tap to try again", conn: "Not connected", label: "Start again" },
  connecting: { status: "Connecting…", conn: "Connecting…", label: "Cancel" },
  listening: { status: "Listening", conn: "Live", label: "Stop" },
  speaking: { status: "Agent speaking. Just talk to interrupt.", conn: "Live", label: "Stop" },
  micoff: { status: "Microphone is off. Type your question.", conn: "Live, microphone off", label: "Stop" },
};

function currentState() {
  const s = session;
  if (!s) return failed ? "error" : "idle";
  if (!s.ready) return "connecting";
  if (s.player.playing) return "speaking";
  if (s.mic === "on") return "listening";
  if (s.mic === "pending") return "connecting";
  return "micoff";
}

function render() {
  const state = currentState();
  const ui = UI[state];
  dom.body.dataset.state = state;
  dom.status.textContent = ui.status;
  dom.conn.textContent = ui.conn;
  dom.talkLabel.textContent = ui.label;
  dom.talk.setAttribute("aria-pressed", session ? "true" : "false");
  // The language is a hint sent in the start frame, so it is fixed per session.
  dom.langs.disabled = Boolean(session);
  if (state !== "listening") dom.talk.style.removeProperty("--level");
}

function showError(message) {
  dom.alertText.textContent = message;
  dom.alert.hidden = false;
}

function clearError() {
  dom.alert.hidden = true;
  dom.alertText.textContent = "";
}

// --------------------------------------------------------------------------
// Language
// --------------------------------------------------------------------------

function selectedLanguage() {
  const checked = dom.langs.querySelector("input[name=lang]:checked");
  return checked && LANGUAGES.includes(checked.value) ? checked.value : "auto";
}

function restoreLanguage() {
  let saved = null;
  try {
    saved = localStorage.getItem("voice-agent.language");
  } catch (_) {
    /* storage blocked */
  }
  if (!LANGUAGES.includes(saved)) return;
  const input = dom.langs.querySelector(`input[name=lang][value="${saved}"]`);
  if (input) input.checked = true;
}

dom.langs.addEventListener("change", () => {
  try {
    localStorage.setItem("voice-agent.language", selectedLanguage());
  } catch (_) {
    /* storage blocked */
  }
});

// --------------------------------------------------------------------------
// Transcript
// --------------------------------------------------------------------------

const openBubble = { user: null, agent: null };

function nearBottom() {
  const s = dom.scroller;
  return s.scrollHeight - s.scrollTop - s.clientHeight < 80;
}

function appendTranscriptItem(item) {
  const stick = nearBottom();
  dom.transcriptEmpty.hidden = true;
  dom.transcript.append(item);
  while (dom.transcript.children.length > MAX_TRANSCRIPT_ITEMS) dom.transcript.firstElementChild.remove();
  if (stick) dom.scroller.scrollTop = dom.scroller.scrollHeight;
}

/**
 * Each transcript frame carries the next chunk of text (a delta) for its role.
 * Chunks are appended to that role's open bubble until the bubble is closed by
 * `final: true`, by a transcript from the other role, or by `turn_complete` /
 * `interrupted`. The next chunk then starts a new bubble.
 */
function onTranscript(role, text, final) {
  if (role !== "user" && role !== "agent") return;
  closeBubble(role === "user" ? "agent" : "user");
  let bubble = openBubble[role];
  if (!bubble) {
    if (!text) return;
    const item = el("li", `msg msg--${role} msg--interim`);
    item.append(el("span", "who", role === "user" ? "You" : "Agent"));
    const body = el("p", "text");
    body.dir = "auto";
    item.append(body);
    bubble = { item, body, text: "" };
    openBubble[role] = bubble;
    appendTranscriptItem(item);
  }
  const stick = nearBottom();
  if (text) {
    bubble.text += text;
    bubble.body.textContent = bubble.text;
  }
  if (final) closeBubble(role);
  if (stick) dom.scroller.scrollTop = dom.scroller.scrollHeight;
}

function closeBubble(role, cut = false) {
  const bubble = openBubble[role];
  if (!bubble) return;
  bubble.item.classList.remove("msg--interim");
  if (cut) bubble.item.classList.add("msg--cut");
  openBubble[role] = null;
}

function addNote(text, kind) {
  appendTranscriptItem(el("li", `note${kind ? ` note--${kind}` : ""}`, text));
}

// --------------------------------------------------------------------------
// Tool activity, sources, gap
// --------------------------------------------------------------------------

const TOOL_LABELS = {
  answer_from_knowledge: "Checking the knowledge base",
  create_ticket: "Raising the ticket",
  log_device_fault: "Logging the device fault",
  capture_tip: "Saving your tip",
};

function onTool(name, status) {
  const label = TOOL_LABELS[name] || `Working: ${name}`;
  if (status === "started") {
    dom.tool.textContent = `${label}…`;
    dom.tool.classList.remove("tool--failed");
    dom.tool.hidden = false;
  } else if (status === "failed") {
    dom.tool.textContent = `${label}: failed`;
    dom.tool.classList.add("tool--failed");
    dom.tool.hidden = false;
  } else {
    dom.tool.hidden = true;
    if (name === "capture_tip") addNote("Tip saved as a draft for review.");
  }
}

function hideTool() {
  dom.tool.hidden = true;
}

const SOURCE_KINDS = { document: "Document", ticket: "Ticket", wiki: "Wiki", chat: "Chat" };

function renderSources(sources) {
  dom.sources.replaceChildren();
  const list = Array.isArray(sources) ? sources.filter((s) => s && typeof s === "object") : [];
  for (const source of list) {
    const item = el("li", "source");
    const head = el("div", "source-head");
    head.append(el("span", "source-title", str(source.title) || str(source.entry_id) || "Untitled entry"));
    if (source.version) head.append(el("span", "badge", `v${str(source.version)}`));
    const kind = SOURCE_KINDS[str(source.source_type)];
    if (kind) {
      const ref = str(source.source_ref);
      head.append(el("span", "badge badge--kind", ref ? `${kind} · ${ref}` : kind));
    }
    item.append(head);
    if (source.path) item.append(el("code", "source-path", str(source.path)));
    dom.sources.append(item);
  }
  dom.sourcesEmpty.hidden = list.length > 0;
  if (list.length) dom.gap.hidden = true;
}

function onGap(question) {
  // The latest answer was "I don't know": the earlier sources no longer apply.
  renderSources([]);
  dom.gapQuestion.textContent = question ? `“${question}”` : "";
  dom.gapQuestion.hidden = !question;
  dom.gap.hidden = false;
  addNote("No approved answer found. The question was logged for the content team.", "gap");
}

// --------------------------------------------------------------------------
// Actions (tickets and device faults)
// --------------------------------------------------------------------------

const actionIds = new Set();

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  } catch (_) {
    return date.toLocaleString();
  }
}

function actionNode(kind, record) {
  const isFault = kind === "fault";
  const item = el("li", `action action--${isFault ? "fault" : "ticket"}`);

  const head = el("div", "action-head");
  head.append(el("span", "badge badge--kind", isFault ? "Fault" : "Ticket"));
  if (record.id) head.append(el("span", "action-id", str(record.id)));
  if (record.status) head.append(el("span", "badge", str(record.status)));
  if (!isFault && record.priority) {
    head.append(el("span", `badge badge--${record.priority === "high" ? "high" : "plain"}`, `${str(record.priority)} priority`));
  }
  item.append(head);

  const title = isFault
    ? [str(record.device_id), str(record.fault_code)].filter(Boolean).join(" · ")
    : str(record.summary);
  if (title) item.append(el("p", "action-title", title));
  if (record.description) item.append(el("p", "action-desc", str(record.description)));

  const meta = [];
  if (!isFault && record.customer) meta.push(`Customer: ${str(record.customer)}`);
  if (isFault && record.location) meta.push(`Location: ${str(record.location)}`);
  const when = formatTime(record.created_at);
  if (when) meta.push(when);
  if (meta.length) item.append(el("p", "action-meta", meta.join(" · ")));
  return item;
}

/** @returns {boolean} true if the record was new */
function addAction(kind, record, { prepend }) {
  if (!record || typeof record !== "object") return false;
  const key = `${kind}:${str(record.id)}`;
  if (record.id && actionIds.has(key)) return false;
  actionIds.add(key);
  const node = actionNode(kind, record);
  if (prepend) dom.actions.prepend(node);
  else dom.actions.append(node);
  while (dom.actions.children.length > MAX_ACTIONS) dom.actions.lastElementChild.remove();
  dom.actionsEmpty.hidden = true;
  dom.actionsCount.textContent = String(dom.actions.children.length);
  return true;
}

async function fetchList(url) {
  try {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) return [];
    const data = await response.json();
    return Array.isArray(data) ? data : [];
  } catch (_) {
    return []; // the list is a convenience; the voice session does not need it
  }
}

async function loadActions() {
  const [tickets, faults] = await Promise.all([fetchList("/api/tickets"), fetchList("/api/faults")]);
  const all = [
    ...tickets.map((record) => ({ kind: "ticket", record })),
    ...faults.map((record) => ({ kind: "fault", record })),
  ].filter((a) => a.record && typeof a.record === "object");
  const time = (a) => {
    const t = new Date(a.record.created_at).getTime();
    return Number.isNaN(t) ? 0 : t;
  };
  all.sort((a, b) => time(b) - time(a)); // newest first; stable for equal times
  for (const a of all) addAction(a.kind, a.record, { prepend: false });
}

// --------------------------------------------------------------------------
// Session
// --------------------------------------------------------------------------

function socketUrl() {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${location.host}/ws/live`;
}

function sendJson(s, payload) {
  if (s.ws.readyState === WebSocket.OPEN) s.ws.send(JSON.stringify(payload));
}

function start() {
  if (session) return;
  failed = false;
  clearError();

  // Audio contexts are created here, synchronously inside the tap, so mobile
  // browsers allow them to run.
  const player = new PcmPlayer({ onPlayingChange: render });
  let capture = null;
  let ws;
  try {
    player.init();
    ws = new WebSocket(socketUrl());
  } catch (err) {
    player.close();
    failed = true;
    showError("Could not open a connection to the agent.");
    render();
    return;
  }
  ws.binaryType = "arraybuffer";

  const s = {
    ws,
    capture: null,
    player,
    ready: false,
    mic: "pending",
    stopping: false,
    pendingText: [],
    readyTimer: 0,
    sessionId: "",
    serverError: "",
    // Response latency: end of the user's speech (or a typed send) to first agent audio.
    lastVoiceAt: 0,
    agentTurnOpen: false,
    latencies: [],
  };
  session = s;

  capture = new MicCapture({
    onChunk: (pcm) => onMicChunk(s, pcm),
    onEnded: () => {
      if (session !== s) return;
      s.mic = "off";
      showError("The microphone stopped. You can keep typing, or stop and start again.");
      render();
    },
  });
  s.capture = capture;

  let micStart;
  try {
    capture.prepare();
    micStart = capture.start();
  } catch (err) {
    micStart = Promise.reject(err);
  }
  micStart.then(
    () => {
      if (session !== s) return;
      s.mic = "on";
      render();
    },
    (err) => {
      if (session !== s) return;
      s.mic = "off";
      capture.stop();
      const message = err instanceof MicError ? err.message : "Could not start the microphone.";
      showError(`${message} You can still type a question below.`);
      render();
    },
  );

  s.readyTimer = window.setTimeout(() => {
    if (session === s && !s.ready) fail(s, "The agent did not respond. Check your connection and try again.");
  }, READY_TIMEOUT_MS);

  ws.addEventListener("open", () => {
    sendJson(s, { type: "start", language: selectedLanguage() });
  });
  ws.addEventListener("message", (event) => {
    if (session !== s) return;
    if (typeof event.data === "string") onServerText(s, event.data);
    else if (event.data instanceof ArrayBuffer) {
      onAgentAudioStart(s);
      s.player.enqueue(event.data);
    }
  });
  ws.addEventListener("close", () => {
    if (session !== s || s.stopping) return;
    fail(
      s,
      s.serverError
        ? `${s.serverError} The session ended. Tap the button to start again.`
        : s.ready
        ? "The connection to the agent closed. Tap the button to start again."
        : "Could not reach the agent. Check your connection and try again.",
    );
  });
  // A failed socket always fires "close" too; that handler reports it.

  render();
}

function onMicChunk(s, pcm) {
  if (session !== s || !s.ready || s.ws.readyState !== WebSocket.OPEN) return;
  if (s.ws.bufferedAmount > MAX_BUFFERED_BYTES) return;
  const peak = pcmPeak(pcm);
  dom.talk.style.setProperty("--level", Math.min(1, peak * 2.5).toFixed(2));
  // Ignore the mic while the agent talks, so its echo is not mistaken for the user.
  if (peak > VOICE_PEAK && !s.agentTurnOpen) s.lastVoiceAt = performance.now();
  s.ws.send(pcm);
}

// Called for every agent audio frame; only the first frame of a turn is timed.
function onAgentAudioStart(s) {
  if (s.agentTurnOpen) return;
  s.agentTurnOpen = true;
  if (!s.lastVoiceAt) return;
  s.latencies.push(performance.now() - s.lastVoiceAt);
  s.lastVoiceAt = 0;
  renderLatency(s);
}

function renderLatency(s) {
  const last = s.latencies[s.latencies.length - 1];
  const avg = s.latencies.reduce((a, b) => a + b, 0) / s.latencies.length;
  const seconds = (ms) => `${(ms / 1000).toFixed(2)} s`;
  const value = el("strong", "", seconds(last));
  dom.latency.replaceChildren(
    "Response time ",
    value,
    s.latencies.length > 1 ? ` · average ${seconds(avg)} over ${s.latencies.length} replies` : "",
  );
  dom.latency.hidden = false;
}

function onServerText(s, raw) {
  let msg;
  try {
    msg = JSON.parse(raw);
  } catch (_) {
    return;
  }
  if (!msg || typeof msg !== "object") return;

  switch (msg.type) {
    case "ready":
      s.ready = true;
      s.sessionId = str(msg.session_id);
      window.clearTimeout(s.readyTimer);
      for (const text of s.pendingText.splice(0)) sendText(s, text);
      render();
      break;
    case "transcript":
      onTranscript(msg.role, str(msg.text), msg.final === true);
      break;
    case "interrupted":
      // Barge-in: drop queued audio before anything else happens.
      s.player.flush();
      s.agentTurnOpen = false;
      closeBubble("agent", true);
      closeBubble("user");
      render();
      break;
    case "turn_complete":
      s.agentTurnOpen = false;
      closeBubble("user");
      closeBubble("agent");
      hideTool();
      break;
    case "tool":
      onTool(str(msg.name), msg.status);
      break;
    case "sources":
      renderSources(msg.sources);
      break;
    case "action": {
      const kind = msg.kind === "fault" ? "fault" : "ticket";
      if (addAction(kind, msg.record, { prepend: true })) {
        dom.actionsBox.open = true;
        const id = msg.record && msg.record.id ? ` ${str(msg.record.id)}` : "";
        addNote(kind === "fault" ? `Device fault${id} logged.` : `Ticket${id} raised.`, "done");
      }
      break;
    }
    case "gap":
      onGap(str(msg.question));
      break;
    case "notice":
      showError(str(msg.message));
      break;
    case "error":
      // The server closes the socket after a fatal error; the close handler
      // keeps this message on screen instead of a generic one.
      s.serverError = str(msg.message) || "The agent reported an error.";
      showError(s.serverError);
      break;
    default:
      break; // unknown frame types are ignored for forward compatibility
  }
}

function sendText(s, text) {
  s.lastVoiceAt = performance.now();
  sendJson(s, { type: "text", text });
}

/** Tear down everything the session holds. */
function teardown(s) {
  s.stopping = true;
  window.clearTimeout(s.readyTimer);
  if (s.capture) s.capture.stop();
  s.player.onPlayingChange = () => {};
  s.player.close();
  try {
    if (s.ws.readyState === WebSocket.OPEN) s.ws.send(JSON.stringify({ type: "end" }));
    if (s.ws.readyState === WebSocket.OPEN || s.ws.readyState === WebSocket.CONNECTING) s.ws.close(1000);
  } catch (_) {
    /* socket already gone */
  }
  if (session === s) session = null;
  closeBubble("user");
  closeBubble("agent");
  hideTool();
}

function stop() {
  if (!session) return;
  teardown(session);
  failed = false;
  render();
}

function fail(s, message) {
  teardown(s);
  failed = true;
  showError(message);
  render();
}

// --------------------------------------------------------------------------
// Wiring
// --------------------------------------------------------------------------

dom.talk.addEventListener("click", () => {
  if (session) stop();
  else start();
});

dom.ask.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = dom.askInput.value.trim();
  if (!text) return;
  dom.askInput.value = "";
  if (!session) start();
  const s = session;
  if (!s) return; // start() failed and already showed why
  // Show the typed question right away; typed text has no speech transcript.
  closeBubble("user");
  onTranscript("user", text, true);
  if (s.ready) sendText(s, text);
  else s.pendingText.push(text);
});

dom.alertClose.addEventListener("click", clearError);

// Release the microphone and tell the server when the page goes away.
window.addEventListener("pagehide", () => {
  if (session) teardown(session);
});

// On wide screens the actions list has room to stay open.
if (window.matchMedia("(min-width: 900px)").matches) dom.actionsBox.open = true;

async function checkHealth() {
  try {
    const response = await fetch("/api/health", { headers: { Accept: "application/json" } });
    if (!response.ok) return;
    const health = await response.json();
    if (health && health.gemini_configured === false) dom.health.hidden = false;
  } catch (_) {
    /* health is advisory; starting a session reports real failures */
  }
}

restoreLanguage();
render();
loadActions();
checkHealth();
