import { Check, Loader2, Mic, MicOff, Phone, PhoneOff, WifiOff } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useParams } from 'react-router'
import { BrandMark } from '../components/AppShell.tsx'
import { Equalizer, LiveDot } from '../components/ui.tsx'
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
    ready: 'तैयार',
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
    ready: 'Ready',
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
      case 'flush': // the server cut a repeated sentence: drop what is queued
        engine.flush()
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

  const badge = callBadge(status, agentSpeaking, muted, t)

  return (
    <div className="relative flex min-h-dvh flex-col overflow-hidden bg-night text-white">
      {/* aurora: slow colour fields behind everything, brighter while RozCare speaks */}
      <div className="pointer-events-none absolute inset-0" aria-hidden>
        <div
          className={`absolute -top-[20vmax] -left-[15vmax] size-[60vmax] animate-drift rounded-full bg-cyan/25 blur-[100px] transition-opacity duration-700 ${agentSpeaking ? 'opacity-100' : 'opacity-60'}`}
        />
        <div className="absolute -right-[20vmax] -bottom-[25vmax] size-[65vmax] animate-drift rounded-full bg-primary/50 blur-[110px] [animation-delay:-9s] [animation-direction:alternate-reverse]" />
        <div
          className={`absolute top-1/3 left-1/2 size-[35vmax] -translate-x-1/2 rounded-full bg-teal/15 blur-[90px] transition-opacity duration-700 ${inCall ? 'opacity-100' : 'opacity-0'}`}
        />
        <div className="absolute inset-0 [background-image:radial-gradient(rgb(255_255_255/0.07)_1px,transparent_1px)] [background-size:24px_24px] [mask-image:radial-gradient(ellipse_at_center,black,transparent_75%)]" />
      </div>

      {/* top bar: who is calling, what the call is doing, language */}
      <header className="relative px-4 pt-4">
        <div className="glass-dark mx-auto flex max-w-2xl items-center justify-between gap-3 rounded-full py-1.5 pr-1.5 pl-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <BrandMark size="sm" />
            <span className="hidden text-sm font-semibold tracking-tight sm:inline">
              Roz<span className="text-cyan">Care</span>
            </span>
            <span
              className={`inline-flex min-w-0 items-center gap-1.5 truncate rounded-full px-2.5 py-1 text-xs font-semibold ${badge.tone}`}
              aria-live="polite"
            >
              {badge.icon}
              <span className="truncate">{badge.label}</span>
            </span>
          </div>
          <div className="flex shrink-0 rounded-full bg-black/25 p-1" role="group" aria-label="Language">
            {(['hi', 'en'] as const).map((code) => (
              <button
                key={code}
                type="button"
                disabled={inCall}
                onClick={() => setLang(code)}
                aria-pressed={lang === code}
                className={`h-8 rounded-full px-3.5 text-sm font-semibold transition ${
                  lang === code ? 'bg-white text-night shadow' : 'text-white/60 hover:text-white'
                } disabled:opacity-60`}
              >
                {code === 'hi' ? 'हिंदी' : 'English'}
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* centre: greeting and the one big control */}
      <main className="relative mx-auto flex w-full max-w-2xl flex-1 flex-col items-center px-5 pt-10 pb-6 text-center">
        <p className={`font-medium text-cyan/90 ${lang === 'en' ? 'text-xs tracking-[0.16em] uppercase' : 'text-[15px]'}`}>
          {t.checkin}
        </p>
        <h1 className="mt-2 text-[38px] leading-tight font-semibold tracking-[-0.025em]">
          {t.hello}
          {firstName ? `, ${firstName} ji` : ''}
        </h1>
        {elder && <p className="mt-1 text-[15px] text-white/45">{elder.city}</p>}

        <div className="flex flex-col items-center py-10">
          {!inCall ? (
            <>
              <button
                type="button"
                onClick={() => void startCall()}
                className="group relative flex size-48 items-center justify-center rounded-full focus-visible:outline-4 focus-visible:outline-offset-8 focus-visible:outline-white/40"
                aria-label={t.call}
              >
                <span className="absolute inset-0 animate-ripple rounded-full bg-cyan/35" aria-hidden />
                <span className="absolute inset-0 animate-ripple rounded-full bg-cyan/25 [animation-delay:1.3s]" aria-hidden />
                <span className="absolute -inset-5 rounded-full border border-white/[0.07]" aria-hidden />
                <Orb>
                  <Phone className="relative size-16 drop-shadow" strokeWidth={1.8} aria-hidden />
                </Orb>
              </button>
              <p className="mt-9 text-[24px] font-semibold tracking-tight">{t.call}</p>
              <p className="mt-1 text-[15px] text-white/50">{status === 'ended' ? t.ended : t.tap}</p>
            </>
          ) : (
            <>
              <div className="relative flex size-56 items-center justify-center" aria-live="polite">
                <span className="absolute inset-0 rounded-full border border-white/[0.06]" aria-hidden />
                <span className="absolute inset-5 rounded-full border border-white/[0.09]" aria-hidden />
                {agentSpeaking && (
                  <>
                    <span className="absolute inset-8 animate-ripple rounded-full bg-cyan/35" aria-hidden />
                    <span className="absolute inset-8 animate-ripple rounded-full bg-cyan/25 [animation-delay:0.9s]" aria-hidden />
                  </>
                )}
                {status === 'live' && !agentSpeaking && !muted && (
                  <span className="absolute inset-8 animate-breathe rounded-full bg-white/[0.06]" aria-hidden />
                )}
                {agentSpeaking ? (
                  <Orb size="size-40" breathe>
                    <Equalizer className="relative h-14 text-white" bars={7} thick />
                  </Orb>
                ) : (
                  <span
                    className={`relative flex size-40 items-center justify-center rounded-full transition-all duration-500 ${
                      muted ? 'bg-linear-to-br from-amber-300 to-amber shadow-[0_20px_60px_-15px_rgb(245_158_11/0.7)]' : 'glass-dark'
                    }`}
                  >
                    {status === 'connecting' ? (
                      <span className="size-10 animate-spin rounded-full border-4 border-white/20 border-t-cyan" aria-hidden />
                    ) : muted ? (
                      <MicOff className="size-12 text-night" strokeWidth={1.8} aria-hidden />
                    ) : (
                      <Mic className="size-12 text-white/90" strokeWidth={1.8} aria-hidden />
                    )}
                  </span>
                )}
              </div>
              <p className="mt-6 text-[21px] font-semibold tracking-tight">{orbLabel}</p>
            </>
          )}

          {toast && (
            <p className="mt-6 inline-flex animate-rise items-center gap-2 rounded-full bg-linear-to-b from-teal to-teal-ink px-5 py-2.5 text-[16px] font-semibold shadow-[0_12px_30px_-10px_rgb(18_183_106/0.8)]">
              <Check className="size-5" strokeWidth={3} aria-hidden /> {t[toast]}
            </p>
          )}
          {error && (
            <div className="glass-dark mt-6 max-w-md rounded-3xl p-5 text-left">
              <p className="text-[15px] font-semibold text-amber">{t.again}</p>
              <p className="mt-1 text-sm leading-relaxed text-white/70">{error}</p>
            </div>
          )}
        </div>

        {captions.length > 0 && (
          <section aria-live="polite" className="glass-dark flex w-full flex-col gap-4 rounded-3xl p-6 text-left">
            {captions.slice(-4).map((c, i, shown) => (
              <p
                key={`${captions.length}-${i}`}
                className={`text-[22px] leading-relaxed transition-opacity ${
                  c.speaker === 'agent' ? 'text-white' : 'text-cyan'
                } ${i < shown.length - 2 ? 'opacity-40' : ''}`}
              >
                <span
                  className={`mb-0.5 block text-xs font-semibold text-white/40 ${c.speaker === 'agent' || lang === 'en' ? 'tracking-[0.12em] uppercase' : ''}`}
                >
                  {c.speaker === 'agent' ? 'RozCare' : t.you}
                </span>
                {c.text}
              </p>
            ))}
          </section>
        )}
      </main>

      {/* bottom bar: controls and connection status */}
      <footer className="relative px-6 pt-4 pb-5">
        {inCall && (
          <div className="mb-5 flex items-start justify-center gap-12">
            <RoundButton
              label={muted ? t.unmute : t.mute}
              onClick={toggleMute}
              disabled={status !== 'live'}
              className={muted ? 'bg-amber text-night' : 'glass-dark text-white hover:bg-white/15'}
            >
              {muted ? <MicOff className="size-6" aria-hidden /> : <Mic className="size-6" aria-hidden />}
            </RoundButton>
            <RoundButton
              label={t.end}
              onClick={endCall}
              disabled={status === 'ending'}
              className="bg-linear-to-b from-critical to-critical-ink text-white shadow-[0_14px_30px_-10px_rgb(240_68_56/0.8)] hover:brightness-110"
            >
              <PhoneOff className="size-6" aria-hidden />
            </RoundButton>
          </div>
        )}
        <div className="text-center text-xs leading-relaxed text-white/45 tabular-nums">
          <p>
            {status === 'live' && <span className="text-teal">● Connected to RozCare</span>}
            {status === 'connecting' && <span className="text-amber">● Connecting…</span>}
            {status === 'ending' && <span className="text-amber">● Ending the call…</span>}
            {status === 'error' && <span className="text-coral">● Disconnected</span>}
            {(status === 'idle' || status === 'ended') && <span>RozCare is an AI assistant, not a doctor. In an emergency call 112.</span>}
          </p>
          {replyTimes.length > 0 && (
            <p className="mt-1 text-white/35">
              Time to first audio: last {lastLatency ? `${lastLatency.ttfa_ms} ms` : '–'} · median {medianMs ?? '–'} ms over{' '}
              {replyTimes.length} turn{replyTimes.length > 1 ? 's' : ''} · barge-ins {bargeIns}
              {summary && ` · p90 ${summary.ttfa_p90_ms ?? '–'} ms`}
            </p>
          )}
          {status !== 'idle' && status !== 'ended' && (
            <p className="mt-1 text-white/35">RozCare is an AI assistant, not a doctor. In an emergency call 112.</p>
          )}
        </div>
      </footer>
    </div>
  )
}

/** The glossy brand sphere at the centre of the call screen. */
function Orb({ children, size = 'size-48', breathe = false }: { children: ReactNode; size?: string; breathe?: boolean }) {
  return (
    <span
      className={`relative flex ${size} items-center justify-center overflow-hidden rounded-full bg-linear-to-br from-cyan via-primary to-primary-deep shadow-[0_30px_80px_-20px_rgb(34_195_221/0.7)] transition group-active:scale-95 ${breathe ? 'animate-breathe' : ''}`}
    >
      <span className="absolute inset-x-10 top-3 h-2/5 rounded-full bg-linear-to-b from-white/25 to-transparent blur-[3px]" aria-hidden />
      <span className="absolute inset-0 rounded-full ring-1 ring-white/25 ring-inset" aria-hidden />
      {children}
    </span>
  )
}

function callBadge(
  status: Status,
  speaking: boolean,
  muted: boolean,
  t: (typeof LABELS)[Lang],
): { label: string; tone: string; icon: ReactNode } {
  if (status === 'connecting')
    return { label: t.connecting, tone: 'bg-white/10 text-white/80', icon: <Loader2 className="size-3 animate-spin" aria-hidden /> }
  if (status === 'live' && muted)
    return { label: t.unmute, tone: 'bg-amber/20 text-amber', icon: <MicOff className="size-3" aria-hidden /> }
  if (status === 'live' && speaking)
    return { label: t.speaking, tone: 'bg-cyan/15 text-cyan', icon: <Equalizer className="h-3" bars={4} /> }
  if (status === 'live')
    return { label: t.listening, tone: 'bg-teal/15 text-teal', icon: <LiveDot /> }
  if (status === 'error')
    return { label: 'Error', tone: 'bg-coral/15 text-coral', icon: <WifiOff className="size-3" aria-hidden /> }
  if (status === 'ended' || status === 'ending') return { label: t.ended, tone: 'bg-white/10 text-white/70', icon: null }
  return { label: t.ready, tone: 'bg-white/10 text-white/70', icon: null }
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
        className={`flex size-16 items-center justify-center rounded-full transition active:scale-95 disabled:opacity-40 ${className}`}
      >
        {children}
      </button>
      <span className="text-sm font-medium text-white/70">{label}</span>
    </div>
  )
}
