// Offline demo: a scripted stand-in for the server socket.
//
// It lets the page be shown with no server and no network. It speaks the same frames as
// /ws/live (docs/contracts.md) so the page's real rendering runs, but it is deliberately
// limited so that nothing scripted can pass for the real thing:
// - it never sends `sources`, `gap` or `action` frames, so no demo text is ever marked
//   "verified" and nothing appears under Actions;
// - it never sends audio;
// - it opens no connection and makes no request, so it cannot write a ticket or a fault;
// - a Confirm or Cancel press is answered with the outcome "demo" (nothing saved).
// The page labels everything it shows while a DemoSocket is in use: see app.js.

const OPEN_AFTER_MS = 60;
const LOOKUP_MS = 1400;

export class DemoSocket extends EventTarget {
  /**
   * @param {{answer: string, confirmQuestion: string, confirmSay: string,
   *   faultDescription: string}} script text already in the page's language
   */
  constructor(script) {
    super();
    this.script = script;
    this.readyState = 0; // CONNECTING
    this.bufferedAmount = 0;
    this.binaryType = "arraybuffer";
    this.timers = new Set();
    this.confirmSeq = 0;
    this.later(OPEN_AFTER_MS, () => {
      this.readyState = 1; // OPEN
      this.dispatchEvent(new Event("open"));
    });
  }

  later(ms, run) {
    const timer = setTimeout(() => {
      this.timers.delete(timer);
      if (this.readyState <= 1) run();
    }, ms);
    this.timers.add(timer);
  }

  emit(frame) {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(frame) }));
  }

  /** Frames from the page. Microphone audio (binary) is ignored. */
  send(data) {
    if (this.readyState !== 1 || typeof data !== "string") return;
    let frame;
    try {
      frame = JSON.parse(data);
    } catch (_) {
      return;
    }
    if (!frame || typeof frame !== "object") return;
    switch (frame.type) {
      case "start":
        // max_seconds 0: a demo has no time limit and nothing to bill.
        this.emit({ type: "ready", session_id: "demo", max_seconds: 0, profile: "auto", vad_gate: false });
        break;
      case "text":
        if (frame.text === this.script.confirmQuestion) this.sampleConfirm();
        else this.sampleLookup();
        break;
      case "confirm":
        this.emit({ type: "confirm_done", id: String(frame.id), outcome: "demo" });
        this.emit({ type: "turn_complete" });
        break;
      case "ping":
        this.emit({ type: "pong", t: frame.t });
        break;
      default:
        break;
    }
  }

  /** The three lookup steps, then a sample that says it is a sample. */
  sampleLookup() {
    this.emit({ type: "tool", name: "answer_from_knowledge", status: "started" });
    this.later(LOOKUP_MS, () => {
      this.emit({ type: "tool", name: "answer_from_knowledge", status: "done" });
      this.emit({ type: "transcript", role: "agent", text: this.script.answer, final: true });
      this.emit({ type: "turn_complete" });
    });
  }

  /** A confirmation card with made-up details. */
  sampleConfirm() {
    this.confirmSeq += 1;
    this.emit({ type: "transcript", role: "agent", text: this.script.confirmSay, final: true });
    this.emit({
      type: "confirm",
      id: `demo-${this.confirmSeq}`,
      kind: "fault",
      details: { device_id: "DEMO-000000", fault_code: "DEMO", description: this.script.faultDescription },
      expires_in: 120,
    });
    this.emit({ type: "turn_complete" });
  }

  close() {
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
    this.readyState = 3; // CLOSED
  }
}
