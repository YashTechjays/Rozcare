import type { ReactNode } from 'react'
import type { ElderStatus } from '../lib/api.ts'

export function Card({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <section className="border border-navy/15 bg-white">
      <header className="flex items-center justify-between border-b border-navy/10 px-4 py-2">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-navy">{title}</h2>
        {action}
      </header>
      <div className="p-4">{children}</div>
    </section>
  )
}

const STATUS_STYLE: Record<ElderStatus, [string, string]> = {
  scheduled: ['Scheduled', 'bg-navy/8 text-navy'],
  in_call: ['● In call', 'bg-indigo text-white'],
  done: ['✓ Done', 'bg-teal text-white'],
  alert: ['! Alert', 'bg-amber text-white'],
  no_answer: ['No answer', 'bg-ink/15 text-ink'],
}

export function StatusPill({ status }: { status: ElderStatus }) {
  const [label, style] = STATUS_STYLE[status]
  return <span className={`rounded-full px-3 py-0.5 text-xs font-semibold ${style}`}>{label}</span>
}

export function Pill({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'neutral' | 'amber' | 'teal' | 'indigo' | 'red' }) {
  const tones = {
    neutral: 'bg-navy/8 text-navy',
    amber: 'bg-amber/15 text-[#8a5a12]',
    teal: 'bg-teal/15 text-[#11694f]',
    indigo: 'bg-indigo/15 text-[#3a42c4]',
    red: 'bg-[#c2410c]/12 text-[#9a330a]',
  }
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${tones[tone]}`}>{children}</span>
}

export function Button({
  children,
  onClick,
  tone = 'indigo',
  disabled,
}: {
  children: ReactNode
  onClick: () => void
  tone?: 'indigo' | 'teal' | 'outline'
  disabled?: boolean
}) {
  const tones = {
    indigo: 'bg-indigo text-white',
    teal: 'bg-teal text-white',
    outline: 'border border-navy/30 text-navy',
  }
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`rounded-full px-4 py-1.5 text-sm font-medium ${tones[tone]} disabled:opacity-50`}
    >
      {children}
    </button>
  )
}
