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
  langMenu: $("lang-menu"),
  langCurrent: $("lang-current"),
  langs: $("langs"),
  health: $("health"),
  alert: $("alert"),
  alertText: $("alert-text"),
  alertClose: $("alert-close"),
  scroller: $("scroller"),
  transcript: $("transcript"),
  transcriptEmpty: $("transcript-empty"),
  tool: $("tool"),
  toolLabel: $("tool-label"),
  steps: $("steps"),
  sources: $("sources"),
  sourcesEmpty: $("sources-empty"),
  actions: $("actions"),
  actionsEmpty: $("actions-empty"),
  actionsCount: $("actions-count"),
  talk: $("talk"),
  talkLabel: $("talk-label"),
  status: $("status"),
  ask: $("ask"),
  askInput: $("ask-input"),
  examples: $("examples"),
  side: $("side"),
  sideOpen: $("side-open"),
  sideClose: $("side-close"),
  sideCount: $("side-count"),
  scrim: $("scrim"),
  theme: $("theme"),
  trace: $("trace"),
  speedFirst: $("speed-first"),
  speedAvg: $("speed-avg"),
  speedLookup: $("speed-lookup"),
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const ICON_SHIELD = "M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6zM9 12l2.200 2.200L15.5 10";
const ICON_ALERT = "M12 4l9 16H3zM12 10v4M12 17.5v.01";
const ICON_CHECK = "M4 12.5l5 5L20 6.5";

function icon(d) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;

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

function syncLanguageLabel() {
  const checked = dom.langs.querySelector("input[name=lang]:checked");
  const label = checked && checked.nextElementSibling;
  dom.langCurrent.textContent = label ? label.textContent : "Auto";
}

