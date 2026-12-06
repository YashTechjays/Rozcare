import {
  ArrowRight,
  BellRing,
  Clock,
  History,
  House,
  Phone,
  PhoneCall,
  TriangleExclamationPoint,
  Users,
  Zap,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import AlertQueue from '../components/AlertQueue.tsx'
import AppShell from '../components/AppShell.tsx'
import QualityPanel from '../components/QualityPanel.tsx'
import Timeline from '../components/Timeline.tsx'
import {
  Avatar,
  Button,
  Card,
  Empty,
  Equalizer,
  ErrorBanner,
  Hero,
  IconTile,
  KpiCard,
  LinkButton,
  LiveDot,
  Pill,
  StatusPill,
} from '../components/ui.tsx'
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
import { STATUS } from '../lib/status.ts'

const REFRESH_DEBOUNCE_MS = 250
const TARGET_MS = 1000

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
    <AppShell config={config}>
      <div className="space-y-6">
        {error && <ErrorBanner>{error}</ErrorBanner>}

        <TodayHero elders={elders} calls={calls} alerts={alerts} onSelect={select} />

        <Attention alerts={alerts} onSelect={select} />

        <Overview elders={elders} calls={calls} alerts={alerts} />

        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div className="xl:col-span-2">
            <ElderTable elders={elders} calls={calls} selectedCall={selectedCall} onSelect={select} />
          </div>
          <div className="self-start">
            <AlertQueue alerts={alerts} onVisit={onVisit} onAlert={onAlert} onRetry={onRetry} onSelectCall={select} />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div className="flex h-[740px] min-h-0 flex-col xl:col-span-2">
            <Timeline detail={detail} onVisit={onVisit} />
          </div>
          <div className="flex h-[740px] min-h-0 flex-col">
            <QualityPanel detail={detail} config={config} />
          </div>
        </div>

        <RecentCalls calls={calls} selectedCall={selectedCall} onSelect={select} />
      </div>
    </AppShell>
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

/** Seconds since `iso`, ticking once a second while mounted. */
function useElapsed(iso: string | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!iso) return
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [iso])
  return iso ? Math.max(0, Math.floor((now - new Date(iso).getTime()) / 1000)) : 0
}

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60)
  return `${m}:${String(seconds % 60).padStart(2, '0')}`
}

