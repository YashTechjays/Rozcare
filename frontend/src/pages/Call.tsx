import { useEffect, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { AudioEngine } from '../lib/audio.ts'
import {
  callSocketUrl,
  createCall,
  getElder,
  type CallSummary,
  type Elder,
  type Lang,
  type LatencyEvent,
  type ServerEvent,
  type Speaker,
} from '../lib/api.ts'

type Status = 'idle' | 'connecting' | 'live' | 'ending' | 'ended' | 'error'
type Caption = { speaker: Speaker; text: string }

const END_GRACE_MS = 3000

const LABELS: Record<Lang, Record<string, string>> = {
  hi: {
    call: 'RozCare को कॉल करें',
    connecting: 'जोड़ रहे हैं…',
    end: 'कॉल खत्म करें',
    mute: 'म्यूट',
    unmute: 'अनम्यूट',
    ended: 'कॉल खत्म हुई',
    you: 'आप',
    noted: 'दर्ज किया',
    informed: 'दीदी को बता दिया',
  },
  en: {
    call: 'Call RozCare',
    connecting: 'Connecting…',
    end: 'End call',
    mute: 'Mute',
    unmute: 'Unmute',
    ended: 'Call ended',
    you: 'You',
    noted: 'Noted',
    informed: 'Care manager informed',
  },
}

function median(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.ceil(sorted.length / 2) - 1]
}

