import { AudioLines, Check, Mic, MicOff, Phone, PhoneOff } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { BrandMark } from '../components/AppHeader.tsx'
import { useParams } from 'react-router'
import { AudioEngine } from '../lib/audio.ts'
import { createCallLog, type CallLog } from '../lib/calllog.ts'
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
    tap: 'बात शुरू करने के लिए दबाएँ',
    connecting: 'जोड़ रहे हैं…',
    speaking: 'RozCare बोल रही है',
    listening: 'सुन रही है… आप बोलिए',
    end: 'कॉल खत्म',
    mute: 'म्यूट',
    unmute: 'अनम्यूट',
    ended: 'कॉल खत्म हुई',
    again: 'फिर से कॉल करें',
    you: 'आप',
    noted: 'दर्ज कर लिया',
    informed: 'दीदी को बता दिया',
    hello: 'नमस्ते',
    checkin: 'आज की बातचीत',
  },
  en: {
    call: 'Call RozCare',
    tap: 'Tap to start your check-in',
    connecting: 'Connecting…',
    speaking: 'RozCare is speaking',
    listening: 'Listening… go ahead',
    end: 'End',
    mute: 'Mute',
    unmute: 'Unmute',
    ended: 'Call ended',
    again: 'Call again',
    you: 'You',
    noted: 'Noted',
    informed: 'Care manager informed',
    hello: 'Namaste',
    checkin: 'Daily check-in',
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
  const logRef = useRef<CallLog | null>(null)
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
    const clog = createCallLog()
    logRef.current = clog
    clog.info('starting call', { elderId, lang })
    let ws: WebSocket | null = null
    try {
      // Audio first (inside the tap), so the agent's greeting is never dropped.
      await engine.start(
        (frame) => {
          if (ws?.readyState === WebSocket.OPEN) {
            ws.send(frame)
            clog.audioIn(frame.byteLength)
          }
        },
        (state) => {
          speakingRef.current = state === 'playing'
          setAgentSpeaking(speakingRef.current)
          if (state === 'idle' && hangupRef.current) endCall()
        },
      )
    } catch (e) {
      await engine.stop()
      clog.error('microphone failed', e)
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
      clog.info('call created', { callId })
    } catch (e) {
      clog.error('creating the call failed', e)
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
    ws.onopen = () => clog.info('socket open', { url: ws?.url })
    ws.onmessage = (msg: MessageEvent<ArrayBuffer | string>) => {
      if (msg.data instanceof ArrayBuffer) {
        clog.audioOut(msg.data.byteLength)
        engine.play(msg.data)
      } else {
        const event = JSON.parse(msg.data) as ServerEvent
        clog.received(event)
        handleEvent(event, engine)
      }
    }
    ws.onerror = (e) => {
      clog.error('socket error', e)
      fail('Connection to RozCare failed')
    }
    ws.onclose = (e) => {
      clog.info('socket closed', { code: e.code, reason: e.reason, clean: e.wasClean, ...clog.totals() })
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
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'end' }))
      logRef.current?.sent({ type: 'end' })
    }
    window.setTimeout(() => ws.close(), END_GRACE_MS)
  }

  const toggleMute = () => {
    const next = !muted
    setMuted(next)
    engineRef.current?.setMuted(next)
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'mute', on: next }))
      logRef.current?.sent({ type: 'mute', on: next })
    }
  }

  const t = LABELS[lang]
  const inCall = status === 'connecting' || status === 'live' || status === 'ending'
  const replyTimes = latencies.filter((l) => l.source === 'rms' || l.source === 'vad').map((l) => l.ttfa_ms)
  const lastLatency = latencies[latencies.length - 1]
  const medianMs = median(replyTimes)

  const firstName = elder?.name.split(' ')[0]
  const orbLabel = status === 'connecting' ? t.connecting : agentSpeaking ? t.speaking : muted ? t.unmute : t.listening

  return (
    <div className="relative min-h-dvh overflow-hidden bg-navy-deep text-white">
      <div
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(700px_420px_at_50%_-10%,rgb(104_114_255/0.45),transparent),radial-gradient(500px_400px_at_100%_100%,rgb(31_169_138/0.12),transparent)]"
        aria-hidden
      />
      <div className="relative mx-auto flex min-h-dvh max-w-lg flex-col px-5 pt-5 pb-4">
        <header className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <BrandMark />
            <span className="text-[17px] font-semibold tracking-tight">RozCare</span>
          </div>
          <div className="flex rounded-full bg-white/[0.07] p-1 ring-1 ring-white/10 ring-inset" role="group" aria-label="Language">
            {(['hi', 'en'] as const).map((code) => (
              <button
                key={code}
                type="button"
                disabled={inCall}
                onClick={() => setLang(code)}
                aria-pressed={lang === code}
                className={`h-9 rounded-full px-4 text-[14px] font-semibold transition ${
                  lang === code ? 'bg-white text-navy shadow' : 'text-white/65 hover:text-white'
                } disabled:opacity-60`}
              >
                {code === 'hi' ? 'हिंदी' : 'English'}
              </button>
            ))}
          </div>
        </header>

        <section className="mt-10 text-center">
          <p className={`text-[13px] font-semibold text-white/45 ${lang === 'en' ? 'tracking-[0.14em] uppercase' : 'text-[15px]'}`}>
            {t.checkin}
          </p>
          <h1 className="mt-2 text-[34px] leading-tight font-semibold tracking-tight">
            {t.hello}
            {firstName ? `, ${firstName} ji` : ''}
          </h1>
          {elder && <p className="mt-1 text-[15px] text-white/50">{elder.city}</p>}
        </section>

        <section className="flex flex-col items-center py-10">
          {!inCall ? (
            <>
              <button
                type="button"
                onClick={() => void startCall()}
                className="group relative flex size-48 items-center justify-center rounded-full focus-visible:outline-4 focus-visible:outline-offset-4 focus-visible:outline-white/40"
                aria-label={t.call}
              >
                <span className="absolute inset-0 animate-ripple rounded-full bg-indigo/50" aria-hidden />
                <span className="absolute inset-0 animate-ripple rounded-full bg-indigo/40 [animation-delay:1.3s]" aria-hidden />
                <span className="relative flex size-48 items-center justify-center rounded-full bg-linear-to-b from-[#8a92ff] to-indigo shadow-[0_20px_60px_-10px] shadow-indigo/70 ring-1 ring-white/25 ring-inset transition group-active:scale-95">
                  <Phone className="size-16" strokeWidth={1.8} aria-hidden />
                </span>
              </button>
              <p className="mt-7 text-[22px] font-semibold">{t.call}</p>
              <p className="mt-1 text-[15px] text-white/50">{status === 'ended' ? t.ended : t.tap}</p>
            </>
          ) : (
            <>
              <div className="relative flex size-48 items-center justify-center" aria-live="polite">
                {agentSpeaking && (
                  <>
                    <span className="absolute inset-0 animate-ripple rounded-full bg-indigo/55" aria-hidden />
                    <span className="absolute inset-0 animate-ripple rounded-full bg-indigo/45 [animation-delay:0.9s]" aria-hidden />
                  </>
                )}
                <span
                  className={`relative flex size-48 items-center justify-center rounded-full ring-1 ring-white/20 ring-inset transition-all duration-500 ${
                    agentSpeaking
                      ? 'animate-breathe bg-linear-to-b from-[#8a92ff] to-indigo shadow-[0_20px_70px_-10px] shadow-indigo'
                      : muted
                        ? 'bg-amber/90 shadow-[0_20px_60px_-15px] shadow-amber/60'
                        : 'bg-white/[0.08] shadow-[inset_0_0_40px] shadow-indigo/30'
                  }`}
                >
                  {status === 'connecting' ? (
                    <span className="size-10 animate-spin rounded-full border-4 border-white/25 border-t-white" aria-hidden />
                  ) : agentSpeaking ? (
                    <AudioLines className="size-16" strokeWidth={1.8} aria-hidden />
                  ) : muted ? (
                    <MicOff className="size-14" strokeWidth={1.8} aria-hidden />
                  ) : (
                    <Mic className="size-14 text-white/90" strokeWidth={1.8} aria-hidden />
                  )}
                </span>
              </div>
              <p className="mt-7 text-[20px] font-semibold">{orbLabel}</p>
            </>
          )}

          {toast && (
            <p className="mt-5 inline-flex animate-rise items-center gap-2 rounded-full bg-teal px-5 py-2 text-[16px] font-semibold shadow-lg shadow-teal/30">
              <Check className="size-5" strokeWidth={3} aria-hidden /> {t[toast]}
            </p>
          )}
          {error && (
            <p className="mt-5 rounded-[3px] bg-amber/15 px-4 py-2 text-center text-[15px] font-medium text-amber ring-1 ring-amber/30 ring-inset">
              {error}
            </p>
          )}
        </section>

        {captions.length > 0 && (
          <section aria-live="polite" className="flex flex-col gap-4 rounded-[3px] bg-white/[0.05] p-5 ring-1 ring-white/10 ring-inset backdrop-blur">
            {captions.slice(-4).map((c, i, shown) => (
              <p
                key={`${captions.length}-${i}`}
                className={`text-[22px] leading-snug transition-opacity ${
                  c.speaker === 'agent' ? 'text-white' : 'text-[#c9ccff]'
                } ${i < shown.length - 2 ? 'opacity-45' : ''}`}
              >
                <span className={`mb-0.5 block text-[12px] font-semibold text-white/40 ${c.speaker === 'agent' || lang === 'en' ? 'tracking-[0.12em] uppercase' : ''}`}>
                  {c.speaker === 'agent' ? 'RozCare' : t.you}
                </span>
                {c.text}
              </p>
            ))}
          </section>
        )}

        {inCall && (
          <div className="mt-8 flex items-start justify-center gap-12">
            <RoundButton
              label={muted ? t.unmute : t.mute}
              onClick={toggleMute}
              disabled={status !== 'live'}
              className={muted ? 'bg-amber text-navy' : 'bg-white/10 text-white ring-1 ring-white/15 ring-inset hover:bg-white/15'}
            >
              {muted ? <MicOff className="size-7" aria-hidden /> : <Mic className="size-7" aria-hidden />}
            </RoundButton>
            <RoundButton
              label={t.end}
              onClick={endCall}
              disabled={status === 'ending'}
              className="bg-critical text-white shadow-lg shadow-critical/40 hover:brightness-110"
            >
              <PhoneOff className="size-7" aria-hidden />
            </RoundButton>
          </div>
        )}

        <footer className="mt-auto pt-8 text-center text-[11px] leading-relaxed text-white/30 tabular-nums">
          {replyTimes.length > 0 && (
            <>
              Time to first audio: last {lastLatency ? `${lastLatency.ttfa_ms} ms` : '–'} · median {medianMs ?? '–'} ms
              over {replyTimes.length} turn{replyTimes.length > 1 ? 's' : ''} · barge-ins {bargeIns}
              {summary && (
                <>
                  {' · '}p90 {summary.ttfa_p90_ms ?? '–'} ms
                </>
              )}
              <br />
            </>
          )}
          RozCare is an AI assistant, not a doctor. In an emergency call 112.
        </footer>
      </div>
    </div>
  )
}

function RoundButton({
  label,
  onClick,
  disabled,
  className,
  children,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  className: string
  children: ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-2">
      <button
        type="button"
        onClick={onClick}
        disabled={disabled}
        aria-label={label}
        className={`flex size-18 items-center justify-center rounded-full transition active:scale-95 disabled:opacity-40 ${className}`}
      >
        {children}
      </button>
      <span className="text-[14px] font-medium text-white/70">{label}</span>
    </div>
  )
}