/** The signature band: greeting, today's round at a glance, and the live call (or who is next). */
function TodayHero({
  elders,
  calls,
  alerts,
  onSelect,
}: {
  elders: ElderSummary[]
  calls: CallListItem[]
  alerts: Alert[]
  onSelect: (id: string) => void
}) {
  const reached = elders.filter((e) => e.status === 'done' || e.status === 'alert').length
  const open = alerts.filter((a) => a.state === 'open').length
  const [date] = useState(() => new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' }))
  return (
    <Hero
      eyebrow={`Care console · ${date}`}
      title={`${greeting()}, Sunita`}
      aside={<LiveWidget elders={elders} calls={calls} onSelect={onSelect} />}
    >
      <p>
        <span className="font-semibold text-white">
          {reached} of {elders.length}
        </span>{' '}
        elders reached on today's round
        {open > 0 ? (
          <>
            {' '}
            · <span className="font-semibold text-amber">
              {open} {open === 1 ? 'needs' : 'need'} you
            </span>
          </>
        ) : (
          ' · nothing urgent'
        )}
        .
      </p>
      {elders.length > 0 && (
        <ul className="mt-5 flex flex-wrap gap-2" aria-label="Today's round">
          {elders.map((e) => {
            const s = STATUS[e.status]
            return (
              <li key={e.id}>
                <button
                  type="button"
                  disabled={!e.last_call_id}
                  onClick={() => e.last_call_id && onSelect(e.last_call_id)}
                  className="glass-dark flex items-center gap-2 rounded-full py-1 pr-3 pl-1 text-left text-[12.5px] transition enabled:hover:bg-white/15 disabled:cursor-default"
                >
                  <span className="flex size-6 items-center justify-center rounded-full bg-white/10 text-[10px] font-semibold">
                    {e.name
                      .split(' ')
                      .map((w) => w[0])
                      .join('')}
                  </span>
                  <span className="font-medium text-white/90">{e.name.split(' ')[0]}</span>
                  <span className={`size-1.5 rounded-full ${s.dot}`} aria-hidden />
                  <span className="text-white/50">{s.label}</span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </Hero>
  )
}

function LiveWidget({
  elders,
  calls,
  onSelect,
}: {
  elders: ElderSummary[]
  calls: CallListItem[]
  onSelect: (id: string) => void
}) {
  const live = calls.find((c) => c.status === 'in_progress') ?? null
  const elapsed = useElapsed(live?.started_at ?? null)
  const next = elders.find((e) => e.status === 'scheduled')
  const box = 'glass-dark w-full rounded-2xl p-5 sm:w-[320px]'

  if (live) {
    return (
      <div className={box}>
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-2 rounded-full bg-teal/15 px-2.5 py-1 text-[11px] font-semibold tracking-[0.12em] text-teal uppercase">
            <LiveDot /> Live now
          </span>
          <span className="font-mono text-sm text-white/70 tabular-nums">{clock(elapsed)}</span>
        </div>
        <div className="mt-4 flex items-center gap-3">
          <span className="flex size-11 items-center justify-center rounded-full bg-linear-to-br from-cyan to-primary text-sm font-semibold shadow-glow">
            {live.elder_name
              .split(' ')
              .map((w) => w[0])
              .join('')}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[17px] font-semibold">{live.elder_name}</p>
            <p className="text-xs text-white/50">Web call · Gemini Live</p>
          </div>
          <Equalizer className="h-7 text-cyan" />
        </div>
        <div className="mt-4">
          <Button tone="glass" size="sm" icon={ArrowRight} onClick={() => onSelect(live.id)}>
            Watch the timeline
          </Button>
        </div>
      </div>
    )
  }
  if (next) {
    return (
      <div className={box}>
        <p className="text-[11px] font-semibold tracking-[0.12em] text-white/45 uppercase">Next on the round</p>
        <div className="mt-3 flex items-center gap-3">
          <span className="flex size-11 items-center justify-center rounded-full bg-white/10 text-sm font-semibold ring-1 ring-white/15">
            {next.name
              .split(' ')
              .map((w) => w[0])
              .join('')}
          </span>
          <div className="min-w-0">
            <p className="truncate text-[17px] font-semibold">{next.name}</p>
            <p className="inline-flex items-center gap-1 text-xs text-white/50">
              <Clock className="size-3" aria-hidden /> {next.call_window} · {next.language === 'hi' ? 'Hindi' : 'English'}
            </p>
          </div>
        </div>
        <div className="mt-4">
          <LinkButton href={`/call/${next.id}`} icon={Phone} title={`Start a web call for ${next.name}`}>
            Start web call
          </LinkButton>
        </div>
      </div>
    )
  }
  return (
    <div className={box}>
      <p className="text-[11px] font-semibold tracking-[0.12em] text-white/45 uppercase">Today's round</p>
      <p className="mt-2 text-[17px] font-semibold">Every elder has been called</p>
      <p className="mt-1 text-xs text-white/50">New calls show up here the moment they start.</p>
    </div>
  )
}

/** The one thing needing the care manager now. */
function Attention({ alerts, onSelect }: { alerts: Alert[]; onSelect: (callId: string) => void }) {
  const pendingVisit = alerts.find((a) => a.visits?.some((v) => v.state === 'pending_approval'))
  const open = alerts.filter((a) => a.state === 'open')
  const top = pendingVisit ?? open.find((a) => a.level === 'red') ?? open[0]
  if (!top) return null
  const visit = top.visits?.find((v) => v.state === 'pending_approval')
  return (
    <div className="relative flex animate-rise flex-wrap items-center gap-4 overflow-hidden rounded-2xl border border-amber/25 bg-linear-to-r from-suggestion via-white to-white p-4 pl-5 shadow-card">
      <span className="absolute inset-y-0 left-0 w-1 bg-linear-to-b from-amber to-orange-400" aria-hidden />
      <IconTile icon={visit ? House : BellRing} tone="amber" size="lg" />
      <div className="min-w-0 flex-1">
        <p className="text-[11px] font-semibold tracking-[0.12em] text-amber-ink uppercase">Needs you now</p>
        <p className="mt-0.5 text-[15px] font-semibold text-ink">
          {visit
            ? 'A visit is waiting for your approval'
            : top.rule_id === 'MSG'
              ? 'A message needs passing on'
              : `${top.level === 'red' ? 'Red' : 'Amber'} alert needs a callback`}
        </p>
        <p className="mt-0.5 text-sm text-muted [overflow-wrap:anywhere]">
          <span className="font-medium text-ink">{top.elder_name}</span> · {top.reason}.{' '}
          {visit
            ? `${visit.kind} proposed for ${visit.proposed_time}; the elder has been told it is not booked yet.`
            : top.callback_by
              ? `You promised to call back by ${top.callback_by}.`
              : 'Nothing was promised to the elder.'}
          {open.length > 1 && ` ${open.length - 1} more open alert${open.length > 2 ? 's' : ''} below.`}
        </p>
      </div>
      <Button tone="ink" icon={ArrowRight} onClick={() => onSelect(top.call_id)}>
        Review
      </Button>
    </div>
  )
}

function Overview({ elders, calls, alerts }: { elders: ElderSummary[]; calls: CallListItem[]; alerts: Alert[] }) {
  const reached = elders.filter((e) => e.status === 'done' || e.status === 'alert').length
  const inCall = elders.filter((e) => e.status === 'in_call').length
  const openAlerts = alerts.filter((a) => a.state === 'open')
  const red = openAlerts.filter((a) => a.level === 'red').length
  const amber = openAlerts.length - red
  const pendingVisits = alerts.flatMap((a) => (a.visits ?? []).map((v) => ({ ...v, elder: a.elder_name ?? 'Elder' })))
  const pending = pendingVisits.filter((v) => v.state === 'pending_approval')
  const measured = calls.filter((c) => c.quality?.ttfa_median_ms != null)
  const latency = median(measured.map((c) => c.quality!.ttfa_median_ms!))
  const pct = elders.length ? Math.round((reached / elders.length) * 100) : 0

  return (
    <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Today's snapshot">
      <KpiCard
        label="Check-ins today"
        icon={PhoneCall}
        value={
          <>
            {reached}
            <span className="text-xl text-faint">/{elders.length}</span>
          </>
        }
        note={inCall ? `${inCall} in progress now` : `${pct}% of today's round`}
        visual={
          <div className="h-1.5 overflow-hidden rounded-full bg-subtle" role="img" aria-label={`${pct}% reached`}>
            <div className="h-full rounded-full bg-linear-to-r from-primary to-cyan transition-[width] duration-700" style={{ width: `${pct}%` }} />
          </div>
        }
      />
      <KpiCard
        label="Open alerts"
        icon={TriangleExclamationPoint}
        tone={openAlerts.length ? 'amber' : 'teal'}
        value={openAlerts.length}
        focus={openAlerts.length > 0}
        note="set by the rules engine, not the model"
        visual={
          <div className="flex flex-wrap gap-1.5">
            {red > 0 && <Pill tone="red">{red} red</Pill>}
            {amber > 0 && <Pill tone="amber">{amber} amber</Pill>}
            {openAlerts.length === 0 && <Pill tone="teal">All clear</Pill>}
          </div>
        }
      />
      <KpiCard
        label="Awaiting approval"
        icon={House}
        tone="primary"
        value={pending.length}
        note={pending.length ? 'visit requests, not booked until you approve' : 'no visit requests waiting'}
        visual={
          pending.length > 0 ? (
            <div className="flex -space-x-2">
              {pending.slice(0, 5).map((v) => (
                <Avatar key={v.id} name={v.elder} size="sm" ring="ring-white" />
              ))}
            </div>
          ) : (
            <div className="h-7" />
          )
        }
      />
      <KpiCard
        label="Reply latency"
        icon={Zap}
        tone="primary"
        value={
          latency == null ? (
            '–'
          ) : (
            <>
              {(latency / 1000).toFixed(1)}
              <span className="text-xl text-faint">s</span>
            </>
          )
        }
        note={`median time to first audio · ${measured.length} call${measured.length === 1 ? '' : 's'}`}
        visual={<Sparkbars calls={measured} />}
      />
    </section>
  )
}

/** Per-call median time to first audio, oldest to newest, with the 1 s target. */
function Sparkbars({ calls }: { calls: CallListItem[] }) {
  const points = calls.slice(0, 14).reverse()
  if (points.length === 0) return <div className="h-7" />
  const values = points.map((c) => c.quality!.ttfa_median_ms!)
  const top = Math.max(TARGET_MS * 1.5, ...values)
  const H = 28
  const targetY = H - (TARGET_MS / top) * H
  return (
    <div className="relative h-7" role="img" aria-label="Median time to first audio per call">
      <div className="flex h-full items-end gap-[3px]">
        {points.map((c, i) => (
          <span
            key={c.id}
            title={`${c.elder_name} · ${timeOf(c.started_at)} · ${values[i].toLocaleString()} ms`}
            className="max-w-3 min-w-[4px] flex-1 rounded-t-[3px] bg-linear-to-t from-primary/70 to-cyan transition-opacity hover:opacity-70"
            style={{ height: `${Math.max(8, (values[i] / top) * 100)}%` }}
          />
        ))}
      </div>
      <span className="absolute inset-x-0 border-t border-dashed border-ink/35" style={{ top: targetY }} aria-hidden />
      <span className="absolute -top-4 right-0 text-[10px] font-medium text-muted">1 s target</span>
    </div>
  )
}

const LANG = { hi: 'Hindi', en: 'English' }

function ElderTable({
  elders,
  calls,
  selectedCall,
  onSelect,
}: {
  elders: ElderSummary[]
  calls: CallListItem[]
  selectedCall: string | null
  onSelect: (callId: string) => void
}) {
  return (
    <Card
      title="Today's calls"
      subtitle="Click a row to open its timeline"
      icon={Users}
      action={<Pill>{elders.length} elders</Pill>}
      flush
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-subtle/50 text-left text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">
              <th className="h-10 px-3 sm:px-5">Elder</th>
              <th className="hidden h-10 px-3 whitespace-nowrap md:table-cell">Call window</th>
              <th className="hidden h-10 px-3 2xl:table-cell">Language</th>
              <th className="hidden h-10 px-3 sm:table-cell">Status</th>
              <th className="hidden h-10 px-3 whitespace-nowrap md:table-cell">Last call</th>
              <th className="h-10 px-3 text-right sm:px-5">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {elders.map((e) => {
              const selected = !!e.last_call_id && e.last_call_id === selectedCall
              const last = calls.find((c) => c.id === e.last_call_id)
              return (
                <tr
                  key={e.id}
                  onClick={() => e.last_call_id && onSelect(e.last_call_id)}
                  className={`group border-t border-line/70 transition-colors ${e.last_call_id ? 'cursor-pointer' : ''} ${
                    selected ? 'bg-accent/70' : 'hover:bg-subtle/50'
                  }`}
                >
                  <td className="relative px-3 py-3.5 sm:px-5">
                    {selected && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r-full bg-primary" aria-hidden />}
                    <div className="flex items-center gap-3">
                      <Avatar name={e.name} ring={e.status === 'scheduled' ? undefined : STATUS[e.status].ring} />
                      <div className="min-w-0">
                        <Link
                          to={`/people/${e.id}`}
                          onClick={(ev) => ev.stopPropagation()}
                          className="block truncate font-semibold text-ink hover:underline focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                          title={`Open ${e.name}'s profile`}
                        >
                          {e.name}
                        </Link>
                        <div className="text-xs text-muted">
                          {e.age} yrs · {e.city}
                          <span className="whitespace-nowrap md:hidden tabular-nums"> · {e.call_window}</span>
                        </div>
                        <div className="mt-1 sm:hidden">
                          <StatusPill status={e.status} />
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="hidden px-3 py-3.5 whitespace-nowrap text-ink-soft tabular-nums md:table-cell">
                    <span className="inline-flex items-center gap-1.5">
                      <Clock className="size-3.5 text-faint" aria-hidden /> {e.call_window}
                    </span>
                  </td>
                  <td className="hidden px-3 py-3.5 text-ink-soft 2xl:table-cell">{LANG[e.language]}</td>
                  <td className="hidden px-3 py-3.5 sm:table-cell">
                    <StatusPill status={e.status} />
                  </td>
                  <td className="hidden px-3 py-3.5 whitespace-nowrap text-ink-soft tabular-nums md:table-cell">
                    {last ? (
                      <>
                        {timeOf(last.started_at)}
                        {last.quality?.ttfa_median_ms != null && (
                          <span className="ml-1.5 text-xs text-muted">{(last.quality.ttfa_median_ms / 1000).toFixed(1)}s</span>
                        )}
                      </>
                    ) : (
                      <span className="text-faint">–</span>
                    )}
                  </td>
                  <td className="px-3 py-3.5 text-right sm:px-5">
                    <LinkButton href={`/call/${e.id}`} icon={Phone} tone="outline" title={`Start a web call for ${e.name}`}>
                      <span className="hidden sm:inline">Start call</span>
                    </LinkButton>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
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
    <Card title="Recent calls" subtitle="Latest first" icon={History} action={<Pill>{calls.length} total</Pill>}>
      {calls.length === 0 ? (
        <Empty icon={PhoneCall} title="No calls yet">
          Start a web call for an elder and it shows up here.
        </Empty>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {calls.slice(0, 9).map((c) => {
            const live = c.status === 'in_progress'
            const active = c.id === selectedCall
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => onSelect(c.id)}
                className={`flex items-center gap-3 rounded-xl p-3 text-left ring-1 transition ring-inset ${
                  active ? 'bg-accent/70 ring-primary/25' : 'ring-line/80 hover:bg-subtle/50 hover:ring-line'
                }`}
              >
                <Avatar name={c.elder_name} size="sm" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold text-ink">{c.elder_name}</span>
                  <span className="block truncate text-xs text-muted tabular-nums">
                    {timeOf(c.started_at)}
                    {c.quality?.ttfa_median_ms != null && ` · ${(c.quality.ttfa_median_ms / 1000).toFixed(1)}s median`}
                    {c.cost_inr != null && ` · ₹${c.cost_inr.toFixed(2)}`}
                  </span>
                </span>
                {live ? (
                  <Pill tone="teal">
                    <LiveDot className="mr-0.5" /> live
                  </Pill>
                ) : (
                  <Pill tone={c.status === 'completed' ? 'teal' : 'neutral'}>{c.status.replace('_', ' ')}</Pill>
                )}
              </button>
            )
          })}
        </div>
      )}
    </Card>
  )
}
