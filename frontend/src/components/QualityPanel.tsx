import { Download, ExternalLink, FileText, Gauge, Info, Ticket } from 'lucide-react'
import type { AppConfig, CallDetail } from '../lib/api.ts'
import { syncLabel } from '../lib/format.ts'
import LatencyChart from './LatencyChart.tsx'
import { Card, Empty, Pill, Stat } from './ui.tsx'

export default function QualityPanel({ detail, config }: { detail: CallDetail | null; config: AppConfig | null }) {
  if (!detail) {
    return (
      <Card title="Call quality" icon={Gauge} className="min-h-0" flush>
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
    <section className="flex min-h-0 flex-col rounded-[3px] border border-line bg-white shadow-card">
      <header className="flex min-h-12 items-center gap-2 border-b border-line px-5 py-3 text-[13px] font-semibold text-navy">
        <Gauge className="size-4 text-indigo" strokeWidth={2.2} aria-hidden /> Call quality
        {detail.live && <span className="ml-auto text-[11px] font-medium text-muted">updates at hang-up</span>}
      </header>
      <div className="scroll-quiet min-h-0 flex-1 space-y-6 overflow-y-auto p-5">
        <div>
          <div className="text-[11px] font-semibold tracking-wide text-muted uppercase">Time to first audio</div>
          <div className="mt-2 grid grid-cols-2 gap-4">
            <Stat emphasis label="Median" value={q?.ttfa_median_ms} unit="ms" note={`${q?.turns_measured ?? 0} replies measured`} />
            <Stat emphasis label="p90" value={q?.ttfa_p90_ms} unit="ms" note="9 in 10 replies faster" />
          </div>
        </div>

        <div>
          <LatencyChart turns={turns} />
          <p className="mt-2 flex gap-1.5 text-[11.5px] leading-snug text-muted">
            <Info className="mt-px size-3.5 shrink-0" aria-hidden />
            Measured at the gateway, from the end of the elder's speech to the first audio of the reply. Turns
            that save an entry include a model tool round trip.
          </p>
        </div>

        <div className="grid grid-cols-2 gap-x-4 gap-y-5 border-t border-line pt-5">
          <Stat label="Greeting" value={q?.greeting_ttfa_ms} unit="ms" note="answered → first word" />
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
          <p className="-mt-3 text-[11px] leading-snug text-muted">
            Estimate from configured rates (Gemini audio in ${rates.audio_in_usd_per_min}/min, out $
            {rates.audio_out_usd_per_min}/min, ₹{rates.inr_per_usd}/$). Not a bill.
          </p>
        )}

        <div className="border-t border-line pt-5">
          <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-muted uppercase">
            <Ticket className="size-3.5" aria-hidden /> Freshdesk sync
          </div>
          {detail.alerts.length === 0 ? (
            <p className="text-[13px] text-muted">No alerts on this call.</p>
          ) : (
            <ul className="space-y-2">
              {detail.alerts.map((a) => {
                const sync = syncLabel(a.sync_status)
                return (
                  <li key={a.id} className="flex flex-wrap items-center gap-2 rounded-[3px] bg-canvas px-3 py-2 text-[13px]">
                    <span className="font-semibold text-navy">{a.rule_id}</span>
                    <Pill tone={sync.tone}>{sync.text}</Pill>
                    {a.ticket_url && (
                      <a
                        className="ml-auto inline-flex items-center gap-1 text-[12px] font-semibold text-indigo-deep hover:underline"
                        href={a.ticket_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        #{a.freshdesk_ticket_id} <ExternalLink className="size-3" aria-hidden />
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
          <div className="border-t border-line pt-5">
            <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-muted uppercase">
              <FileText className="size-3.5" aria-hidden /> Debug log
            </div>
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
                      className="inline-flex items-center gap-1.5 rounded-full bg-canvas px-3 py-1.5 text-[12px] font-semibold text-navy ring-1 ring-line ring-inset transition hover:bg-indigo/10 hover:text-indigo-deep"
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
    </section>
  )
}
