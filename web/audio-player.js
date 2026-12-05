// Gapless playback of streamed PCM 16-bit LE mono 24 kHz, with instant flush
// for barge-in.

const SAMPLE_RATE = 24000;
// Head start given to the first chunk after silence, so later chunks that
// arrive with network jitter can still be scheduled back to back.
const LEAD_SECONDS = 0.06;

export class PcmPlayer {
  /** @param {{onPlayingChange?:(playing:boolean)=>void}} handlers */
  constructor({ onPlayingChange } = {}) {
    this.onPlayingChange = onPlayingChange || (() => {});
    this.ctx = null;
    this.gain = null;
    this.sources = new Set();
    this.nextTime = 0;
    this.playing = false;
    this.carry = null; // odd trailing byte of a frame, if any
  }

  /** Create the AudioContext. Call synchronously inside the user gesture. */
  init() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) throw new Error("This browser cannot play audio.");
    try {
      // Running the context at the stream's rate avoids per-chunk resampling.
      this.ctx = new Ctx({ sampleRate: SAMPLE_RATE, latencyHint: "interactive" });
    } catch (_) {
      this.ctx = new Ctx(); // buffers are still 24 kHz; the browser resamples
    }
    this._newGain();
    this.ctx.resume().catch(() => {});
  }

  _newGain() {
    this.gain = this.ctx.createGain();
    this.gain.connect(this.ctx.destination);
  }

  _setPlaying(playing) {
    if (this.playing === playing) return;
    this.playing = playing;
    this.onPlayingChange(playing);
  }

  /** Queue one binary frame from the server. */
  enqueue(arrayBuffer) {
    const ctx = this.ctx;
    if (!ctx || ctx.state === "closed") return;
    if (ctx.state !== "running") ctx.resume().catch(() => {});

    let bytes = new Uint8Array(arrayBuffer);
    if (this.carry) {
      const joined = new Uint8Array(bytes.length + 1);
      joined[0] = this.carry[0];
      joined.set(bytes, 1);
      bytes = joined;
      this.carry = null;
    }
    if (bytes.length & 1) {
      this.carry = bytes.slice(bytes.length - 1);
      bytes = bytes.subarray(0, bytes.length - 1);
    }
    const count = bytes.length >> 1;
    if (!count) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const buffer = ctx.createBuffer(1, count, SAMPLE_RATE);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < count; i++) data[i] = view.getInt16(i * 2, true) / 32768;

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(this.gain);

    const now = ctx.currentTime;
    // Nothing queued, or the queue ran dry: restart with a little lead.
    if (this.nextTime < now + 0.005) this.nextTime = now + LEAD_SECONDS;
    source.start(this.nextTime);
    // Advance by the exact sample count so consecutive buffers butt together.
    this.nextTime += count / SAMPLE_RATE;

    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      try {
        source.disconnect();
      } catch (_) {
        /* already gone */
      }
      if (!this.sources.size) this._setPlaying(false);
    };
    this._setPlaying(true);
  }

  /** Barge-in: silence at once and forget everything queued. */
  flush() {
    if (!this.ctx) return;
    // Cutting the output path silences audio before the stop() calls land.
    try {
      this.gain.disconnect();
    } catch (_) {
      /* not connected */
    }
    for (const source of this.sources) {
      source.onended = null;
      try {
        source.stop();
      } catch (_) {
        /* never started */
      }
      try {
        source.disconnect();
      } catch (_) {
        /* already gone */
      }
    }
    this.sources.clear();
    this.nextTime = 0;
    this.carry = null;
    if (this.ctx.state !== "closed") this._newGain();
    this._setPlaying(false);
  }

  /** Stop playback and release the context. Safe to call twice. */
  close() {
    if (!this.ctx) return;
    this.flush();
    if (this.ctx.state !== "closed") this.ctx.close().catch(() => {});
    this.ctx = null;
    this.gain = null;
  }
}
