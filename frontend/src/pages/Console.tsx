import { ChevronRight, Clock, History, Phone, PhoneCall, Users } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import AlertQueue from '../components/AlertQueue.tsx'
import AppShell from '../components/AppShell.tsx'
import QualityPanel from '../components/QualityPanel.tsx'
import Timeline from '../components/Timeline.tsx'
import {
  Avatar,
  Button,
  Card,
  CardHeader,
  Empty,
  LiveDot,
  MetricCard,
  PageHeader,
  Pill,
  StatusPill,
  SuggestionCard,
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
    <AppShell config={config}>
      <div className="space-y-6">
        {error && (
          <p className="rounded-xl border border-amber/40 bg-suggestion px-4 py-2.5 text-sm text-amber-ink" role="alert">
            {error}
          </p>
        )}

        <PageHeader
          title="RozCare – Care Console"
          subtitle={
            <>
              {greeting()}, Sunita. Snapshot of <span className="font-medium text-ink">today's check-ins</span> ·{' '}
              {new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}
            </>
          }
          action={<LiveBadge calls={calls} onSelect={select} />}
        />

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
          <div className="flex h-[720px] min-h-0 flex-col xl:col-span-2">
            <Timeline detail={detail} onVisit={onVisit} />
          </div>
          <div className="flex h-[720px] min-h-0 flex-col gap-6">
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

function LiveBadge({ calls, onSelect }: { calls: CallListItem[]; onSelect: (id: string) => void }) {
  const live = calls.find((c) => c.status === 'in_progress')
  if (!live) return null
  return (
    <button
      type="button"
      onClick={() => onSelect(live.id)}
      className="inline-flex items-center gap-2 rounded-full border border-teal/30 bg-teal/10 px-3.5 py-1.5 text-sm font-medium text-teal-ink transition hover:bg-teal/15"
    >
      <LiveDot /> Live call · {live.elder_name}
    </button>
  )
}

/** The one thing needing the care manager now, as a warm suggestion card. */
function Attention({ alerts, onSelect }: { alerts: Alert[]; onSelect: (callId: string) => void }) {
  const pendingVisit = alerts.find((a) => a.visits?.some((v) => v.state === 'pending_approval'))
  const open = alerts.filter((a) => a.state === 'open')
  const top = pendingVisit ?? open.find((a) => a.level === 'red') ?? open[0]
  if (!top) return null
  const visit = top.visits?.find((v) => v.state === 'pending_approval')
  return (
    <SuggestionCard
      title={visit ? 'A visit is waiting for your approval' : `${top.level === 'red' ? 'Red' : 'Amber'} alert needs a callback`}
      action={
        <Button size="sm" tone="outline" icon={ChevronRight} onClick={() => onSelect(top.call_id)}>
          Review
        </Button>
      }
    >
      <span className="font-medium text-ink">{top.elder_name}</span> · {top.reason}.{' '}
      {visit
        ? `${visit.kind} proposed for ${visit.proposed_time}; the elder has been told it is not booked yet.`
        : `You promised to call back by ${top.callback_by}.`}
      {open.length > 1 && ` ${open.length - 1} more open alert${open.length > 2 ? 's' : ''} below.`}
    </SuggestionCard>
  )
}

function Overview({ elders, calls, alerts }: { elders: ElderSummary[]; calls: CallListItem[]; alerts: Alert[] }) {
  const reached = elders.filter((e) => e.status === 'done' || e.status === 'alert').length
  const inCall = elders.filter((e) => e.status === 'in_call').length
  const openAlerts = alerts.filter((a) => a.state === 'open')
  const red = openAlerts.filter((a) => a.level === 'red').length
  const pending = alerts.flatMap((a) => a.visits ?? []).filter((v) => v.state === 'pending_approval').length
  const medians = calls.map((c) => c.quality?.ttfa_median_ms).filter((v): v is number => v != null)
  const latency = median(medians)

  return (
    <section>
      <h2 className="mb-4 text-lg font-semibold text-ink">Today's snapshot</h2>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          label="Check-ins today"
          emoji="📞"
          value={`${reached}/${elders.length}`}
          note={inCall ? `${inCall} in progress now` : 'elders reached'}
        />
        <MetricCard
          label="Open alerts"
          emoji="⚠️"
          value={openAlerts.length}
          note={red ? `${red} red, from the rules engine` : 'none urgent'}
          focus={openAlerts.length > 0}
        />
        <MetricCard label="Awaiting approval" emoji="🏠" value={pending} note={pending ? 'visit requests' : 'nothing pending'} />
        <MetricCard
          label="Reply latency"
          emoji="⚡"
          value={latency == null ? '–' : `${(latency / 1000).toFixed(1)}s`}
          note={`median time to first audio · ${medians.length} call${medians.length === 1 ? '' : 's'}`}
        />
      </div>
    </section>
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
    <section className="overflow-hidden rounded-xl border border-line bg-white shadow-card">
      <CardHeader title="Today's calls" icon={Users} action={<span className="text-sm text-muted">{elders.length} elders</span>} />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line text-left text-muted">
              <th className="h-11 px-5 font-medium">Elder</th>
              <th className="h-11 px-3 font-medium">Call window</th>
              <th className="h-11 px-3 font-medium">Language</th>
              <th className="h-11 px-3 font-medium">Status</th>
              <th className="h-11 px-3 font-medium">Last call</th>
              <th className="h-11 px-5 text-right font-medium">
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
                  className={`border-b border-line transition-colors last:border-0 ${
                    e.last_call_id ? 'cursor-pointer' : ''
                  } ${selected ? 'bg-accent' : 'hover:bg-subtle/60'}`}
                >
                  <td className="px-5 py-3">
                    <div className="flex items-center gap-3">
                      <Avatar name={e.name} />
                      <div className="min-w-0">
                        <div className="truncate font-medium text-ink">{e.name}</div>
                        <div className="text-xs text-muted">
                          {e.age} · {e.city}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap text-muted">
                    <span className="inline-flex items-center gap-1.5">
                      <Clock className="size-3.5" aria-hidden /> {e.call_window}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-muted">{LANG[e.language]}</td>
                  <td className="px-3 py-3">
                    <StatusPill status={e.status} />
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap text-muted tabular-nums">
                    {last ? (
                      <>
                        {timeOf(last.started_at)}
                        {last.quality?.ttfa_median_ms != null && (
                          <span className="text-xs"> · {(last.quality.ttfa_median_ms / 1000).toFixed(1)}s</span>
                        )}
                      </>
                    ) : (
                      '–'
                    )}
                  </td>
                  <td className="px-5 py-3 text-right">
                    <a
                      href={`/call/${e.id}`}
                      target="_blank"
                      rel="noreferrer"
                      onClick={(ev) => ev.stopPropagation()}
                      className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-white transition-colors hover:bg-primary/90"
                      title={`Start a web call for ${e.name}`}
                    >
                      <Phone className="size-3.5" aria-hidden /> Start call
                    </a>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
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
    <Card title="Recent calls" icon={History} action={<span className="text-sm text-muted">{calls.length} total</span>} flush>
      {calls.length === 0 ? (
        <Empty icon={PhoneCall} title="No calls yet">
          Start a web call for an elder and it shows up here.
        </Empty>
      ) : (
        <div className="grid grid-cols-1 divide-line sm:grid-cols-2 xl:grid-cols-3">
          {calls.slice(0, 9).map((c) => {
            const live = c.status === 'in_progress'
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => onSelect(c.id)}
                className={`flex items-center gap-3 border-b border-line px-5 py-3 text-left transition-colors ${
                  c.id === selectedCall ? 'bg-accent' : 'hover:bg-subtle/60'
                }`}
              >
                <Avatar name={c.elder_name} size="sm" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-ink">{c.elder_name}</span>
                  <span className="text-xs text-muted tabular-nums">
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
