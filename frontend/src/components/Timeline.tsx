import type { CallDetail, TimelineItem } from '../lib/api.ts'
import { Button, Card, Pill } from './ui.tsx'
import { syncLabel, timeOf } from '../lib/format.ts'

type Props = {
  detail: CallDetail | null
  onVisit: (visitId: string, decision: 'approve' | 'reject') => void
}

const ICONS: Record<string, string> = {
  care_log: '✎',
  rules: '⚖',
  alert: '⚠',
  visit: '⌂',
  notification: '✉',
}

export default function Timeline({ detail, onVisit }: Props) {
  if (!detail) {
    return (
      <Card title="Call timeline">
        <p className="text-sm text-navy/50">Select a call, or start a web call for an elder.</p>
      </Card>
    )
  }
  const { call, elder, live, timeline } = detail
  return (
    <Card
      title="Call timeline"
      action={
        <span className="text-xs text-navy/60">
          {elder.name} · {timeOf(call.started_at)} ·{' '}
          {live ? <span className="font-semibold text-indigo">● live</span> : call.status}
        </span>
      }
    >
      <ol className="space-y-2">
        {timeline.map((item, i) => (
          <li key={`${item.kind}-${item.at}-${i}`}>
            {item.kind === 'turn' ? <Turn item={item} /> : <Action item={item} onVisit={onVisit} />}
          </li>
        ))}
      </ol>
      {call.summary && (
        <p className="mt-4 border-t border-navy/10 pt-3 text-sm">
          <span className="font-semibold">Agent summary: </span>
          {call.summary}
        </p>
      )}
    </Card>
  )
}

function Turn({ item }: { item: TimelineItem }) {
  const agent = item.speaker === 'agent'
  return (
    <div className={`flex gap-2 ${agent ? '' : 'flex-row-reverse text-right'}`}>
      <div className={`max-w-[85%] px-3 py-2 text-sm ${agent ? 'bg-indigo/8' : 'bg-navy/5'}`}>
        <div className="text-[11px] font-semibold uppercase tracking-wide text-navy/50">
          {agent ? 'RozCare' : 'Elder'} · {timeOf(item.at)}
        </div>
        {item.text}
      </div>
    </div>
  )
}

function Action({ item, onVisit }: { item: TimelineItem; onVisit: Props['onVisit'] }) {
  const sync = item.sync_status ? syncLabel(item.sync_status) : null
  const tone = item.kind === 'alert' ? (item.level === 'red' ? 'border-[#c2410c]' : 'border-amber') : 'border-teal'
  return (
    <div className={`border-l-4 ${tone} bg-white py-1 pl-3 text-sm`}>
      <div className={item.undone ? 'text-navy/40 line-through' : ''}>
        <span className="mr-1" aria-hidden>{ICONS[item.kind]}</span>
        {item.text}
        {item.undone && <span className="ml-2 text-xs no-underline">(undone)</span>}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-navy/60">
        <span>{timeOf(item.at)}</span>
        {item.kind === 'alert' && item.ticket_url && (
          <a href={item.ticket_url} target="_blank" rel="noreferrer" className="font-medium text-indigo underline">
            Ticket #{item.ticket_id} raised
          </a>
        )}
        {sync && <Pill tone={sync.tone}>{sync.text}</Pill>}
        {item.kind === 'visit' && item.state !== 'pending_approval' && (
          <Pill tone={item.state === 'approved' ? 'teal' : 'neutral'}>{item.state}</Pill>
        )}
      </div>
      {item.kind === 'visit' && item.state === 'pending_approval' && item.id && (
        <div className="mt-2 flex items-center gap-2">
          <Pill tone="amber">Visit pending approval</Pill>
          <Button tone="teal" onClick={() => onVisit(item.id!, 'approve')}>Approve</Button>
          <Button tone="outline" onClick={() => onVisit(item.id!, 'reject')}>Reject</Button>
        </div>
      )}
    </div>
  )
}
