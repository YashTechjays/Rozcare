// Mic capture: Float32 at the context's native rate -> PCM16 LE mono 16 kHz, 20 ms frames.
// Downsampling is a running box-filter average, which is enough for speech going to an ASR model.
const TARGET_RATE = 16000
const FRAME_SAMPLES = 320 // 20 ms at 16 kHz

class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.ratio = sampleRate / TARGET_RATE // input samples per output sample (e.g. 3 for 48 kHz)
    this.phase = 0
    this.sum = 0
    this.count = 0
    this.frame = new Int16Array(FRAME_SAMPLES)
    this.index = 0
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0]
    if (!channel) return true
    for (let i = 0; i < channel.length; i++) {
      this.sum += channel[i]
      this.count++
      this.phase += 1
      if (this.phase >= this.ratio) {
        this.phase -= this.ratio
        this.push(this.sum / this.count)
        this.sum = 0
        this.count = 0
      }
    }
    return true
  }

  push(sample) {
    const s = Math.max(-1, Math.min(1, sample))
    this.frame[this.index++] = s < 0 ? s * 0x8000 : s * 0x7fff
    if (this.index === FRAME_SAMPLES) {
      const buffer = this.frame.buffer
      this.port.postMessage(buffer, [buffer])
      this.frame = new Int16Array(FRAME_SAMPLES)
      this.index = 0
    }
  }
}

registerProcessor('rozcare-capture', CaptureProcessor)
