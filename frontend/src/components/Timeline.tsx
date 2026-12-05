import {
  Activity,
  AudioLines,
  Check,
  ExternalLink,
  FaceSlightlySmiling,
  House,
  Mail,
  MessagesSquare,
  Pill as PillIcon,
  Scale,
  Sparkles,
  TriangleExclamationPoint,
  X,
  type LucideIcon,
} from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { CallDetail, TimelineItem } from '../lib/api.ts'
import { syncLabel, timeOf } from '../lib/format.ts'
import { BrandMark } from './AppHeader.tsx'
import { Avatar, Button, Empty, LiveDot, Pill } from './ui.tsx'

type Props = {
  detail: CallDetail | null
  onVisit: (visitId: string, decision: 'approve' | 'reject') => void
}

export default function Timeline({ detail, onVisit }: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const count = detail?.timeline.length ?? 0
  const live = detail?.live ?? false

  // While a call is live, keep the newest line in view (unless the user scrolled up to read).
  useEffect(() => {
    const el = scroller.current
    if (!el || !live) return
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 240) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [count, live])

  return (
    <section className="flex min-h-0 flex-col rounded-[3px] border border-line bg-white shadow-card">
      {detail ? (
        <TimelineHeader detail={detail} />
      ) : (
        <header className="flex min-h-12 items-center gap-2 border-b border-line px-5 py-3 text-[13px] font-semibold text-navy">
          <MessagesSquare className="size-4 text-indigo" aria-hidden /> Call timeline
        </header>
      )}
      <div ref={scroller} className="scroll-quiet min-h-0 flex-1 overflow-y-auto bg-[linear-gradient(#fbfbfe,#fff)] px-5 py-5">
        {!detail ? (
          <Empty icon={MessagesSquare} title="No call selected">
            Pick a call on the left, or start a web call for an elder to watch it here live.
          </Empty>
        ) : (
          <>
            <ol className="space-y-3">
              {detail.timeline.map((item, i) => (
                <li key={`${item.kind}-${item.at}-${i}`} className="animate-rise">
                  {item.kind === 'turn' ? (
                    <Turn item={item} elderName={detail.elder.name} />
                  ) : (
                    <Action item={item} onVisit={onVisit} />
                  )}
                </li>
              ))}
            </ol>
            {live && (
              <div className="mt-4 flex items-center gap-2 text-[12px] text-indigo-deep">
                <AudioLines className="size-4 animate-pulse" aria-hidden /> Listening…
              </div>
            )}
            {detail.call.summary && (
              <div className="mt-6 rounded-[3px] bg-navy p-4 text-white shadow-lift">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-white/60 uppercase">
                  <Sparkles className="size-3.5 text-[#a9afff]" aria-hidden /> Agent summary
                </div>
                <p className="mt-1.5 text-[13.5px] leading-relaxed text-white/90">{detail.call.summary}</p>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  )
}

function TimelineHeader({ detail }: { detail: CallDetail }) {
  const { call, elder, live } = detail
  return (
    <header className="flex items-center gap-3 border-b border-line px-5 py-3">
      <Avatar name={elder.name} />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="truncate text-[14px] font-semibold text-navy">{elder.name}</div>
        <div className="text-[12px] text-muted">
          {elder.city} · started {timeOf(call.started_at)}
        </div>
      </div>
      {live ? (
        <span className="inline-flex items-center gap-2 rounded-full bg-indigo/10 px-3 py-1 text-[12px] font-semibold text-indigo-deep ring-1 ring-indigo/25 ring-inset">
          <LiveDot /> Live call
        </span>
      ) : (
        <Pill tone={call.status === 'completed' ? 'teal' : 'neutral'} icon={call.status === 'completed' ? Check : undefined}>
          {call.status.replace('_', ' ')}
        </Pill>
      )}
    </header>
  )
}

function Turn({ item, elderName }: { item: TimelineItem; elderName: string }) {
  const agent = item.speaker === 'agent'
  return (
    <div className={`flex items-end gap-2.5 ${agent ? '' : 'flex-row-reverse'}`}>
      {agent ? (
        <span className="scale-90">
          <BrandMark />
        </span>
      ) : (
        <Avatar name={elderName} size="sm" />
      )}
      <div
        className={`max-w-[78%] rounded-2xl px-3.5 py-2.5 text-[14px] leading-snug ${
          agent
            ? 'rounded-bl-[4px] bg-white text-ink shadow-card ring-1 ring-line ring-inset'
            : 'rounded-br-[4px] bg-indigo text-white shadow-sm shadow-indigo/25'
        }`}
      >
        <div className={`mb-0.5 text-[10.5px] font-semibold tracking-wide uppercase ${agent ? 'text-indigo-deep/80' : 'text-white/70'}`}>
          {agent ? 'RozCare' : elderName.split(' ')[0]} · {timeOf(item.at)}
        </div>
        {item.text}
      </div>
    </div>
  )
}

function iconFor(item: TimelineItem): { icon: LucideIcon; tint: string } {
  if (item.kind === 'care_log') {
    if (item.text.startsWith('Symptom')) return { icon: Activity, tint: 'bg-teal/10 text-teal-ink' }
    if (item.text.startsWith('Mood')) return { icon: FaceSlightlySmiling, tint: 'bg-teal/10 text-teal-ink' }
    return { icon: PillIcon, tint: 'bg-teal/10 text-teal-ink' }
  }
  if (item.kind === 'alert')
    return item.level === 'red'
      ? { icon: TriangleExclamationPoint, tint: 'bg-critical text-white' }
      : { icon: TriangleExclamationPoint, tint: 'bg-amber text-white' }
  if (item.kind === 'rules') return { icon: Scale, tint: 'bg-navy/[0.07] text-navy' }
  if (item.kind === 'visit') return { icon: House, tint: 'bg-amber/15 text-amber-ink' }
  return { icon: Mail, tint: 'bg-indigo/10 text-indigo-deep' }
}

function Action({ item, onVisit }: { item: TimelineItem; onVisit: Props['onVisit'] }) {
  const sync = item.sync_status ? syncLabel(item.sync_status) : null
  const { icon: Icon, tint } = iconFor(item)
  const alert = item.kind === 'alert'
  const pendingVisit = item.kind === 'visit' && item.state === 'pending_approval' && item.id
  const [label, ...rest] = item.text.split(': ')
  const body = rest.join(': ')
  return (
    <div
      className={`mx-auto flex max-w-[92%] gap-3 rounded-[3px] px-3.5 py-3 ${
        alert
          ? item.level === 'red'
            ? 'bg-critical/[0.05] ring-1 ring-critical/25 ring-inset'
            : 'bg-amber/[0.07] ring-1 ring-amber/30 ring-inset'
          : pendingVisit
            ? 'bg-amber/[0.06] ring-1 ring-amber/35 ring-inset'
            : 'bg-white ring-1 ring-line ring-inset'
      }`}
    >
      <span className={`mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full ${tint}`}>
        <Icon className="size-3.5" strokeWidth={2.4} aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <div className={`text-[13px] leading-snug ${item.undone ? 'text-muted line-through' : 'text-ink'}`}>
          {body ? (
            <>
              <span className="font-semibold text-navy">{label}</span>
              <span className="text-muted"> · </span>
              {body}
            </>
          ) : (
            <span className={alert ? 'font-semibold text-navy' : ''}>{item.text}</span>
          )}
          {item.undone && <span className="ml-2 text-[11px] no-underline">(undone)</span>}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11.5px] text-muted">
          <span className="tabular-nums">{timeOf(item.at)}</span>
          {alert && item.ticket_url && (
            <a
              href={item.ticket_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-semibold text-indigo-deep hover:underline"
            >
              Ticket #{item.ticket_id} raised <ExternalLink className="size-3" aria-hidden />
            </a>
          )}
          {sync && <Pill tone={sync.tone}>{sync.text}</Pill>}
          {item.kind === 'visit' && item.state !== 'pending_approval' && (
            <Pill tone={item.state === 'approved' ? 'teal' : 'neutral'} icon={item.state === 'approved' ? Check : X}>
              {item.state === 'approved' ? 'Approved' : 'Rejected'}
            </Pill>
          )}
        </div>
        {pendingVisit && (
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <Pill tone="amber">Pending your approval</Pill>
            <Button size="sm" tone="teal" icon={Check} onClick={() => onVisit(item.id!, 'approve')}>
              Approve
            </Button>
            <Button size="sm" tone="outline" icon={X} onClick={() => onVisit(item.id!, 'reject')}>
              Reject
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}