dom.langs.addEventListener("change", () => {
  syncLanguageLabel();
  dom.langMenu.open = false;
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

// What the current agent turn rests on, shown under its answer when it ends.
const turn = { agentItem: null, sources: [], gap: false };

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
    item.append(el("span", "who", role === "user" ? "You" : "Bolo"));
    const body = el("p", "text");
    body.dir = "auto";
    item.append(body);
    bubble = { item, body, text: "" };
    openBubble[role] = bubble;
    if (role === "agent") turn.agentItem = item;
    appendTranscriptItem(item);
  }
  const stick = nearBottom();
  if (text) {
    // The holding phrase and the answer share a bubble; keep their sentences apart.
    if (/[.!?।]$/.test(bubble.text) && /^\p{L}/u.test(text)) bubble.text += " ";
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

/** Close the turn: mark the answer as verified (with its sources) or as refused. */
function finishTurn() {
  const item = turn.agentItem;
  const stick = nearBottom();
  if (item && !item.querySelector(".msg-foot")) {
    if (turn.gap) {
      item.classList.add("msg--refused");
      const foot = el("p", "msg-foot");
      foot.append(icon(ICON_ALERT), "Not in approved knowledge. Logged for the content team.");
      item.append(foot);
    } else if (turn.sources.length) {
      const n = turn.sources.length;
      const foot = el("p", "msg-foot");
      foot.append(icon(ICON_SHIELD), `Verified against ${n} approved ${n === 1 ? "entry" : "entries"}`);
      turn.sources.forEach((source, i) => {
        const chip = el("button", "cite", i + 1);
        chip.type = "button";
        chip.dataset.cite = String(i);
        chip.title = str(source.title) || str(source.entry_id);
        chip.setAttribute("aria-label", `Source ${i + 1}: ${chip.title}`);
        foot.append(chip);
      });
      item.append(foot);
    }
  }
  turn.agentItem = null;
  turn.sources = [];
  turn.gap = false;
  if (stick) dom.scroller.scrollTop = dom.scroller.scrollHeight;
}

function addNote(text, kind) {
  appendTranscriptItem(el("li", `note${kind ? ` note--${kind}` : ""}`, text));
}

// --------------------------------------------------------------------------
// Tool activity, sources, gap
// --------------------------------------------------------------------------

const LOOKUP_TOOL = "answer_from_knowledge";
const TOOL_LABELS = {
  answer_from_knowledge: "Checking approved knowledge",
  create_ticket: "Raising the ticket",
  log_device_fault: "Logging the device fault",
  propose_plan: "Working out the plan",
  execute_plan: "Carrying out the plan",
  cancel_plan: "Cancelling the plan",
  get_status: "Checking the status",
  capture_tip: "Saving your tip",
};

// The server reports only "started" and "done" for a lookup, so the three
// steps advance on a timer tuned to a typical lookup (about two seconds).
const STEP_DELAYS_MS = [700, 1700];
let stepTimers = [];
let lookupStartedAt = 0;

function setStep(active) {
  [...dom.steps.children].forEach((step, i) => {
    step.classList.toggle("is-done", i < active);
    step.classList.toggle("is-active", i === active);
  });
}

function clearStepTimers() {
  stepTimers.forEach((timer) => window.clearTimeout(timer));
  stepTimers = [];
}

function onTool(name, status) {
  const label = TOOL_LABELS[name] || `Working: ${name}`;
  const isLookup = name === LOOKUP_TOOL;
  clearStepTimers();
  dom.tool.classList.toggle("tool--failed", status === "failed");
  if (status === "started") {
    dom.toolLabel.textContent = isLookup ? label : `${label}…`;
    dom.steps.hidden = !isLookup;
    if (isLookup) {
      lookupStartedAt = performance.now();
      setStep(0);
      stepTimers = STEP_DELAYS_MS.map((delay, i) => window.setTimeout(() => setStep(i + 1), delay));
    }
    dom.tool.hidden = false;
  } else if (status === "failed") {
    dom.toolLabel.textContent = `${label}: failed`;
    dom.steps.hidden = true;
    dom.tool.hidden = false;
  } else {
    if (isLookup && lookupStartedAt) {
      dom.speedLookup.textContent = seconds(performance.now() - lookupStartedAt);
      lookupStartedAt = 0;
      setStep(dom.steps.children.length); // all three done; shown briefly
      stepTimers = [window.setTimeout(hideTool, 600)];
    } else {
      dom.tool.hidden = true;
    }
    if (name === "capture_tip") addNote("Tip saved as a draft for review.");
  }
}

function hideTool() {
  clearStepTimers();
  dom.tool.hidden = true;
}

const SOURCE_KINDS = { document: "Document", ticket: "Ticket", wiki: "Wiki", chat: "Chat" };

function renderSources(sources) {
  dom.sources.replaceChildren();
  const list = Array.isArray(sources) ? sources.filter((s) => s && typeof s === "object") : [];
  list.forEach((source, i) => {
    const item = el("li", "source");
    item.append(el("span", "source-num", i + 1));
    item.append(el("span", "source-title", str(source.title) || str(source.entry_id) || "Untitled entry"));
    const meta = el("span", "source-meta");
    const kind = SOURCE_KINDS[str(source.source_type)];
    const ref = str(source.source_ref);
    const parts = [kind && ref ? `${kind} ${ref}` : kind || ref, source.version ? `v${str(source.version)}` : ""];
    // Only approved entries are indexed, so every source shown here is approved.
    meta.append(parts.filter(Boolean).join(" · "), parts.some(Boolean) ? " · " : "", el("span", "ok", "approved"));
    item.append(meta);
    if (source.path) item.append(el("code", "source-path", str(source.path)));
    dom.sources.append(item);
  });
  turn.sources = list;
  dom.sourcesEmpty.hidden = list.length > 0;
  dom.sideCount.textContent = String(list.length);
  dom.sideCount.hidden = list.length === 0;
}

function onGap() {
  // The latest answer was "I don't know": the earlier sources no longer apply.
  renderSources([]);
  turn.gap = true;
}

function showSource(index) {
  const item = dom.sources.children[index];
  if (!item) return; // a newer answer has replaced these sources
  setSheet(true);
  item.scrollIntoView({ block: "nearest" });
  item.classList.remove("is-flash");
  void item.offsetWidth; // restart the highlight animation
  item.classList.add("is-flash");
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

const STEP_LABELS = {
  log_fault: "Log the fault",
  check_entitlement: "Check warranty and plan",
  create_ticket: "Raise the ticket",
  reserve_part: "Reserve the part",
  book_visit: "Book the engineer",
  notify_clinic: "Message the clinic",
};
const STEP_STATUS = { done: "done", failed: "not done", skipped: "skipped", compensated: "undone", started: "…" };

function rupees(amount) {
  return `Rs ${Number(amount).toLocaleString("en-IN")}`;
}

/** One line per step. `steps` come from a proposed plan (summary, chargeable) or from a
 *  plan that ran (step, status, ref, detail). */
function stepList(steps) {
  const list = el("ol", "plan-steps");
  for (const step of Array.isArray(steps) ? steps : []) {
    if (!step || typeof step !== "object") continue;
    const name = str(step.name || step.step);
    const line = el("li", `plan-step plan-step--${str(step.status) || "planned"}`);
    line.dataset.step = name;
    line.append(el("span", "plan-step-name", str(step.summary) || STEP_LABELS[name] || name));
    if (step.chargeable) line.append(el("span", "badge badge--high", "chargeable"));
    if (step.ref) line.append(el("span", "action-id", str(step.ref)));
    if (step.status) line.append(el("span", "badge", STEP_STATUS[step.status] || str(step.status)));
    if (step.status && step.detail) line.append(el("span", "plan-step-detail", str(step.detail)));
    list.append(line);
  }
  return list;
}

/** A multi-step plan: either the proposal waiting for a yes, or the outcome after it ran. */
function planNode(plan) {
  const ran = Array.isArray(plan.results);
  const item = el("li", "action action--plan");
  const head = el("div", "action-head");
  head.append(el("span", "badge badge--kind", "Plan"));
  if (plan.id) head.append(el("span", "action-id", str(plan.id)));
  if (ran && plan.status) {
    head.append(el("span", `badge badge--${plan.status === "done" ? "plain" : "high"}`, str(plan.status)));
  }
  item.append(head);
  if (plan.title) item.append(el("p", "action-title", str(plan.title)));
  for (const field of Array.isArray(plan.fields) ? plan.fields : []) {
    // A serial is shown in the same short groups the agent reads it back in, so the
    // user can check it digit by digit.
    const value = field.say_as ? `${str(field.value)}  (${str(field.say_as)})` : str(field.value);
    item.append(el("p", "action-meta", `${str(field.label)}: ${value}`));
  }
  item.append(stepList(ran ? plan.results : plan.steps));
  if (!ran) {
    const cost = plan.chargeable_inr > 0 ? `Chargeable: ${rupees(plan.chargeable_inr)}` : "No charge for parts or travel";
    item.append(el("p", "action-title", plan.labour_quote_needed ? `${cost}, plus labour (quoted by the service desk)` : cost));
    for (const reason of Array.isArray(plan.reasons) ? plan.reasons : []) {
      item.append(el("p", "action-meta", str(reason)));
    }
    const sources = (Array.isArray(plan.sources) ? plan.sources : [])
      .map((source) => `${str(source.title)} v${str(source.version)}`)
      .join(" · ");
    if (sources) item.append(el("p", "action-meta", `Based on: ${sources}`));
  }
  if (ran && plan.say) item.append(el("p", "action-desc", str(plan.say)));
  const when = formatTime(plan.created_at);
  if (when) item.append(el("p", "action-meta", when));
  return item;
}

function actionNode(kind, record) {
  if (kind === "plan") return planNode(record);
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
  // The grouped form the agent reads back ("P12, 48, 39, 01"), to check digit by digit.
  const spoken = isFault && record.say_as ? str(record.say_as.device_id) : "";
  if (title) item.append(el("p", "action-title", title));
  if (spoken) item.append(el("p", "action-meta", `Read back as: ${spoken}`));
  if (record.description) item.append(el("p", "action-desc", str(record.description)));

  const meta = [];
  if (!isFault && record.customer) meta.push(`Customer: ${str(record.customer)}`);
  if (isFault && record.location) meta.push(`Location: ${str(record.location)}`);
  const when = formatTime(record.created_at);
  if (when) meta.push(when);
  if (meta.length) item.append(el("p", "action-meta", meta.join(" · ")));
  return item;
}

// A write the agent wants to make. The server saves nothing until the user says yes or
// presses Confirm here; the buttons help when the room is too noisy for a spoken yes.
let confirmCard = null; // { id, item, buttons }
const CONFIRM_TITLES = { fault: "Log this device fault?", ticket: "Raise this ticket?", plan: "Go ahead with this plan?" };
const CONFIRM_KINDS = { fault: "fault", ticket: "ticket" }; // anything else is a workflow plan
const CONFIRM_OUTCOMES = { declined: "Cancelled", expired: "Timed out, nothing saved", replaced: "Replaced by new details" };

function showConfirm(s, msg) {
  const id = str(msg.id);
  if (!id || !msg.details || typeof msg.details !== "object") return;
  if (confirmCard) closeConfirm(confirmCard.id, "replaced");
  const kind = CONFIRM_KINDS[msg.kind] || "plan";
  const details = msg.say_as ? { ...msg.details, say_as: msg.say_as } : msg.details;
  const item = actionNode(kind, details);
  item.classList.add("logged", "confirm-card");
  item.prepend(el("div", "logged-head", CONFIRM_TITLES[kind]));
  const buttons = el("div", "confirm-buttons");
  const yes = el("button", "confirm-yes", "Confirm");
  const no = el("button", "confirm-no", "Cancel");
  yes.type = no.type = "button";
  const press = (accept) => {
    yes.disabled = no.disabled = true;
    if (session === s) sendJson(s, { type: "confirm", id, accept });
  };
  yes.addEventListener("click", () => press(true));
  no.addEventListener("click", () => press(false));
  buttons.append(yes, no);
  item.append(buttons, el("p", "action-meta", "Say yes, or press Confirm. Nothing is saved until you do."));
  confirmCard = { id, item, buttons };
  appendTranscriptItem(item);
}

function closeConfirm(id, outcome) {
  if (!confirmCard || confirmCard.id !== id) return;
  const { item, buttons } = confirmCard;
  confirmCard = null;
  // A confirmed write shows up as its own "Confirmed and raised" card, so drop this one.
  // A confirmed plan stays, without its buttons, to show each step as it runs.
  if (outcome === "confirmed" && item.classList.contains("action--plan")) {
    buttons.remove();
    item.lastElementChild.textContent = "Confirmed. Working through the steps…";
    planProgress = item;
  } else if (outcome === "confirmed") item.remove();
  else {
    buttons.remove();
    item.classList.add("confirm-card--closed");
    item.lastElementChild.textContent = CONFIRM_OUTCOMES[outcome] || "Closed, nothing saved";
  }
}

// The card of the plan that is running now; `plan_step` frames tick off its steps.
let planProgress = null;

function onPlanStep(msg) {
  const line = planProgress && planProgress.querySelector(`[data-step="${CSS.escape(str(msg.step))}"]`);
  if (!line) return;
  line.className = `plan-step plan-step--${str(msg.status)}`;
  line.querySelectorAll(".badge:not(.badge--high), .action-id, .plan-step-detail").forEach((node) => node.remove());
  if (msg.ref) line.append(el("span", "action-id", str(msg.ref)));
  line.append(el("span", "badge", STEP_STATUS[msg.status] || str(msg.status)));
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

// --------------------------------------------------------------------------
// Live trace: voice activity drawn like an ECG strip above the talk button
// --------------------------------------------------------------------------

// One heartbeat-shaped pulse, scaled by how loud the current speaker is.
const PULSE = [0, 0.1, 0.18, 0.08, 0, -0.22, 1, -0.5, 0, 0, 0.08, 0.2, 0.1, 0, 0, 0, 0, 0];
const TRACE_POINTS = 180;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const trace = {
  micLevel: 0,
  analyser: null,
  samples: null,
  points: new Float32Array(TRACE_POINTS),
  phase: 0,
  frame: 0,
  colors: { user: "#000", agent: "#000", idle: "#888" },

  readColors() {
    const css = getComputedStyle(document.documentElement);
    this.colors = {
      user: css.getPropertyValue("--trace-user").trim(),
      agent: css.getPropertyValue("--trace-agent").trim(),
      idle: css.getPropertyValue("--border").trim(),
    };
  },

  /** Tap the agent's playback so the trace follows what is actually heard. */
  attach(player) {
    this.analyser = null;
    try {
      const analyser = player.ctx.createAnalyser();
      analyser.fftSize = 256;
      player.gain.connect(analyser);
      this.analyser = analyser;
      this.samples = new Uint8Array(analyser.fftSize);
    } catch (_) {
      /* the trace is decoration; playback works without it */
    }
  },

  level(state) {
    if (state === "listening") {
      this.micLevel *= 0.9; // decay between mic chunks
      return this.micLevel;
    }
    if (state === "speaking" && this.analyser) {
      this.analyser.getByteTimeDomainData(this.samples);
      let peak = 0;
      for (const v of this.samples) peak = Math.max(peak, Math.abs(v - 128));
      return Math.min(1, (peak / 128) * 2.2);
    }
    return 0;
  },

  run() {
    if (this.frame || reducedMotion.matches) return this.draw("idle");
    const tick = () => {
      const state = dom.body.dataset.state;
      const level = this.level(state);
      if (level > 0.05 || this.phase > 0) this.phase = (this.phase + 1) % PULSE.length;
      this.points.copyWithin(0, 1);
      this.points[TRACE_POINTS - 1] = PULSE[this.phase] * Math.min(1, 0.25 + level);
      this.draw(state);
      const flat = !session && this.points.every((v) => v === 0);
      this.frame = flat ? 0 : requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  },

  draw(state) {
    const canvas = dom.trace;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.round(canvas.clientWidth * ratio);
    const height = Math.round(canvas.clientHeight * ratio);
    if (!width || !height) return;
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, width, height);
    ctx.lineWidth = 1.75 * ratio;
    ctx.lineJoin = "round";
    ctx.strokeStyle =
      state === "speaking" ? this.colors.agent : state === "listening" ? this.colors.user : this.colors.idle;
    ctx.beginPath();
    const mid = height / 2;
    const reach = height / 2 - 2 * ratio;
    for (let i = 0; i < TRACE_POINTS; i++) {
      const x = (i / (TRACE_POINTS - 1)) * width;
      const y = mid - this.points[i] * reach;
      if (i) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
    }
    ctx.stroke();
  },
};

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
    trace.attach(player);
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
  trace.run();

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
  trace.micLevel = Math.min(1, peak * 2.5);
  dom.talk.style.setProperty("--level", trace.micLevel.toFixed(2));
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
  dom.speedFirst.textContent = seconds(last);
  dom.speedAvg.textContent = seconds(avg);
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
      finishTurn();
      render();
      break;
    case "turn_complete":
      s.agentTurnOpen = false;
      closeBubble("user");
      closeBubble("agent");
      finishTurn();
      hideTool();
      break;
    case "tool":
      onTool(str(msg.name), msg.status);
      break;
    case "sources":
      renderSources(msg.sources);
      break;
    case "action": {
      const kind = msg.kind === "fault" || msg.kind === "plan" ? msg.kind : "ticket";
      if (kind === "plan" && planProgress) {
        planProgress.remove(); // the outcome card below replaces the progress card
        planProgress = null;
      }
      if (addAction(kind, msg.record, { prepend: true })) {
        const card = actionNode(kind, msg.record);
        card.classList.add("logged");
        const head = el("div", "logged-head");
        const done = { fault: "Confirmed and logged", ticket: "Confirmed and raised", plan: `Plan ${str(msg.record.status)}` };
        head.append(icon(ICON_CHECK), done[kind]);
        card.prepend(head);
        appendTranscriptItem(card);
      }
      break;
    }
    case "confirm":
      showConfirm(s, msg);
      break;
    case "plan_step":
      onPlanStep(msg);
      break;
    case "confirm_done":
      closeConfirm(str(msg.id), str(msg.outcome));
      break;
    case "gap":
      onGap();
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
  if (confirmCard) closeConfirm(confirmCard.id, "expired");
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

// Example questions on the empty screen go through the same path as typing.
dom.examples.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-q]");
  if (!button) return;
  dom.askInput.value = button.dataset.q;
  dom.ask.requestSubmit();
});

// Evidence is a rail on wide screens and a bottom sheet on phones.
function setSheet(open) {
  if (open) dom.body.dataset.sheet = "open";
  else delete dom.body.dataset.sheet;
  dom.scrim.hidden = !open;
  dom.sideOpen.setAttribute("aria-expanded", open ? "true" : "false");
}

dom.sideOpen.addEventListener("click", () => setSheet(dom.body.dataset.sheet !== "open"));
dom.sideClose.addEventListener("click", () => setSheet(false));
dom.scrim.addEventListener("click", () => setSheet(false));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  setSheet(false);
  dom.langMenu.open = false;
});
document.addEventListener("click", (event) => {
  if (dom.langMenu.open && !dom.langMenu.contains(event.target)) dom.langMenu.open = false;
});

dom.transcript.addEventListener("click", (event) => {
  const chip = event.target.closest("button[data-cite]");
  if (chip) showSource(Number(chip.dataset.cite));
});

dom.theme.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("voice-agent.theme", next);
  } catch (_) {
    /* storage blocked */
  }
  trace.readColors();
  trace.draw(dom.body.dataset.state);
});

window.addEventListener("resize", () => trace.draw(dom.body.dataset.state));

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
syncLanguageLabel();
render();
trace.readColors();
trace.draw("idle");
checkHealth();
