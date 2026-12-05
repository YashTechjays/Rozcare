import { CalendarClock, ChevronRight, Clock, History, House, Phone, PhoneCall, TriangleExclamationPoint, Users, Zap } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import AlertQueue from '../components/AlertQueue.tsx'
import AppHeader from '../components/AppHeader.tsx'
import QualityPanel from '../components/QualityPanel.tsx'
import Timeline from '../components/Timeline.tsx'
import { Avatar, Card, Empty, LiveDot, Pill, StatusPill } from '../components/ui.tsx'
import {
  decideAlert,
  decideVisit,
  getAlerts,
  getCall,
  getCalls,
  getConfig,
  getElders,
  retryAlertSync,
  type Alert,
  type AppConfig,
  type CallDetail,
  type CallListItem,
  type ElderSummary,
} from '../lib/api.ts'
import { useConsoleEvents, type ConsoleEvent } from '../lib/events.ts'
import { timeOf } from '../lib/format.ts'

const REFRESH_DEBOUNCE_MS = 250

export default function Console() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [elders, setElders] = useState<ElderSummary[]>([])
  const [calls, setCalls] = useState<CallListItem[]>([])
  const [alerts, setAlerts] = useState<Alert[]>([])
  const [selectedCall, setSelectedCall] = useState<string | null>(null)
  const [detail, setDetail] = useState<CallDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  const selectedRef = useRef<string | null>(null)
  const timers = useRef<{ lists?: number; detail?: number }>({})

  const loadDetail = useCallback(async (callId: string | null) => {
    if (!callId) return setDetail(null)
    try {
      const d = await getCall(callId)
      if (selectedRef.current === callId) setDetail(d)
    } catch (err) {
      setError(String(err))
    }
  }, [])

  const select = useCallback(
    (callId: string | null) => {
      selectedRef.current = callId
      setSelectedCall(callId)
      void loadDetail(callId)
    },
    [loadDetail],
  )

  const loadLists = useCallback(async () => {
    try {
      const [e, c, a] = await Promise.all([getElders(), getCalls(), getAlerts()])
      setElders(e)
      setCalls(c)
      setAlerts(a)
      setError(null)
      // first load: show the live call if there is one, else the latest call
      if (selectedRef.current === null && c.length > 0) {
        const live = c.find((call) => call.status === 'in_progress')
        select((live ?? c[0]).id)
      }
    } catch (err) {
      setError(String(err))
    }
  }, [select])

  useEffect(() => {
    getConfig().then(setConfig, (e: unknown) => setError(String(e)))
    void loadLists()
  }, [loadLists])

  useConsoleEvents((event: ConsoleEvent) => {
    // A new call going live takes the timeline, so the demo follows the action.
    if (event.type === 'call.updated' && event.status === 'in_progress' && event.call_id) {
      select(event.call_id)
    }
    window.clearTimeout(timers.current.lists)
    timers.current.lists = window.setTimeout(() => void loadLists(), REFRESH_DEBOUNCE_MS)
    if (event.call_id && event.call_id === selectedRef.current) {
      window.clearTimeout(timers.current.detail)
      timers.current.detail = window.setTimeout(() => void loadDetail(selectedRef.current), REFRESH_DEBOUNCE_MS)
    }
  })

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn()
    } catch (err) {
      setError(String(err))
    }
    void loadLists()
    void loadDetail(selectedRef.current)
  }
  const onVisit = (id: string, d: 'approve' | 'reject') => void act(() => decideVisit(id, d))
  const onAlert = (id: string, d: 'approve' | 'reject') => void act(() => decideAlert(id, d))
  const onRetry = (id: string) => void act(() => retryAlertSync(id))

  return (
    <div className="flex min-h-full flex-col lg:h-full">
      <AppHeader config={config} />
      {error && (
        <p className="border-b border-amber/30 bg-amber/10 px-6 py-2 text-[13px] text-amber-ink" role="alert">
          {error}
        </p>
      )}

      <div className="mx-auto flex w-full max-w-[1680px] min-h-0 flex-1 flex-col gap-5 px-6 py-5">
        <Overview elders={elders} calls={calls} alerts={alerts} />

        <main className="grid min-h-0 flex-1 gap-5 lg:grid-cols-[minmax(300px,1fr)_minmax(400px,1.45fr)_minmax(320px,1fr)]">
          <div className="scroll-quiet min-h-0 space-y-5 overflow-y-auto pb-1 lg:pr-1">
            <AlertQueue alerts={alerts} onVisit={onVisit} onAlert={onAlert} onRetry={onRetry} onSelectCall={select} />
            <ElderList elders={elders} selectedCall={selectedCall} onSelect={select} />
            <RecentCalls calls={calls} selectedCall={selectedCall} onSelect={select} />
          </div>
          <Timeline detail={detail} onVisit={onVisit} />
          <QualityPanel detail={detail} config={config} />
        </main>
      </div>
    </div>
  )
}

