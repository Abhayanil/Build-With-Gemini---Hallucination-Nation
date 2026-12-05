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
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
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
