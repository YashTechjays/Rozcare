import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { Pill } from '../components/ui.tsx'
import { timeOf } from '../lib/format.ts'
import { getCalls, getTests, saveTest, type CallListItem, type TestCase } from '../lib/api.ts'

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

  return (
    <div className="min-h-full bg-[#f6f7fb]">
      <header className="flex items-center justify-between bg-navy px-6 py-3 text-white">
        <h1 className="text-lg font-semibold">RozCare · Scripted test calls</h1>
        <Link to="/" className="rounded-full border border-white/30 px-3 py-1 text-sm">
          Console
        </Link>
      </header>
      {error && <p className="bg-amber/15 px-6 py-2 text-sm">{error}</p>}
      <main className="space-y-4 p-4">
        <section className="flex flex-wrap gap-6 border border-navy/15 bg-white p-4">
          <Summary label="Passed" value={`${verdicts.filter((v) => v === 'pass').length} / ${tests.length}`} />
          <Summary label="Failed" value={String(verdicts.filter((v) => v === 'fail').length)} />
          <Summary label="Median of call medians" value={fmt(percentileOf(medians, 50))} />
          <Summary label="Worst call p90" value={fmt(p90s.length ? Math.max(...p90s) : null)} />
          <p className="max-w-md text-xs text-navy/60">
            2 languages × 2 conditions × 3 scenarios. Run each call from the call page, pick it here,
            then mark the checks by hand. Latency, alerts and ticket come from the call record.
          </p>
        </section>

        <div className="overflow-x-auto border border-navy/15 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-navy/5 text-xs uppercase tracking-wide text-navy/70">
              <tr>
                <th className="p-2">Test</th>
                <th className="p-2">Say</th>
                <th className="p-2">Call</th>
                <th className="p-2">Checks</th>
                <th className="p-2">TTFA median / p90</th>
                <th className="p-2">Ticket</th>
                <th className="p-2">Result</th>
              </tr>
            </thead>
            <tbody>
              {tests.map((t, i) => {
                const v = verdicts[i]
                const elderCalls = calls.filter((c) => c.elder_id === t.elder_id)
                return (
                  <tr key={t.id} className="border-t border-navy/10 align-top">
                    <td className="p-2">
                      <div className="font-semibold">
                        {t.id} · {t.title}
                      </div>
                      <div className="text-xs text-navy/60">
                        {t.language_name} · {t.condition_name}
                      </div>
                      <a href={`/call/${t.elder_id}`} target="_blank" rel="noreferrer" className="text-xs text-indigo underline">
                        open call page
                      </a>
                    </td>
                    <td className="max-w-xs p-2">
                      <div>{t.script}</div>
                      <div className="text-xs text-navy/60">Expect: {t.expect}</div>
                    </td>
                    <td className="p-2">
                      <select
                        className="max-w-44 border border-navy/20 p-1 text-xs"
                        value={t.run?.call_id ?? ''}
                        onChange={(e) => void update(t, { call_id: e.target.value || null })}
                      >
                        <option value="">— pick call —</option>
                        {elderCalls.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.elder_name} {timeOf(c.started_at)} ({c.status})
                          </option>
                        ))}
                      </select>
                      {t.auto && (
                        <div className="mt-1 text-xs text-navy/60">
                          {t.auto.doses_logged.length > 0 && <div>doses: {t.auto.doses_logged.join(', ')}</div>}
                          {t.auto.alerts.length > 0 && <div>alerts: {t.auto.alerts.join(', ')}</div>}
                          <div>barge-ins: {t.auto.barge_ins ?? 0}</div>
                        </div>
                      )}
                    </td>
                    <td className="p-2">
                      {t.checks.map((c) => {
                        const value = t.run?.checks[c] ?? null
                        return (
                          <div key={c} className="mb-1 flex items-center gap-1 text-xs">
                            <CheckButton active={value === true} tone="pass" onClick={() => void update(t, { check: [c, value === true ? null : true] })} />
                            <CheckButton active={value === false} tone="fail" onClick={() => void update(t, { check: [c, value === false ? null : false] })} />
                            <span>{c}</span>
                          </div>
                        )
                      })}
                    </td>
                    <td className="p-2 whitespace-nowrap">
                      {fmt(t.auto?.ttfa_median_ms ?? null)} / {fmt(t.auto?.ttfa_p90_ms ?? null)}
                    </td>
                    <td className="p-2">{t.auto ? (t.auto.ticket_created ? 'yes' : 'no') : '–'}</td>
                    <td className="p-2">
                      <Pill tone={v === 'pass' ? 'teal' : v === 'fail' ? 'amber' : 'neutral'}>
                        {v === 'pass' ? '✓ pass' : v === 'fail' ? '✗ fail' : 'pending'}
                      </Pill>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </main>
    </div>
  )
}

function fmt(ms: number | null): string {
  return ms == null ? '–' : `${ms} ms`
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs uppercase tracking-wide text-navy/60">{label}</div>
      <div className="text-xl font-semibold">{value}</div>
    </div>
  )
}

function CheckButton({ active, tone, onClick }: { active: boolean; tone: 'pass' | 'fail'; onClick: () => void }) {
  const on = tone === 'pass' ? 'bg-teal text-white' : 'bg-amber text-white'
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      aria-label={tone}
      className={`h-5 w-5 rounded-full border text-[10px] ${active ? on : 'border-navy/30 text-navy/40'}`}
    >
      {tone === 'pass' ? '✓' : '✗'}
    </button>
  )
}
