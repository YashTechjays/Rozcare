import type { AppConfig, CallDetail } from '../lib/api.ts'
import LatencyChart from './LatencyChart.tsx'
import { Card, Pill } from './ui.tsx'
import { syncLabel } from '../lib/format.ts'

function Stat({ label, value, unit, note }: { label: string; value: number | null | undefined; unit: string; note?: string }) {
  return (
    <div>
      <div className="text-xs uppercase tracking-wide text-navy/60">{label}</div>
      <div className="text-2xl font-semibold text-ink">
        {value ?? '–'}
        {value != null && <span className="ml-0.5 text-sm font-normal text-navy/60">{unit}</span>}
      </div>
      {note && <div className="text-[11px] text-navy/50">{note}</div>}
    </div>
  )
}

export default function QualityPanel({ detail, config }: { detail: CallDetail | null; config: AppConfig | null }) {
  if (!detail) {
    return (
      <Card title="Call quality">
        <p className="text-sm text-navy/50">No call selected.</p>
      </Card>
    )
  }
  const q = detail.call.quality
  const turns = detail.call.latency_turns ?? []
  return (
    <Card title="Call quality">
      <div className="grid grid-cols-2 gap-4">
        <Stat label="TTFA median" value={q?.ttfa_median_ms} unit="ms" note={`${q?.turns_measured ?? 0} reply turns`} />
        <Stat label="TTFA p90" value={q?.ttfa_p90_ms} unit="ms" />
        <Stat label="Greeting" value={q?.greeting_ttfa_ms} unit="ms" note="call answered → first audio" />
        <Stat label="Barge-ins" value={q?.barge_ins ?? 0} unit="" />
      </div>
      <h3 className="mt-5 mb-1 text-sm font-semibold text-navy">Time to first audio per turn</h3>
      <LatencyChart turns={turns} />
      <p className="text-[11px] text-navy/50">
        Measured at the gateway: end of the elder's speech → first audio chunk of the reply.
      </p>

      <div className="mt-5 grid grid-cols-2 gap-4">
        <Stat
          label="Cost of this call"
          value={detail.call.cost_inr}
          unit="₹"
          note={detail.call.cost_inr == null ? 'computed when the call ends' : 'estimate'}
        />
        <Stat label="Audio in / out" value={q ? Math.round(q.audio_in_s + q.audio_out_s) : null} unit="s" note={q ? `${q.audio_in_s}s in · ${q.audio_out_s}s out` : undefined} />
      </div>
      <p className="mt-1 text-[11px] text-navy/50">
        Estimate from env rates (Gemini audio in ${config?.cost_rates.audio_in_usd_per_min}/min, out $
        {config?.cost_rates.audio_out_usd_per_min}/min, ₹{config?.cost_rates.inr_per_usd}/$), not a bill.
      </p>

      <h3 className="mt-5 mb-2 text-sm font-semibold text-navy">Freshdesk sync</h3>
      {detail.alerts.length === 0 && <p className="text-sm text-navy/50">No alerts on this call.</p>}
      <ul className="space-y-1">
        {detail.alerts.map((a) => {
          const sync = syncLabel(a.sync_status)
          return (
            <li key={a.id} className="flex flex-wrap items-center gap-2 text-sm">
              <span>{a.rule_id}</span>
              <Pill tone={sync.tone}>{sync.text}</Pill>
              {a.ticket_url && (
                <a className="text-indigo underline" href={a.ticket_url} target="_blank" rel="noreferrer">
                  #{a.freshdesk_ticket_id}
                </a>
              )}
              {a.sync_error && <span className="text-xs text-amber">{a.sync_error}</span>}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}
