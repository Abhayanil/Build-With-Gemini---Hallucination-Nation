// Microphone capture: getUserMedia -> AudioWorklet (resample to 16 kHz PCM16)
// -> onChunk(ArrayBuffer). See pcm-capture-worklet.js for the resampler.

const TARGET_RATE = 16000;
const CHUNK_MS = 20;

export class MicError extends Error {
  /** @param {"denied"|"unavailable"|"insecure"|"unsupported"|"failed"} kind */
  constructor(kind, message) {
    super(message);
    this.name = "MicError";
    this.kind = kind;
  }
}

function describe(err) {
  const name = err && err.name;
  if (name === "NotAllowedError" || name === "SecurityError") {
    return new MicError(
      "denied",
      "Microphone access is blocked. Allow it for this site in the browser settings, then start again.",
    );
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return new MicError("unavailable", "No microphone was found on this device.");
  }
  if (name === "NotReadableError" || name === "AbortError") {
    return new MicError(
      "unavailable",
      "The microphone is in use by another app. Close it and start again.",
    );
  }
  return new MicError("failed", "Could not start the microphone.");
}

export class MicCapture {
  /**
   * @param {{onChunk:(pcm:ArrayBuffer)=>void, onEnded?:()=>void}} handlers
   *   onChunk receives PCM 16-bit LE mono 16 kHz, CHUNK_MS long.
   *   onEnded fires if the device goes away or permission is revoked mid-session.
   */
  constructor({ onChunk, onEnded }) {
    this.onChunk = onChunk;
    this.onEnded = onEnded || (() => {});
    this.ctx = null;
    this.stream = null;
    this.source = null;
    this.node = null;
    this.sink = null;
    this.stopped = false;
    // Chrome on Android puts the phone in call mode when a page asks for echo
    // cancellation, and call mode plays everything on the earpiece. So on Android the
    // microphone is opened without it and the agent's voice stays on the loudspeaker.
    // The page then has to keep the agent's own voice out of the microphone itself:
    // see `openSpeaker` in app.js.
    this.openSpeaker = /Android/.test(navigator.userAgent || "");
  }

  /**
   * Create the AudioContext. Call synchronously inside the user gesture so
   * browsers with autoplay restrictions let it run.
   */
  prepare() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx || !window.AudioWorkletNode) {
      throw new MicError("unsupported", "This browser cannot capture audio. Use a current Chrome, Edge, Safari or Firefox.");
    }
    // Default sample rate: whatever the hardware runs at. The worklet
    // resamples to 16 kHz itself.
    this.ctx = new Ctx({ latencyHint: "interactive" });
    this.ctx.resume().catch(() => {});
  }

  /** Ask for the microphone and start streaming chunks. Rejects with MicError. */
  async start() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new MicError(
        window.isSecureContext ? "unsupported" : "insecure",
        window.isSecureContext
          ? "This browser cannot capture audio."
          : "The microphone only works over HTTPS or on localhost. Open this page with https://.",
      );
    }
    if (!this.ctx) this.prepare();

    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: !this.openSpeaker,
          noiseSuppression: true,
          autoGainControl: true,
          // Stronger suppression of background voices where the browser has it;
          // browsers that do not know the constraint ignore it.
          voiceIsolation: true,
        },
        video: false,
      });
    } catch (err) {
      throw describe(err);
    }
    if (this.stopped) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    this.stream = stream;

    try {
      await this.ctx.audioWorklet.addModule(new URL("./pcm-capture-worklet.js", import.meta.url));
      if (this.stopped) return;
      await this.ctx.resume();
      if (this.stopped) return;

      this.source = this.ctx.createMediaStreamSource(stream);
      this.node = new AudioWorkletNode(this.ctx, "pcm-capture", {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
        // Force a mono down-mix of whatever the device delivers.
        channelCount: 1,
        channelCountMode: "explicit",
        channelInterpretation: "speakers",
        processorOptions: { targetRate: TARGET_RATE, chunkMs: CHUNK_MS },
      });
      this.node.port.onmessage = (event) => {
        if (!this.stopped) this.onChunk(event.data);
      };
      // The node writes silence to its output. Routing it through a muted gain
      // to the destination keeps the graph pulled in every browser.
      this.sink = this.ctx.createGain();
      this.sink.gain.value = 0;
      this.source.connect(this.node);
      this.node.connect(this.sink);
      this.sink.connect(this.ctx.destination);
    } catch (err) {
      if (this.stopped) return;
      this.stop();
      throw err instanceof MicError ? err : new MicError("failed", "Could not start the microphone.");
    }

    for (const track of stream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        if (!this.stopped) this.onEnded();
      });
    }
  }

  /** Sample rate the microphone graph actually runs at (for diagnostics). */
  get inputRate() {
    return this.ctx ? this.ctx.sampleRate : 0;
  }

  /** Release the microphone, the worklet and the context. Safe to call twice. */
  stop() {
    this.stopped = true;
    if (this.node) {
      this.node.port.onmessage = null;
      try {
        this.node.port.postMessage("stop");
      } catch (_) {
        /* port already closed */
      }
      try {
        this.node.disconnect();
      } catch (_) {
        /* not connected */
      }
    }
    for (const n of [this.source, this.sink]) {
      if (!n) continue;
      try {
        n.disconnect();
      } catch (_) {
        /* not connected */
      }
    }
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    if (this.ctx && this.ctx.state !== "closed") this.ctx.close().catch(() => {});
    this.node = this.source = this.sink = this.stream = this.ctx = null;
  }
}

