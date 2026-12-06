import { Check, CircleX, ClipboardCheck, ExternalLink, Gauge, Hourglass, Languages, Ticket, Timer, Volume2, X } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import AppShell from '../components/AppShell.tsx'
import { CardHeader, ErrorBanner, Hero, KpiCard, Pill } from '../components/ui.tsx'
import { timeOf } from '../lib/format.ts'
import { getCalls, getConfig, getTests, saveTest, type AppConfig, type CallListItem, type TestCase } from '../lib/api.ts'

const percentileOf = (values: number[], p: number) => {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.max(1, Math.ceil((p / 100) * sorted.length)) - 1]
}

function verdict(t: TestCase): 'pass' | 'fail' | 'pending' {
  const values = t.checks.map((c) => t.run?.checks[c])
  if (values.some((v) => v === false)) return 'fail'
  if (values.every((v) => v === true)) return 'pass'
  return 'pending'
}

export default function Tests() {
  const [tests, setTests] = useState<TestCase[]>([])
  const [calls, setCalls] = useState<CallListItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [config, setConfig] = useState<AppConfig | null>(null)

  useEffect(() => {
    getConfig().then(setConfig, () => undefined)
  }, [])

  const load = useCallback(async () => {
    try {
      const [t, c] = await Promise.all([getTests(), getCalls()])
      setTests(t)
      setCalls(c)
    } catch (e) {
      setError(String(e))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const update = async (t: TestCase, patch: Partial<{ call_id: string | null; check: [string, boolean | null]; notes: string }>) => {
    const checks = { ...(t.run?.checks ?? {}) }
    if (patch.check) checks[patch.check[0]] = patch.check[1]
    try {
      await saveTest(t.id, {
        call_id: patch.call_id !== undefined ? patch.call_id : (t.run?.call_id ?? null),
        checks,
        notes: patch.notes ?? t.run?.notes ?? '',
      })
      await load()
    } catch (e) {
      setError(String(e))
    }
  }

  const medians = tests.map((t) => t.auto?.ttfa_median_ms).filter((v): v is number => v != null)
  const p90s = tests.map((t) => t.auto?.ttfa_p90_ms).filter((v): v is number => v != null)
  const verdicts = tests.map(verdict)

  const passed = verdicts.filter((v) => v === 'pass').length
  const failed = verdicts.filter((v) => v === 'fail').length

  return (
    <AppShell config={config}>
      <div className="space-y-6">
        {error && <ErrorBanner>{error}</ErrorBanner>}
        <Hero eyebrow="Measurement · the judges' checklist" title="Scripted test calls">
          2 languages × 2 conditions (quiet, TV noise) × 3 scenarios. Run each call from its call page, link it here
          and mark the checks.
        </Hero>

        <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Results so far">
          <KpiCard
            label="Passed"
            icon={Check}
            tone="teal"
            value={
              <>
                {passed}
                <span className="text-xl text-faint">/{tests.length}</span>
              </>
            }
            note="all checks marked pass"
            visual={
              <div className="flex gap-1" role="img" aria-label={`${passed} passed, ${failed} failed`}>
                {verdicts.map((v, i) => (
                  <span
                    key={i}
                    className={`h-1.5 flex-1 rounded-full ${v === 'pass' ? 'bg-teal' : v === 'fail' ? 'bg-amber' : 'bg-subtle'}`}
                  />
                ))}
              </div>
            }
          />
          <KpiCard label="Failed" icon={CircleX} tone={failed ? 'amber' : 'neutral'} value={failed} note="any check marked fail" focus={failed > 0} />
          <KpiCard label="Median TTFA" icon={Gauge} value={fmt(percentileOf(medians, 50))} note="median of the linked calls" />
          <KpiCard
            label="Worst p90"
            icon={Timer}
            value={fmt(p90s.length ? Math.max(...p90s) : null)}
            note="slowest linked call, 9 in 10 replies"
          />
        </section>

        <div className="overflow-hidden rounded-2xl border border-black/[0.06] bg-white shadow-card">
          <CardHeader title="Test matrix" subtitle="Link a call, then mark each check" icon={ClipboardCheck} action={<Pill>{tests.length} calls</Pill>} />
          <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-subtle/50 text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">
              <tr>
                <th className="px-4 py-3">Test</th>
                <th className="px-4 py-3">Elder says</th>
                <th className="px-4 py-3">Linked call</th>
                <th className="px-4 py-3">Checks</th>
                <th className="px-4 py-3 whitespace-nowrap">TTFA median / p90</th>
                <th className="px-4 py-3">Ticket</th>
                <th className="px-4 py-3">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/70">
              {tests.map((t, i) => {
                const v = verdicts[i]
                const elderCalls = calls.filter((c) => c.elder_id === t.elder_id)
                return (
                  <tr key={t.id} className="align-top transition hover:bg-subtle/40">
                    <td className="px-4 py-4">
                      <div className="flex items-center gap-2">
                        <span className="rounded-md bg-night px-1.5 py-0.5 font-mono text-[11px] font-semibold text-cyan">{t.id}</span>
                        <span className="font-semibold text-ink">{t.title}</span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        <Pill icon={Languages}>{t.language_name}</Pill>
                        <Pill icon={Volume2} tone={t.condition === 'tv' ? 'amber' : 'neutral'}>
                          {t.condition_name}
                        </Pill>
                      </div>
                      <a
                        href={`/call/${t.elder_id}`}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-2 inline-flex items-center gap-1 text-[12px] font-semibold text-primary hover:underline"
                      >
                        Open call page <ExternalLink className="size-3" aria-hidden />
                      </a>
                    </td>
                    <td className="max-w-xs px-4 py-4">
                      <p className="text-ink italic">{t.script}</p>
                      <p className="mt-1.5 text-[12px] text-muted">
                        <span className="font-semibold text-ink/70">Expect:</span> {t.expect}
                      </p>
                    </td>
                    <td className="px-4 py-4">
                      <select
                        className="h-8 max-w-48 rounded-full border border-line bg-white px-3 text-[12px] text-ink shadow-card focus:outline-2 focus:outline-primary"
                        value={t.run?.call_id ?? ''}
                        onChange={(e) => void update(t, { call_id: e.target.value || null })}
                      >
                        <option value="">Link a call…</option>
                        {elderCalls.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.elder_name} {timeOf(c.started_at)} ({c.status})
                          </option>
                        ))}
                      </select>
                      {t.auto && (
                        <div className="mt-2 space-y-0.5 text-[11.5px] text-muted">
                          {t.auto.doses_logged.length > 0 && <div>Doses: {t.auto.doses_logged.join(', ')}</div>}
                          {t.auto.alerts.length > 0 && <div>Alerts: {t.auto.alerts.join(', ')}</div>}
                          <div>Barge-ins: {t.auto.barge_ins ?? 0}</div>
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-4">
                      <div className="space-y-1.5">
                        {t.checks.map((c) => {
                          const value = t.run?.checks[c] ?? null
                          return (
                            <div key={c} className="flex items-center gap-2 text-[12.5px]">
                              <span className="inline-flex overflow-hidden rounded-full ring-1 ring-line ring-inset">
                                <CheckButton active={value === true} tone="pass" onClick={() => void update(t, { check: [c, value === true ? null : true] })} />
                                <CheckButton active={value === false} tone="fail" onClick={() => void update(t, { check: [c, value === false ? null : false] })} />
                              </span>
                              <span className={value === null ? 'text-muted' : 'text-ink'}>{c}</span>
                            </div>
                          )
                        })}
                      </div>
                    </td>
                    <td className="px-4 py-4 whitespace-nowrap tabular-nums">
                      <span className="font-semibold text-ink">{fmt(t.auto?.ttfa_median_ms ?? null)}</span>
                      <span className="text-muted"> / {fmt(t.auto?.ttfa_p90_ms ?? null)}</span>
                    </td>
                    <td className="px-4 py-4">
                      {t.auto ? (
                        <Pill tone={t.auto.ticket_created ? 'teal' : 'neutral'} icon={Ticket}>
                          {t.auto.ticket_created ? 'Created' : 'None'}
                        </Pill>
                      ) : (
                        <span className="text-muted">–</span>
                      )}
                    </td>
                    <td className="px-4 py-4">
                      <Pill tone={v === 'pass' ? 'teal' : v === 'fail' ? 'amber' : 'neutral'} icon={v === 'pass' ? Check : v === 'fail' ? X : Hourglass}>
                        {v === 'pass' ? 'Pass' : v === 'fail' ? 'Fail' : 'Pending'}
                      </Pill>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          </div>
        </div>
      </div>
    </AppShell>
  )
}

function fmt(ms: number | null): string {
  return ms == null ? '–' : `${ms} ms`
}

function CheckButton({ active, tone, onClick }: { active: boolean; tone: 'pass' | 'fail'; onClick: () => void }) {
  const on = tone === 'pass' ? 'bg-teal text-white' : 'bg-amber text-white'
  const Icon = tone === 'pass' ? Check : X
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      aria-label={tone}
      className={`flex h-6 w-7 items-center justify-center transition ${active ? on : 'text-ink/35 hover:bg-canvas hover:text-ink'}`}
    >
      <Icon className="size-3.5" strokeWidth={2.8} aria-hidden />
    </button>
  )
}
