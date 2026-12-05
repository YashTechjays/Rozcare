import type { Alert } from '../lib/api.ts'
import { Button, Card, Pill } from './ui.tsx'
import { syncLabel } from '../lib/format.ts'

type Props = {
  alerts: Alert[]
  onVisit: (visitId: string, decision: 'approve' | 'reject') => void
  onAlert: (alertId: string, decision: 'approve' | 'reject') => void
  onRetry: (alertId: string) => void
  onSelectCall: (callId: string) => void
}

export default function AlertQueue({ alerts, onVisit, onAlert, onRetry, onSelectCall }: Props) {
  const open = alerts.filter((a) => a.state === 'open' || a.visits?.some((v) => v.state === 'pending_approval'))
  return (
    <Card title={`Alert queue (${open.length})`}>
      {open.length === 0 && <p className="text-sm text-navy/50">Nothing needs attention.</p>}
      <div className="space-y-3">
        {open.map((a) => {
          const sync = syncLabel(a.sync_status)
          const pending = a.visits?.find((v) => v.state === 'pending_approval')
          return (
            <article key={a.id} className={`border-l-4 p-3 ${a.level === 'red' ? 'border-[#c2410c] bg-[#c2410c]/5' : 'border-amber bg-amber/5'}`}>
              <button type="button" onClick={() => onSelectCall(a.call_id)} className="text-left">
                <div className="flex items-center gap-2">
                  <Pill tone={a.level === 'red' ? 'red' : 'amber'}>{a.level.toUpperCase()}</Pill>
                  <span className="font-semibold">{a.elder_name}</span>
                  <span className="text-xs text-navy/50">{a.rule_id}</span>
                </div>
                <p className="mt-1 text-sm">{a.reason}</p>
                <p className="text-xs text-navy/60">Callback promised by {a.callback_by}</p>
              </button>
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                <Pill tone={sync.tone}>{sync.text}</Pill>
                {a.ticket_url && (
                  <a href={a.ticket_url} target="_blank" rel="noreferrer" className="font-medium text-indigo underline">
                    Ticket #{a.freshdesk_ticket_id}
                  </a>
                )}
                {a.sync_status === 'sync_failed' && (
                  <button type="button" className="text-indigo underline" onClick={() => onRetry(a.id)}>
                    retry
                  </button>
                )}
              </div>
              {pending && (
                <div className="mt-3 border-t border-navy/10 pt-2">
                  <p className="text-sm">
                    <span className="font-medium capitalize">{pending.kind}</span> requested for {pending.proposed_time}
                    <span className="ml-1 text-xs text-navy/60">· pending approval</span>
                  </p>
                  <div className="mt-2 flex gap-2">
                    <Button tone="teal" onClick={() => onVisit(pending.id, 'approve')}>Approve visit</Button>
                    <Button tone="outline" onClick={() => onVisit(pending.id, 'reject')}>Reject</Button>
                  </div>
                </div>
              )}
              {a.state === 'open' && (
                <div className="mt-2 flex gap-3 text-xs">
                  <button type="button" className="font-medium text-teal underline" onClick={() => onAlert(a.id, 'approve')}>
                    Acknowledge alert
                  </button>
                  <button type="button" className="text-navy/60 underline" onClick={() => onAlert(a.id, 'reject')}>
                    Close as not needed
                  </button>
                </div>
              )}
            </article>
          )
        })}
      </div>
    </Card>
  )
}