// Voice gate levels, as chunk peaks in [0, 1].
const GATE_OPEN_PEAK = 0.03; // quietest peak that can open the gate
const GATE_OPEN_PEAK_AGENT = 0.06; // while the agent talks: its echo must not open it
const GATE_MAX_PEAK = 0.5; // the gate must stay openable however loud the room is
const GATE_FLOOR_FACTOR = 3; // speech has to stand this far above the noise floor
const GATE_KEEP_FACTOR = 0.6; // an open gate stays open on quieter speech
// The noise floor follows the quiet end of what the microphone hears: it drops
// fast, rises in about 0.4 s while the gate is closed, and rises very slowly
// (about 10 s) while it is open. The slow rise is what lets the gate close again
// under a steady hum that was loud enough to open it, without closing on speech.
const GATE_FLOOR_FALL = 0.2;
const GATE_FLOOR_RISE = 0.05;
const GATE_FLOOR_RISE_OPEN = 0.002;

/**
 * Client-side voice gate: decides which microphone chunks are worth sending, so
 * silence is not streamed (and billed) for the whole session.
 *
 * It only saves audio; the Live API still decides where a turn starts and ends.
 * For that to work the gate is generous on both sides of speech:
 * - the last `prerollMs` before the gate opens are sent too, so the first
 *   syllable is not clipped;
 * - the gate stays open for `hangoverMs` after the last loud chunk. That has to
 *   be longer than the server's end-of-speech silence (900 ms in the noisy
 *   profile), or the server would never hear the pause that ends the turn.
 *
 * Pure logic, no browser APIs, so it can be exercised outside a browser.
 */
export class VoiceGate {
  constructor({ prerollMs = 400, hangoverMs = 1500, chunkMs = CHUNK_MS } = {}) {
    this.prerollChunks = Math.max(1, Math.round(prerollMs / chunkMs));
    this.hangoverChunks = Math.max(1, Math.round(hangoverMs / chunkMs));
    this.preroll = [];
    this.open = false;
    this.quiet = 0; // chunks since the last loud one, while open
    this.floor = 0.01; // running estimate of the room's noise peak
  }

