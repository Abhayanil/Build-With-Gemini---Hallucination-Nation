// Gapless playback of streamed PCM 16-bit LE mono 24 kHz, with instant flush
// for barge-in.

const SAMPLE_RATE = 24000;
// Head start given to the first chunk after silence, so later chunks that
// arrive with network jitter can still be scheduled back to back.
const LEAD_SECONDS = 0.06;

/** iPhone or iPad (an iPad can call itself a Mac; it is the Mac with a touch screen). */
function isIos() {
  const ua = navigator.userAgent || "";
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}

function isPhone() {
  return isIos() || /Android/.test(navigator.userAgent || "");
}

/**
 * Tell iOS what the page is doing with sound (Safari 16.4 and later; ignored elsewhere).
 * "playback" plays on the loudspeaker even when the ring switch is on silent; with the
 * microphone open it must be "play-and-record", which Safari also sends to the loudspeaker
 * unless a headset is connected.
 */
export function setAudioSession(type) {
  try {
    if (navigator.audioSession) navigator.audioSession.type = type;
  } catch (_) {
    /* an older Safari that does not know the type */
  }
}

export class PcmPlayer {
  /** @param {{onPlayingChange?:(playing:boolean)=>void}} handlers */
  constructor({ onPlayingChange } = {}) {
    this.onPlayingChange = onPlayingChange || (() => {});
    this.ctx = null;
    this.gain = null;
    // Where sound leaves the graph: the context's own output, or on iOS an <audio>
    // element fed by the graph.
    this.output = null;
    this.element = null;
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
    this.output = this.ctx.destination;
    if (isIos()) this._routeThroughElement();
    this._newGain();
    this.ctx.resume().catch(() => {});
  }

  /**
   * On iOS, Web Audio by itself is silenced by the ring switch and, with the microphone
   * open, can come out of the earpiece. Sound played by an <audio> element is treated as
   * media: it ignores the ring switch and uses the loudspeaker. So the graph feeds one.
   */
  _routeThroughElement() {
    try {
      const sink = this.ctx.createMediaStreamDestination();
      const element = new Audio();
      element.setAttribute("playsinline", "");
      element.srcObject = sink.stream;
      // init() runs inside the tap, so this play() is allowed.
      const playing = element.play();
      if (playing && playing.catch) playing.catch(() => {});
      this.output = sink;
      this.element = element;
      setAudioSession("playback");
    } catch (_) {
      this.output = this.ctx.destination; // plain Web Audio output, as before
      this.element = null;
    }
  }

  /**
   * On a phone with the microphone open, some browsers send the sound to the earpiece.
   * Where the browser lists its outputs (Chrome on Android), pick the loudspeaker, unless
   * a headset is connected. Call after the microphone was allowed: outputs have no names
   * before that. Does nothing where outputs cannot be chosen.
   */
  async preferLoudspeaker() {
    const ctx = this.ctx;
    const media = navigator.mediaDevices;
    if (!ctx || !isPhone() || !media || !media.enumerateDevices) return;
    try {
      const outputs = (await media.enumerateDevices()).filter((d) => d.kind === "audiooutput");
      if (outputs.some((d) => /wired|bluetooth|usb|headphone/i.test(d.label))) return;
      const speaker = outputs.find((d) => /speaker/i.test(d.label));
      if (!speaker || this.ctx !== ctx || ctx.state === "closed") return;
      if (this.element && this.element.setSinkId) await this.element.setSinkId(speaker.deviceId);
      else if (ctx.setSinkId) await ctx.setSinkId(speaker.deviceId);
    } catch (_) {
      /* the browser keeps its own choice */
    }
  }

  _newGain() {
    this.gain = this.ctx.createGain();
    this.gain.connect(this.output);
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
    if (this.element) {
      this.element.pause();
      this.element.srcObject = null;
      this.element = null;
    }
    if (this.ctx.state !== "closed") this.ctx.close().catch(() => {});
    this.ctx = null;
    this.gain = null;
    this.output = null;
  }
}
