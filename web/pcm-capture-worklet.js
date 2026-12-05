// AudioWorklet processor: microphone float samples at the context rate in,
// 16-bit little-endian PCM mono at `targetRate` (16 kHz) out, in fixed chunks.
//
// Resampling is a windowed-sinc interpolator evaluated at arbitrary fractional
// input positions, so any input rate works (48000, 44100, 32000, 22050 ...),
// not only integer multiples of 16 kHz. The kernel's cutoff sits below the
// output Nyquist frequency, so it is also the anti-alias filter.
//
// This file runs in AudioWorkletGlobalScope. It must stay a classic,
// dependency-free script. `createResampler` is kept free of worklet globals so
// it can be exercised outside a browser.

const ZERO_CROSSINGS = 16; // kernel half-width, in zero crossings of the sinc
const TABLE_RES = 64; // kernel table entries per input sample
const CUTOFF = 0.43; // -6 dB point, as a fraction of the lower sample rate

/**
 * Streaming resampler. `push(input, emit)` consumes a Float32Array block and
 * calls `emit(sample)` for every output sample that became computable.
 */
function createResampler(inRate, outRate) {
  if (inRate === outRate) {
    return {
      push(input, emit) {
        for (let i = 0; i < input.length; i++) emit(input[i]);
      },
    };
  }

  // Normalised cutoff in cycles per input sample.
  const fc = (CUTOFF * Math.min(inRate, outRate)) / inRate;
  // Half-width of the kernel in input samples (real-valued).
  const halfWidth = ZERO_CROSSINGS / (2 * fc);
  // table[i] = kernel(i / TABLE_RES - halfWidth), plus guard entries of zero.
  const tableLen = Math.ceil(2 * halfWidth * TABLE_RES) + 3;
  const table = new Float32Array(tableLen);
  for (let i = 0; i < tableLen; i++) {
    const d = i / TABLE_RES - halfWidth;
    const u = d / halfWidth;
    if (u <= -1 || u >= 1) continue;
    const x = 2 * fc * d * Math.PI;
    const sinc = Math.abs(x) < 1e-9 ? 1 : Math.sin(x) / x;
    const win = 0.42 + 0.5 * Math.cos(Math.PI * u) + 0.08 * Math.cos(2 * Math.PI * u);
    table[i] = sinc * win;
  }

  let buf = new Float32Array(Math.ceil(2 * halfWidth) + 4096);
  let fill = 0; // valid samples in buf
  // Output sample n sits at input position n * inRate / outRate. Positions are
  // tracked as (outCount, inBase) with periodic exact wrap-around, so there is
  // no drift however long the stream runs.
  let outCount = 0; // outputs produced since the last wrap
  let inBase = 0; // input samples already dropped from the front of buf

  return {
    push(input, emit) {
      if (fill + input.length > buf.length) {
        const bigger = new Float32Array((fill + input.length) * 2);
        bigger.set(buf.subarray(0, fill));
        buf = bigger;
      }
      buf.set(input, fill);
      fill += input.length;

      let t = (outCount * inRate) / outRate - inBase;
      for (;;) {
        const hi = Math.floor(t + halfWidth);
        if (hi >= fill) break; // need more input before this output
        let lo = Math.ceil(t - halfWidth);
        if (lo < 0) lo = 0; // stream start: samples before 0 count as absent
        let acc = 0;
        let wsum = 0;
        for (let k = lo; k <= hi; k++) {
          const x = (k - t + halfWidth) * TABLE_RES;
          const i = x | 0;
          const w = table[i] + (table[i + 1] - table[i]) * (x - i);
          acc += buf[k] * w;
          wsum += w;
        }
        // Dividing by the weight sum keeps DC gain at exactly 1 for every
        // fractional phase.
        emit(wsum > 1e-6 || wsum < -1e-6 ? acc / wsum : 0);

        outCount++;
        if (outCount >= outRate) {
          // outRate outputs span exactly inRate inputs.
          outCount -= outRate;
          inBase -= inRate;
        }
        t = (outCount * inRate) / outRate - inBase;
      }

      // Drop input no future output can reach.
      let drop = Math.ceil(t - halfWidth);
      if (drop > fill) drop = fill;
      if (drop > 0) {
        buf.copyWithin(0, drop, fill);
        fill -= drop;
        inBase += drop;
      }
    },
  };
}

function floatToPcm16(v) {
  if (v > 1) v = 1;
  else if (v < -1) v = -1;
  return Math.round(v < 0 ? v * 32768 : v * 32767);
}

if (typeof AudioWorkletProcessor !== "undefined") {
  class PcmCaptureProcessor extends AudioWorkletProcessor {
    constructor(options) {
      super();
      const opts = (options && options.processorOptions) || {};
      const targetRate = opts.targetRate || 16000;
      const chunkMs = opts.chunkMs || 20;
      this.chunkSize = Math.max(1, Math.round((targetRate * chunkMs) / 1000));
      this.chunk = new Int16Array(this.chunkSize);
      this.chunkFill = 0;
      this.alive = true;
      // `sampleRate` is the AudioWorkletGlobalScope global: the real rate of
      // the context, whatever the hardware chose.
      this.resampler = createResampler(sampleRate, targetRate);
      this.emit = (v) => {
        this.chunk[this.chunkFill++] = floatToPcm16(v);
        if (this.chunkFill === this.chunkSize) {
          const out = this.chunk;
          this.chunk = new Int16Array(this.chunkSize);
          this.chunkFill = 0;
          // Typed arrays use platform byte order, which is little-endian on
          // every platform browsers ship on.
          this.port.postMessage(out.buffer, [out.buffer]);
        }
      };
      this.port.onmessage = (event) => {
        if (event.data === "stop") this.alive = false;
      };
    }

    process(inputs) {
      if (!this.alive) return false;
      const channel = inputs[0] && inputs[0][0];
      if (channel && channel.length) this.resampler.push(channel, this.emit);
      return true;
    }
  }

  registerProcessor("pcm-capture", PcmCaptureProcessor);
}