  /** Peak a chunk must exceed to open the gate right now. */
  threshold(agentSpeaking) {
    const base = agentSpeaking ? GATE_OPEN_PEAK_AGENT : GATE_OPEN_PEAK;
    return Math.min(GATE_MAX_PEAK, Math.max(base, GATE_FLOOR_FACTOR * this.floor));
  }

  /**
   * Feed one chunk.
   * @param {ArrayBuffer} pcm the chunk
   * @param {number} peak its peak level in [0, 1]
   * @param {boolean} agentSpeaking true while agent audio is playing
   * @returns {{send: ArrayBuffer[], ended: boolean}} chunks to send now, in
   *   order, and whether the gate just closed (tell the server the audio paused).
   */
  push(pcm, peak, agentSpeaking) {
    const threshold = this.threshold(agentSpeaking);
    if (this.open) {
      this.track(peak, GATE_FLOOR_RISE_OPEN);
      if (peak > threshold * GATE_KEEP_FACTOR) this.quiet = 0;
      else this.quiet += 1;
      if (this.quiet > this.hangoverChunks) {
        this.open = false;
        this.quiet = 0;
        this.preroll = [pcm];
        return { send: [], ended: true };
      }
      return { send: [pcm], ended: false };
    }
    if (peak > threshold) {
      const send = this.preroll;
      send.push(pcm);
      this.preroll = [];
      this.open = true;
      this.quiet = 0;
      return { send, ended: false };
    }
    this.track(peak, GATE_FLOOR_RISE);
    this.preroll.push(pcm);
    if (this.preroll.length > this.prerollChunks) this.preroll.shift();
    return { send: [], ended: false };
  }

  /** Move the noise floor towards this chunk's peak. */
  track(peak, rise) {
    this.floor += (peak < this.floor ? GATE_FLOOR_FALL : rise) * (peak - this.floor);
  }
}

const SILENCE_DB = -100;

/** RMS level of a PCM16 chunk in dBFS (0 is full scale); -100 for digital silence. */
export function pcmRmsDb(buffer) {
  const samples = new Int16Array(buffer);
  if (!samples.length) return SILENCE_DB;
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  const rms = Math.sqrt(sum / samples.length) / 32768;
  return rms > 0 ? Math.max(SILENCE_DB, 20 * Math.log10(rms)) : SILENCE_DB;
}

/**
 * Microphone check: listens to the first `ms` of a session and estimates how loud the
 * room is when nobody speaks.
 *
 * The noise floor is the level that a fifth of the chunks stay under, so a user who
 * starts talking straight away does not make a quiet room look noisy. The level is
 * measured after the browser's own noise suppression and gain control, which is what
 * the agent hears too.
 *
 * Pure logic, no browser APIs.
 */
export class NoiseCheck {
  constructor({ ms = 2000, chunkMs = CHUNK_MS } = {}) {
    this.needed = Math.max(1, Math.round(ms / chunkMs));
    this.levels = [];
    this.lastDb = SILENCE_DB;
  }

  /** Feed one chunk. @returns {boolean} true once enough has been heard */
  push(pcm) {
    if (this.done) return true;
    this.lastDb = pcmRmsDb(pcm);
    this.levels.push(this.lastDb);
    return this.done;
  }

  get done() {
    return this.levels.length >= this.needed;
  }

  /** How far through the check, 0 to 1. */
  get progress() {
    return Math.min(1, this.levels.length / this.needed);
  }

  /** Noise floor in dBFS so far. */
  floorDb() {
    if (!this.levels.length) return SILENCE_DB;
    const sorted = [...this.levels].sort((a, b) => a - b);
    return sorted[Math.floor((sorted.length - 1) * 0.2)];
  }
}

/** Peak level of a PCM16 chunk in [0, 1], for the level ring. */
export function pcmPeak(buffer) {
  const samples = new Int16Array(buffer);
  let peak = 0;
  for (let i = 0; i < samples.length; i++) {
    const v = samples[i] < 0 ? -samples[i] : samples[i];
    if (v > peak) peak = v;
  }
  return peak / 32768;
}