function greeting(): string {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

function median(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.ceil(sorted.length / 2) - 1]
}

function Overview({ elders, calls, alerts }: { elders: ElderSummary[]; calls: CallListItem[]; alerts: Alert[] }) {
  const reached = elders.filter((e) => e.status === 'done' || e.status === 'alert').length
  const inCall = elders.filter((e) => e.status === 'in_call').length
  const openAlerts = alerts.filter((a) => a.state === 'open')
  const red = openAlerts.filter((a) => a.level === 'red').length
  const pending = alerts.flatMap((a) => a.visits ?? []).filter((v) => v.state === 'pending_approval').length
  const medians = calls.map((c) => c.quality?.ttfa_median_ms).filter((v): v is number => v != null)
  const latency = median(medians)
  const today = new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })

  return (
    <section className="flex flex-wrap items-end justify-between gap-5">
      <div>
        <p className="text-[12px] font-medium text-muted">{today}</p>
        <h1 className="mt-0.5 text-[22px] font-semibold tracking-tight text-navy">{greeting()}, Sunita</h1>
      </div>
      <div className="grid w-full grid-cols-2 gap-3 sm:grid-cols-4 xl:w-auto xl:min-w-[760px]">
        <Kpi icon={Users} label="Check-ins today" value={`${reached}/${elders.length}`} note={inCall ? <><LiveDot className="mr-1.5" />{inCall} in progress</> : 'elders reached'} />
        <Kpi
          icon={TriangleExclamationPoint}
          label="Open alerts"
          value={openAlerts.length}
          note={red ? `${red} red` : 'none urgent'}
          focus={openAlerts.length > 0}
        />
        <Kpi icon={House} label="Awaiting approval" value={pending} note={pending ? 'visit requests' : 'nothing pending'} />
        <Kpi icon={Zap} label="Reply latency" value={latency == null ? '–' : `${(latency / 1000).toFixed(1)}s`} note={`median · ${medians.length} call${medians.length === 1 ? '' : 's'}`} />
      </div>
    </section>
  )
}

function Kpi({
  icon: Icon,
  label,
  value,
  note,
  focus = false,
}: {
  icon: typeof Users
  label: string
  value: ReactNode
  note: ReactNode
  focus?: boolean
}) {
  return (
    <div
      className={`rounded-[3px] border bg-white px-4 py-3 shadow-card ${focus ? 'border-amber/50 bg-[linear-gradient(135deg,rgb(227_160_60/0.10),white_60%)]' : 'border-line'}`}
    >
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold tracking-wide text-muted uppercase">{label}</span>
        <Icon className={`size-4 ${focus ? 'text-amber' : 'text-indigo/70'}`} strokeWidth={2.2} aria-hidden />
      </div>
      <div className="mt-1 text-[24px] font-semibold tracking-tight text-navy tabular-nums">{value}</div>
      <div className="flex items-center text-[11.5px] text-muted">{note}</div>
    </div>
  )
}

