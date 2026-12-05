// Browser audio for a RozCare web call.
// Mic -> AudioWorklet -> PCM16 mono 16 kHz, 20 ms frames (handed to onFrame).
// Agent PCM16 24 kHz -> AudioWorklet FIFO -> speakers; flush() empties it on barge-in.

const OUTPUT_RATE = 24000

export type PlaybackState = 'playing' | 'idle'

export class AudioEngine {
  private captureCtx: AudioContext | null = null
  private playbackCtx: AudioContext | null = null
  private stream: MediaStream | null = null
  private captureNode: AudioWorkletNode | null = null
  private playbackNode: AudioWorkletNode | null = null
  private outputEl: HTMLAudioElement | null = null

  /**
   * Must be called from a user gesture (tap/click) so mobile browsers allow audio.
   * Contexts are created before the first await to stay inside the gesture.
   */
  async start(
    onFrame: (pcm16: ArrayBuffer) => void,
    onPlayback?: (state: PlaybackState) => void,
  ): Promise<void> {
    this.captureCtx = new AudioContext()
    this.playbackCtx = new AudioContext({ sampleRate: OUTPUT_RATE })
    const resumed = Promise.all([this.captureCtx.resume(), this.playbackCtx.resume()])

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    })
    await resumed
    await Promise.all([
      this.captureCtx.audioWorklet.addModule('/worklets/capture.js'),
      this.playbackCtx.audioWorklet.addModule('/worklets/playback.js'),
    ])

    // Capture: mic -> worklet. The worklet is not connected to the speakers.
    const source = this.captureCtx.createMediaStreamSource(this.stream)
    this.captureNode = new AudioWorkletNode(this.captureCtx, 'rozcare-capture', {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      channelCount: 1,
    })
    this.captureNode.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onFrame(e.data)
    source.connect(this.captureNode)

    // Playback: worklet -> MediaStream -> <audio>. Routing through a media element keeps the
    // agent's voice in the browser's echo-cancellation reference, so it does not hear itself.
    this.playbackNode = new AudioWorkletNode(this.playbackCtx, 'rozcare-playback', {
      numberOfInputs: 0,
      numberOfOutputs: 1,
      outputChannelCount: [1],
    })
    this.playbackNode.port.onmessage = (e: MessageEvent<{ type: PlaybackState }>) =>
      onPlayback?.(e.data.type)
    const sink = this.playbackCtx.createMediaStreamDestination()
    this.playbackNode.connect(sink)
    this.outputEl = new Audio()
    this.outputEl.srcObject = sink.stream
    try {
      await this.outputEl.play()
    } catch {
      // Some browsers refuse media-element playback here; fall back to the context output.
      this.outputEl = null
      this.playbackNode.disconnect()
      this.playbackNode.connect(this.playbackCtx.destination)
    }
  }

  play(pcm16: ArrayBuffer): void {
    this.playbackNode?.port.postMessage(pcm16, [pcm16])
  }

  /** Drop all queued agent audio immediately (barge-in). */
  flush(): void {
    this.playbackNode?.port.postMessage({ type: 'flush' })
  }

  setMuted(muted: boolean): void {
    this.stream?.getAudioTracks().forEach((t) => (t.enabled = !muted))
  }

  async stop(): Promise<void> {
    this.flush()
    this.stream?.getTracks().forEach((t) => t.stop())
    this.captureNode?.disconnect()
    this.playbackNode?.disconnect()
    if (this.outputEl) {
      this.outputEl.pause()
      this.outputEl.srcObject = null
    }
    await Promise.allSettled([this.captureCtx?.close(), this.playbackCtx?.close()])
    this.captureCtx = this.playbackCtx = null
    this.stream = null
    this.captureNode = this.playbackNode = null
    this.outputEl = null
  }
}
