import { Download, ExternalLink, FileText, Gauge, Info, Ticket } from 'lucide-react'
import type { ReactNode } from 'react'
import type { AppConfig, CallDetail } from '../lib/api.ts'
import { syncLabel, getTicketProvider } from '../lib/format.ts'
import LatencyChart from './LatencyChart.tsx'
import { Card, CardHeader, Empty, Panel, Pill, Stat } from './ui.tsx'

const TARGET_MS = 1000

export default function QualityPanel({ detail, config }: { detail: CallDetail | null; config: AppConfig | null }) {
  if (!detail) {
    return (
      <Card title="Call quality" icon={Gauge} className="min-h-0 flex-1" flush>
        <Empty icon={Gauge} title="No call selected">
          Latency per turn, barge-ins and cost appear here for the selected call.
        </Empty>
      </Card>
    )
  }
  const q = detail.call.quality
  const turns = detail.call.latency_turns ?? []
  const rates = config?.cost_rates
  return (
    <Panel className="flex-1">
      <CardHeader
        title="Call quality"
        subtitle={detail.live ? 'Updates at hang-up' : 'Measured at the gateway'}
        icon={Gauge}
      />
      <div className="scroll-quiet min-h-0 flex-1 space-y-6 overflow-y-auto p-5">
        <div className="flex items-center gap-5">
          <RadialGauge median={q?.ttfa_median_ms ?? null} p90={q?.ttfa_p90_ms ?? null} />
          <div className="min-w-0 flex-1 space-y-3">
            <div>
              <div className="text-xs font-medium text-muted">p90</div>
              <div className="text-xl font-semibold tracking-[-0.02em] text-ink tabular-nums">
                {q?.ttfa_p90_ms != null ? (
                  <>
                    {q.ttfa_p90_ms.toLocaleString()} <span className="text-xs font-medium text-muted">ms</span>
                  </>
                ) : (
                  '–'
                )}
              </div>
              <div className="text-[11px] text-muted">9 in 10 replies faster</div>
            </div>
            <div className="text-[11px] text-muted">{q?.turns_measured ?? 0} replies measured</div>
            {q?.ttfa_median_ms != null && (
              <Pill tone={q.ttfa_median_ms <= TARGET_MS ? 'teal' : 'amber'}>
                {q.ttfa_median_ms <= TARGET_MS ? 'Within 1 s target' : 'Above 1 s target'}
              </Pill>
            )}
          </div>
        </div>

        <div>
          <SectionLabel>Time to first audio, per reply</SectionLabel>
          <LatencyChart turns={turns} />
          <p className="mt-2 flex gap-1.5 text-[11.5px] leading-snug text-muted">
            <Info className="mt-px size-3.5 shrink-0" aria-hidden />
            From the end of the elder's speech to the first audio of the reply. Turns that save an entry include a model
            tool round trip.
          </p>
        </div>

        <div>
          <div className="grid grid-cols-2 gap-2.5">
            <Stat label="Greeting" value={q?.greeting_ttfa_ms?.toLocaleString()} unit="ms" note="answered → first word" />
            <Stat label="Barge-ins" value={q?.barge_ins ?? 0} note="elder talked over the agent" />
            <Stat
              label="Cost of this call"
              value={detail.call.cost_inr == null ? null : `₹${detail.call.cost_inr.toFixed(2)}`}
              note={detail.call.cost_inr == null ? 'computed at hang-up' : 'estimate'}
            />
            <Stat
              label="Audio"
              value={q ? Math.round(q.audio_in_s + q.audio_out_s) : null}
              unit="s"
              note={q ? `${q.audio_in_s}s in · ${q.audio_out_s}s out` : undefined}
            />
          </div>
          {rates && (
            <p className="mt-2 text-[11px] leading-snug text-muted">
              Estimate from configured rates (Gemini audio in ${rates.audio_in_usd_per_min}/min, out $
              {rates.audio_out_usd_per_min}/min, ₹{rates.inr_per_usd}/$). Not a bill.
            </p>
          )}
        </div>

        <div>
          <SectionLabel icon={<Ticket className="size-3.5" aria-hidden />}>{getTicketProvider()} sync</SectionLabel>
          {detail.alerts.length === 0 ? (
            <p className="text-[13px] text-muted">No alerts on this call.</p>
          ) : (
            <ul className="space-y-2">
              {detail.alerts.map((a) => {
                const sync = syncLabel(a.sync_status)
                return (
                  <li
                    key={a.id}
                    className="flex flex-wrap items-center gap-2 rounded-xl bg-subtle/70 px-3 py-2.5 text-sm ring-1 ring-black/[0.03] ring-inset"
                  >
                    <span className={`size-2 rounded-full ${a.level === 'red' ? 'bg-critical' : 'bg-amber'}`} aria-hidden />
                    <span className="font-semibold text-ink">{a.rule_id}</span>
                    <Pill tone={sync.tone}>{sync.text}</Pill>
                    {a.ticket_url && (
                      <a
                        className="ml-auto inline-flex items-center gap-1 text-[12px] font-semibold text-primary hover:underline"
                        href={a.ticket_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        #{a.ticket_number ?? a.freshdesk_ticket_id} <ExternalLink className="size-3" aria-hidden />
                      </a>
                    )}
                    {a.sync_error && <span className="w-full text-[11.5px] text-amber-ink">{a.sync_error}</span>}
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        {detail.trace && Object.keys(detail.trace).length > 0 && (
          <div>
            <SectionLabel icon={<FileText className="size-3.5" aria-hidden />}>Debug log</SectionLabel>
            <div className="flex flex-wrap gap-2">
              {(
                [
                  ['trace', 'Full call log'],
                  ['caller', 'Elder audio'],
                  ['agent', 'Agent audio'],
                ] as const
              ).map(
                ([kind, label]) =>
                  detail.trace?.[kind] && (
                    <a
                      key={kind}
                      href={detail.trace[kind]}
                      download
                      className="inline-flex h-8 items-center gap-1.5 rounded-full border border-line bg-white px-3.5 text-xs font-semibold text-ink shadow-card transition hover:border-primary/30 hover:text-primary"
                    >
                      <Download className="size-3.5" aria-hidden /> {label}
                    </a>
                  ),
              )}
            </div>
            <p className="mt-2 text-[11px] leading-snug text-muted">
              Every message to and from Gemini, the tools and the browser, with timestamps. Also in
              backend/logs/calls/{detail.call.id}/.
            </p>
          </div>
        )}
      </div>
    </Panel>
  )
}

function SectionLabel({ children, icon }: { children: ReactNode; icon?: ReactNode }) {
  return (
    <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-[0.1em] text-muted uppercase">
      {icon}
      {children}
    </div>
  )
}

// Gauge geometry: a 240° arc opening at the bottom, angles clockwise from +x (SVG y points down).
const SIZE = 132
const C = SIZE / 2
const R = 54
const START = 150
const SWEEP = 240

function point(angle: number, r = R): [number, number] {
  const rad = (angle * Math.PI) / 180
  return [C + r * Math.cos(rad), C + r * Math.sin(rad)]
}

function arc(from: number, to: number): string {
  const [x1, y1] = point(from)
  const [x2, y2] = point(to)
  return `M${x1},${y1} A${R},${R} 0 ${to - from > 180 ? 1 : 0} 1 ${x2},${y2}`
}

/** Median time to first audio on a 0..max arc, with a tick at the 1 s target. */
function RadialGauge({ median, p90 }: { median: number | null; p90: number | null }) {
  const max = Math.max(3000, Math.ceil(((p90 ?? median ?? 0) * 1.1) / 1000) * 1000)
  const frac = median == null ? 0 : Math.min(1, median / max)
  const end = START + SWEEP * frac
  const target = START + SWEEP * (TARGET_MS / max)
  const [tx1, ty1] = point(target, R - 9)
  const [tx2, ty2] = point(target, R + 9)
  const [lx, ly] = point(target, R + 18)
  return (
    <figure className="relative shrink-0" style={{ width: SIZE, height: SIZE }}>
      <svg width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} className="overflow-visible" role="img"
        aria-label={median == null ? 'No replies measured yet' : `Median time to first audio ${median} ms, target 1 second`}>
        <defs>
          <linearGradient id="gauge-fill" x1="0" y1="1" x2="1" y2="0">
            <stop offset="0%" stopColor="#0f6a8c" />
            <stop offset="100%" stopColor="#22c3dd" />
          </linearGradient>
        </defs>
        <path d={arc(START, START + SWEEP)} fill="none" stroke="#eef1f5" strokeWidth={11} strokeLinecap="round" />
        {median != null && (
          <path d={arc(START, Math.max(START + 0.5, end))} fill="none" stroke="url(#gauge-fill)" strokeWidth={11} strokeLinecap="round" />
        )}
        <line x1={tx1} y1={ty1} x2={tx2} y2={ty2} stroke="#0b1220" strokeWidth={2} strokeLinecap="round" />
        <text x={lx} y={ly + 3} textAnchor="middle" fontSize={9.5} fontWeight={600} fill="#667085">
          1s
        </text>
      </svg>
      <figcaption className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="text-[26px] leading-none font-semibold tracking-[-0.03em] text-ink tabular-nums">
          {median == null ? '–' : (median / 1000).toFixed(2)}
          {median != null && <span className="text-sm font-medium text-muted">s</span>}
        </span>
        <span className="mt-1 text-[11px] font-medium text-muted">median</span>
      </figcaption>
    </figure>
  )
}
