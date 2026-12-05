// Agent audio playback: a FIFO of PCM16 chunks played at the context rate (24 kHz).
// {type: 'flush'} drops everything queued, which is how barge-in stops the agent instantly.
class PlaybackProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.queue = []
    this.current = null
    this.offset = 0
    this.wasPlaying = false
    this.port.onmessage = (event) => {
      const data = event.data
      if (data instanceof ArrayBuffer) {
        const pcm = new Int16Array(data)
        const samples = new Float32Array(pcm.length)
        for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 0x8000
        this.queue.push(samples)
      } else if (data && data.type === 'flush') {
        this.queue = []
        this.current = null
        this.offset = 0
      }
    }
  }

  process(_inputs, outputs) {
    const out = outputs[0][0]
    let written = 0
    while (written < out.length) {
      if (!this.current) {
        this.current = this.queue.shift() || null
        this.offset = 0
        if (!this.current) break
      }
      const n = Math.min(out.length - written, this.current.length - this.offset)
      out.set(this.current.subarray(this.offset, this.offset + n), written)
      written += n
      this.offset += n
      if (this.offset >= this.current.length) this.current = null
    }
    if (written < out.length) out.fill(0, written)

    const playing = written > 0
    if (playing !== this.wasPlaying) {
      this.wasPlaying = playing
      this.port.postMessage({ type: playing ? 'playing' : 'idle' })
    }
    return true
  }
}

registerProcessor('rozcare-playback', PlaybackProcessor)
