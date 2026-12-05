import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import AlertQueue from '../components/AlertQueue.tsx'
import QualityPanel from '../components/QualityPanel.tsx'
import Timeline from '../components/Timeline.tsx'
import { Card, Pill, StatusPill } from '../components/ui.tsx'
import { timeOf } from '../lib/format.ts'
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
      timers.current.detail = window.setTimeout(
        () => void loadDetail(selectedRef.current),
        REFRESH_DEBOUNCE_MS,
      )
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
    <div className="min-h-full bg-[#f6f7fb]">
      <header className="flex flex-wrap items-center justify-between gap-2 bg-navy px-6 py-3 text-white">
        <div>
          <h1 className="text-lg font-semibold">RozCare · Care console</h1>
          <p className="text-xs text-white/60">
            {config?.provider_name} · care manager Sunita Verma · synthetic demo data
          </p>
        </div>
        <nav className="flex items-center gap-3 text-sm">
          <Link to="/tests" className="rounded-full border border-white/30 px-3 py-1">
            Test results
          </Link>
          {config && (
            <span className="text-xs text-white/70">
              {config.live_model} · Freshdesk {config.freshdesk_enabled ? config.freshdesk_domain : 'off'}
            </span>
          )}
        </nav>
      </header>
      {error && <p className="bg-amber/15 px-6 py-2 text-sm text-ink">{error}</p>}

      <main className="grid gap-4 p-4 lg:grid-cols-[minmax(280px,1fr)_minmax(360px,1.4fr)_minmax(300px,1fr)]">
        <div className="space-y-4">
          <AlertQueue alerts={alerts} onVisit={onVisit} onAlert={onAlert} onRetry={onRetry} onSelectCall={select} />
          <Card title="Today's calls">
            <ul className="space-y-2">
              {elders.map((e) => (
                <li key={e.id} className={`border p-3 ${e.last_call_id && e.last_call_id === selectedCall ? 'border-indigo' : 'border-navy/10'}`}>
                  <div className="flex items-start justify-between gap-2">
                    <button type="button" className="text-left" onClick={() => e.last_call_id && select(e.last_call_id)}>
                      <div className="font-semibold">{e.name}</div>
                      <div className="text-xs text-navy/60">
                        {e.age} · {e.city} · {e.language === 'hi' ? 'Hindi' : 'English'} · {e.call_window}
                      </div>
                    </button>
                    <StatusPill status={e.status} />
                  </div>
                  <a
                    href={`/call/${e.id}`}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-2 inline-block rounded-full bg-indigo px-4 py-1 text-xs font-medium text-white"
                  >
                    Start web call
                  </a>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Recent calls">
            {calls.length === 0 && <p className="text-sm text-navy/50">No calls yet.</p>}
            <ul className="space-y-1 text-sm">
              {calls.slice(0, 10).map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => select(c.id)}
                    className={`flex w-full items-center justify-between px-2 py-1 text-left ${c.id === selectedCall ? 'bg-indigo/10' : ''}`}
                  >
                    <span>
                      {c.elder_name} · {timeOf(c.started_at)}
                    </span>
                    <Pill tone={c.status === 'in_progress' ? 'indigo' : c.status === 'completed' ? 'teal' : 'neutral'}>
                      {c.status.replace('_', ' ')}
                    </Pill>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
        </div>
        <Timeline detail={detail} onVisit={onVisit} />
        <QualityPanel detail={detail} config={config} />
      </main>
    </div>
  )
}
