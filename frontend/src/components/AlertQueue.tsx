import { Check, Clock, ExternalLink, House, RefreshCw, ShieldCheck, TriangleExclamationPoint, X } from 'lucide-react'
import type { Alert } from '../lib/api.ts'
import { syncLabel, getTicketProvider } from '../lib/format.ts'
import { Avatar, Button, Card, Empty, Pill } from './ui.tsx'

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
    <Card
      title="Needs attention"
      icon={TriangleExclamationPoint}
      iconTone={open.length ? 'amber' : 'teal'}
      subtitle="Alerts and visits from today's calls"
      action={open.length > 0 && <Pill tone="amber">{open.length} open</Pill>}
      flush
    >
      {open.length === 0 ? (
        <Empty icon={ShieldCheck} title="All clear">
          Alerts from the rules engine appear here for you to act on.
        </Empty>
      ) : (
        <div className="scroll-quiet max-h-[40rem] space-y-3 overflow-y-auto p-4">
          {open.map((a) => (
            <AlertCard key={a.id} alert={a} onVisit={onVisit} onAlert={onAlert} onRetry={onRetry} onSelectCall={onSelectCall} />
          ))}
        </div>
      )}
    </Card>
  )
}

function AlertCard({ alert: a, onVisit, onAlert, onRetry, onSelectCall }: { alert: Alert } & Omit<Props, 'alerts'>) {
  const red = a.level === 'red'
  const sync = syncLabel(a.sync_status)
  const pending = a.visits?.find((v) => v.state === 'pending_approval')
  return (
    <article
      className={`relative animate-rise overflow-hidden rounded-2xl bg-white shadow-card ring-1 ring-inset ${
        red ? 'ring-critical/20' : 'ring-amber/25'
      }`}
    >
      <span
        className={`absolute inset-y-0 left-0 w-1 bg-linear-to-b ${red ? 'from-critical to-coral' : 'from-amber to-orange-300'}`}
        aria-hidden
      />
      <span
        className={`pointer-events-none absolute inset-x-0 top-0 h-20 bg-linear-to-b ${red ? 'from-critical/[0.06]' : 'from-amber/[0.08]'} to-transparent`}
        aria-hidden
      />
      <button type="button" onClick={() => onSelectCall(a.call_id)} className="relative block w-full p-4 pb-3 text-left">
        <div className="flex items-start gap-3">
          <Avatar name={a.elder_name ?? 'Elder'} />
          <div className="min-w-0 flex-1">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-[14px] font-semibold text-ink">{a.elder_name}</span>
              <Pill tone={red ? 'red' : 'amber'}>
                {a.level.toUpperCase()} · {a.rule_id}
              </Pill>
            </div>
            <p className="mt-0.5 text-[13.5px] font-medium text-ink [overflow-wrap:anywhere]">{a.reason}</p>
            {a.callback_by && (
              <p className="mt-1.5 inline-flex items-center gap-1 text-[12px] text-muted">
                <Clock className="size-3.5" aria-hidden /> Callback promised by{' '}
                <span className="font-semibold text-ink">{a.callback_by}</span>
              </p>
            )}
          </div>
        </div>
      </button>

      <div className="relative flex flex-wrap items-center gap-2 px-4 pb-3">
        <Pill tone={sync.tone}>{sync.text}</Pill>
        {a.ticket_url && (
          <a
            href={a.ticket_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-[12px] font-semibold text-primary hover:underline"
          >
            {getTicketProvider() === 'Salesforce' ? 'Case' : 'Ticket'} #{a.ticket_number ?? a.freshdesk_ticket_id}{' '}
            <ExternalLink className="size-3" aria-hidden />
          </a>
        )}
        {a.sync_status === 'sync_failed' && (
          <Button size="sm" tone="ghost" icon={RefreshCw} onClick={() => onRetry(a.id)}>
            Retry
          </Button>
        )}
      </div>

      {pending && (
        <div className="relative mx-4 mb-3 rounded-xl bg-suggestion/70 p-3 ring-1 ring-amber/30 ring-inset">
          <div className="flex items-start gap-2 text-[13px]">
            <House className="mt-0.5 size-4 shrink-0 text-amber-ink" aria-hidden />
            <span className="font-semibold capitalize text-ink">{pending.kind}</span>
            <span className="text-muted [overflow-wrap:anywhere]">· {pending.proposed_time}</span>
          </div>
          <p className="mt-0.5 text-[11.5px] text-amber-ink">Waiting for your approval. The elder has been told it is not booked yet.</p>
          <div className="mt-2.5 flex gap-2">
            <Button size="sm" tone="teal" icon={Check} onClick={() => onVisit(pending.id, 'approve')}>
              Approve visit
            </Button>
            <Button size="sm" tone="outline" icon={X} onClick={() => onVisit(pending.id, 'reject')}>
              Reject
            </Button>
          </div>
        </div>
      )}

      {a.state === 'open' && (
        <div className="relative flex items-center gap-1 border-t border-line/80 bg-subtle/40 px-2 py-1.5">
          <Button size="sm" tone="ghost" icon={Check} onClick={() => onAlert(a.id, 'approve')}>
            Acknowledge
          </Button>
          <Button size="sm" tone="ghost" icon={X} onClick={() => onAlert(a.id, 'reject')}>
            Close as not needed
          </Button>
        </div>
      )}
    </article>
  )
}