const LANG = { hi: 'Hindi', en: 'English' }

function ElderList({
  elders,
  selectedCall,
  onSelect,
}: {
  elders: ElderSummary[]
  selectedCall: string | null
  onSelect: (callId: string) => void
}) {
  return (
    <Card title="Today's calls" icon={CalendarClock} action={<span className="text-[12px] text-muted">{elders.length} elders</span>} flush>
      <ul className="divide-y divide-line">
        {elders.map((e) => {
          const selected = !!e.last_call_id && e.last_call_id === selectedCall
          return (
            <li key={e.id} className={`group relative flex items-center gap-3 px-5 py-3.5 transition ${selected ? 'bg-indigo/[0.05]' : 'hover:bg-canvas'}`}>
              {selected && <span className="absolute inset-y-0 left-0 w-0.5 bg-indigo" aria-hidden />}
              <button
                type="button"
                className="flex min-w-0 flex-1 items-center gap-3 text-left disabled:cursor-default"
                onClick={() => e.last_call_id && onSelect(e.last_call_id)}
                disabled={!e.last_call_id}
              >
                <Avatar name={e.name} />
                <span className="min-w-0">
                  <span className="block truncate text-[14px] font-semibold text-navy">{e.name}</span>
                  <span className="flex items-center gap-1 text-[12px] text-muted">
                    {e.age} · {e.city} · {LANG[e.language]}
                  </span>
                  <span className="mt-0.5 flex items-center gap-1 text-[11.5px] text-muted">
                    <Clock className="size-3" aria-hidden /> {e.call_window}
                  </span>
                </span>
              </button>
              <div className="flex flex-col items-end gap-2">
                <StatusPill status={e.status} />
                <a
                  href={`/call/${e.id}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex h-7 items-center gap-1.5 rounded-full bg-indigo px-3 text-[11.5px] font-semibold text-white shadow-sm shadow-indigo/30 transition hover:bg-indigo-deep"
                  title={`Start a web call for ${e.name}`}
                >
                  <Phone className="size-3" strokeWidth={2.6} aria-hidden /> Call
                </a>
              </div>
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

function RecentCalls({
  calls,
  selectedCall,
  onSelect,
}: {
  calls: CallListItem[]
  selectedCall: string | null
  onSelect: (callId: string) => void
}) {
  return (
    <Card title="Recent calls" icon={History} flush>
      {calls.length === 0 ? (
        <Empty icon={PhoneCall} title="No calls yet">
          Start a web call for an elder and it shows up here.
        </Empty>
      ) : (
        <ul className="divide-y divide-line">
          {calls.slice(0, 10).map((c) => {
            const live = c.status === 'in_progress'
            return (
              <li key={c.id}>
                <button
                  type="button"
                  onClick={() => onSelect(c.id)}
                  className={`flex w-full items-center gap-3 px-5 py-2.5 text-left transition ${c.id === selectedCall ? 'bg-indigo/[0.05]' : 'hover:bg-canvas'}`}
                >
                  <Avatar name={c.elder_name} size="sm" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-semibold text-navy">{c.elder_name}</span>
                    <span className="text-[11.5px] text-muted tabular-nums">
                      {timeOf(c.started_at)}
                      {c.quality?.ttfa_median_ms != null && ` · ${(c.quality.ttfa_median_ms / 1000).toFixed(1)}s median`}
                      {c.cost_inr != null && ` · ₹${c.cost_inr.toFixed(2)}`}
                    </span>
                  </span>
                  {live ? (
                    <Pill tone="indigo">
                      <LiveDot className="mr-0.5" /> live
                    </Pill>
                  ) : (
                    <Pill tone={c.status === 'completed' ? 'teal' : 'neutral'}>{c.status.replace('_', ' ')}</Pill>
                  )}
                  <ChevronRight className="size-4 text-navy/25" aria-hidden />
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Card>
  )
}