export default function Call() {
  const { elderId = 'kamla' } = useParams()
  const [elder, setElder] = useState<Elder | null>(null)
  const [lang, setLang] = useState<Lang>('hi')
  const [toast, setToast] = useState<string | null>(null)
  const [status, setStatus] = useState<Status>('idle')
  const [captions, setCaptions] = useState<Caption[]>([])
  const [latencies, setLatencies] = useState<LatencyEvent[]>([])
  const [bargeIns, setBargeIns] = useState(0)
  const [agentSpeaking, setAgentSpeaking] = useState(false)
  const [muted, setMuted] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [summary, setSummary] = useState<CallSummary | null>(null)

  const engineRef = useRef<AudioEngine | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const errorRef = useRef<string | null>(null)
  const cancelledRef = useRef(false)
  const hangupRef = useRef(false)
  const speakingRef = useRef(false)

  useEffect(() => {
    getElder(elderId).then(
      (e) => {
        setElder(e)
        setLang(e.language)
      },
      () => setError(`Unknown elder "${elderId}"`),
    )
  }, [elderId])

  useEffect(
    () => () => {
      wsRef.current?.close()
      void engineRef.current?.stop()
    },
    [],
  )

  const fail = (message: string) => {
    errorRef.current = message
    setError(message)
  }

  const handleEvent = (event: ServerEvent, engine: AudioEngine) => {
    switch (event.type) {
      case 'ready':
        setStatus('live')
        break
      case 'interrupted':
        engine.flush() // barge-in: stop the agent's voice now
        setBargeIns((n) => n + 1)
        break
      case 'transcript':
        setCaptions((prev) => {
          const last = prev[prev.length - 1]
          if (last && last.speaker === event.speaker) {
            return [...prev.slice(0, -1), { ...last, text: last.text + event.text }]
          }
          return [...prev, { speaker: event.speaker, text: event.text }]
        })
        break
      case 'latency':
        setLatencies((prev) => [...prev, event])
        break
      case 'tool':
        if (event.status === 'logged') flash('noted')
        if (event.name === 'raise_alert' && event.status === 'raised') flash('informed')
        break
      case 'agent_hangup':
        // The agent said goodbye: hang up once its last words have played.
        hangupRef.current = true
        if (!speakingRef.current) window.setTimeout(endCall, 600)
        break
      case 'error':
        fail(event.message)
        break
      case 'closed':
        setSummary(event.summary)
        break
    }
  }

  const flash = (key: 'noted' | 'informed') => {
    setToast(key)
    window.setTimeout(() => setToast(null), 2500)
  }

  const startCall = async () => {
    hangupRef.current = false
    setStatus('connecting')
    setCaptions([])
    setLatencies([])
    setBargeIns(0)
    setSummary(null)
    setMuted(false)
    setError(null)
    errorRef.current = null
    cancelledRef.current = false

    const engine = new AudioEngine()
    engineRef.current = engine
    let ws: WebSocket | null = null
    try {
      // Audio first (inside the tap), so the agent's greeting is never dropped.
      await engine.start(
        (frame) => {
          if (ws?.readyState === WebSocket.OPEN) ws.send(frame)
        },
        (state) => {
          speakingRef.current = state === 'playing'
          setAgentSpeaking(speakingRef.current)
          if (state === 'idle' && hangupRef.current) endCall()
        },
      )
    } catch (e) {
      await engine.stop()
      if (cancelledRef.current) return
      fail(`Microphone unavailable: ${String(e)}`)
      setStatus('error')
      return
    }
    if (cancelledRef.current) {
      // the caller pressed End while the mic permission prompt was still open
      await engine.stop()
      return
    }

    let callId: string
    try {
      callId = (await createCall(elderId, lang)).id
    } catch (e) {
      await engine.stop()
      fail(`Could not start the call: ${String(e)}`)
      setStatus('error')
      return
    }
    if (cancelledRef.current) {
      await engine.stop()
      return
    }
    ws = new WebSocket(callSocketUrl(callId, lang))
    ws.binaryType = 'arraybuffer'
    wsRef.current = ws
    ws.onmessage = (msg: MessageEvent<ArrayBuffer | string>) => {
      if (msg.data instanceof ArrayBuffer) engine.play(msg.data)
      else handleEvent(JSON.parse(msg.data) as ServerEvent, engine)
    }
    ws.onerror = () => fail('Connection to RozCare failed')
    ws.onclose = () => {
      void engine.stop()
      setAgentSpeaking(false)
      setStatus(errorRef.current ? 'error' : 'ended')
    }
  }

  function endCall() {
    hangupRef.current = false
    const ws = wsRef.current
    if (!ws || ws.readyState === WebSocket.CLOSED) {
      // No socket yet: startCall sees the flag once the mic prompt resolves and tears down.
      cancelledRef.current = true
      setStatus('idle')
      return
    }
    setStatus('ending')
    if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'end' }))
    window.setTimeout(() => ws.close(), END_GRACE_MS)
  }

  const toggleMute = () => {
    const next = !muted
    setMuted(next)
    engineRef.current?.setMuted(next)
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'mute', on: next }))
  }

  const t = LABELS[lang]
  const inCall = status === 'connecting' || status === 'live' || status === 'ending'
  const replyTimes = latencies.filter((l) => l.source === 'rms' || l.source === 'vad').map((l) => l.ttfa_ms)
  const lastLatency = latencies[latencies.length - 1]
  const medianMs = median(replyTimes)

  return (
    <div className="mx-auto flex min-h-full max-w-xl flex-col gap-6 p-5">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-navy">RozCare</h1>
          {elder && (
            <p className="text-sm text-navy/60">
              {elder.name}, {elder.city}
            </p>
          )}
        </div>
        <div className="flex overflow-hidden rounded-full border border-navy/20 text-sm">
          {(['hi', 'en'] as const).map((code) => (
            <button
              key={code}
              type="button"
              disabled={inCall}
              onClick={() => setLang(code)}
              className={`px-4 py-2 ${lang === code ? 'bg-navy text-white' : 'text-navy'} disabled:opacity-60`}
            >
              {code === 'hi' ? 'हिंदी' : 'English'}
            </button>
          ))}
        </div>
      </header>

      <div className="flex flex-col items-center gap-4 py-4">
        {!inCall ? (
          <button
            type="button"
            onClick={() => void startCall()}
            className="h-44 w-44 rounded-full bg-indigo text-xl font-semibold text-white shadow-lg active:scale-95"
          >
            {t.call}
          </button>
        ) : (
          <div
            className={`flex h-44 w-44 items-center justify-center rounded-full text-lg font-semibold text-white transition-colors ${
              agentSpeaking ? 'bg-indigo' : 'bg-navy'
            } ${agentSpeaking ? 'animate-pulse' : ''}`}
          >
            {status === 'connecting' ? t.connecting : agentSpeaking ? 'RozCare…' : '🎙️'}
          </div>
        )}

        {inCall && (
          <div className="flex gap-3">
            <button
              type="button"
              onClick={toggleMute}
              disabled={status !== 'live'}
              className={`rounded-full px-6 py-3 text-lg font-medium ${
                muted ? 'bg-amber text-white' : 'border border-navy/30 text-navy'
              } disabled:opacity-50`}
            >
              {muted ? t.unmute : t.mute}
            </button>
            <button
              type="button"
              onClick={endCall}
              disabled={status === 'ending'}
              className="rounded-full bg-ink px-6 py-3 text-lg font-medium text-white disabled:opacity-50"
            >
              {t.end}
            </button>
          </div>
        )}
        {toast && (
          <p className="rounded-full bg-teal px-4 py-1 text-sm font-medium text-white">✓ {t[toast]}</p>
        )}
        {status === 'ended' && <p className="text-lg text-teal">{t.ended}</p>}
        {error && <p className="text-center font-medium text-amber">{error}</p>}
      </div>

      <section aria-live="polite" className="flex flex-col gap-3">
        {captions.slice(-6).map((c, i) => (
          <p
            key={`${captions.length}-${i}`}
            className={`text-2xl leading-snug ${c.speaker === 'agent' ? 'text-navy' : 'text-ink/60'}`}
          >
            <span className="mr-2 text-sm font-semibold uppercase tracking-wide text-indigo">
              {c.speaker === 'agent' ? 'RozCare' : t.you}
            </span>
            {c.text}
          </p>
        ))}
      </section>

      <footer className="mt-auto border-t border-navy/10 pt-3 font-mono text-xs text-navy/60">
        time to first audio: last {lastLatency ? `${lastLatency.ttfa_ms} ms (${lastLatency.source})` : '–'}
        {' · '}median {medianMs ?? '–'} ms over {replyTimes.length} turns · barge-ins {bargeIns}
        {summary && (
          <>
            {' · '}p90 {summary.ttfa_p90_ms ?? '–'} ms · audio in {summary.audio_in_s}s / out{' '}
            {summary.audio_out_s}s
          </>
        )}
      </footer>
    </div>
  )
}
