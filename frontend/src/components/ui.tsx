import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import type { ElderStatus } from '../lib/api.ts'

type Tone = 'neutral' | 'amber' | 'teal' | 'indigo' | 'red'

export function Card({
  title,
  icon: Icon,
  action,
  children,
  flush = false,
  className = '',
}: {
  title: string
  icon?: LucideIcon
  action?: ReactNode
  children: ReactNode
  flush?: boolean
  className?: string
}) {
  return (
    <section className={`rounded-[3px] border border-line bg-white shadow-card ${className}`}>
      <header className="flex min-h-12 items-center justify-between gap-3 border-b border-line px-5 py-3">
        <h2 className="flex items-center gap-2 text-[13px] font-semibold tracking-[-0.005em] text-navy">
          {Icon && <Icon className="size-4 text-indigo" strokeWidth={2.2} aria-hidden />}
          {title}
        </h2>
        {action}
      </header>
      <div className={flush ? '' : 'p-5'}>{children}</div>
    </section>
  )
}

const TONES: Record<Tone, string> = {
  neutral: 'bg-navy/[0.06] text-navy/75 ring-navy/10',
  amber: 'bg-amber/12 text-amber-ink ring-amber/30',
  teal: 'bg-teal/10 text-teal-ink ring-teal/25',
  indigo: 'bg-indigo/10 text-indigo-deep ring-indigo/25',
  red: 'bg-critical/10 text-critical-ink ring-critical/25',
}

export function Pill({ children, tone = 'neutral', icon: Icon }: { children: ReactNode; tone?: Tone; icon?: LucideIcon }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold whitespace-nowrap ring-1 ring-inset ${TONES[tone]}`}
    >
      {Icon && <Icon className="size-3" strokeWidth={2.5} aria-hidden />}
      {children}
    </span>
  )
}

const STATUS: Record<ElderStatus, { label: string; tone: Tone; dot: string }> = {
  scheduled: { label: 'Scheduled', tone: 'neutral', dot: 'bg-navy/35' },
  in_call: { label: 'In call', tone: 'indigo', dot: 'bg-indigo animate-pulse' },
  done: { label: 'Done', tone: 'teal', dot: 'bg-teal' },
  alert: { label: 'Alert', tone: 'amber', dot: 'bg-amber' },
  no_answer: { label: 'No answer', tone: 'neutral', dot: 'bg-ink/40' },
}

export function StatusPill({ status }: { status: ElderStatus }) {
  const s = STATUS[status]
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${TONES[s.tone]}`}
    >
      <span className={`size-1.5 rounded-full ${s.dot}`} aria-hidden />
      {s.label}
    </span>
  )
}

const BUTTONS = {
  indigo: 'bg-indigo text-white shadow-sm shadow-indigo/30 hover:bg-indigo-deep',
  teal: 'bg-teal text-white shadow-sm shadow-teal/30 hover:brightness-95',
  navy: 'bg-navy text-white hover:bg-navy-deep',
  outline: 'bg-white text-navy ring-1 ring-inset ring-navy/15 hover:bg-navy/[0.04]',
  ghost: 'text-navy/70 hover:bg-navy/[0.05] hover:text-navy',
}

export function Button({
  children,
  onClick,
  tone = 'indigo',
  icon: Icon,
  size = 'md',
  disabled,
}: {
  children: ReactNode
  onClick: () => void
  tone?: keyof typeof BUTTONS
  icon?: LucideIcon
  size?: 'sm' | 'md'
  disabled?: boolean
}) {
  const sizes = size === 'sm' ? 'h-8 px-3.5 text-[12.5px]' : 'h-9 px-4 text-[13px]'
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex items-center justify-center gap-1.5 rounded-full font-semibold transition ${sizes} ${BUTTONS[tone]} focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo disabled:pointer-events-none disabled:opacity-50`}
    >
      {Icon && <Icon className="size-3.5" strokeWidth={2.4} aria-hidden />}
      {children}
    </button>
  )
}

const AVATAR_TINTS = [
  'from-indigo to-[#8f96ff]',
  'from-teal to-[#5fd0b4]',
  'from-amber to-[#f0c27a]',
  'from-navy to-[#3b3d7a]',
  'from-[#7a5cff] to-[#a99bff]',
]

export function Avatar({ name, size = 'md' }: { name: string; size?: 'sm' | 'md' | 'lg' }) {
  const initials = name
    .split(/\s+/)
    .map((w) => w[0])
    .slice(0, 2)
    .join('')
    .toUpperCase()
  const tint = AVATAR_TINTS[[...name].reduce((n, c) => n + c.charCodeAt(0), 0) % AVATAR_TINTS.length]
  const sizes = { sm: 'size-7 text-[10px]', md: 'size-9 text-xs', lg: 'size-11 text-sm' }
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center rounded-full bg-linear-to-br font-semibold text-white ${tint} ${sizes[size]}`}
      aria-hidden
    >
      {initials}
    </span>
  )
}

export function LiveDot({ className = '' }: { className?: string }) {
  return (
    <span className={`relative inline-flex size-2 ${className}`} aria-hidden>
      <span className="absolute inset-0 animate-ping rounded-full bg-indigo opacity-60" />
      <span className="relative size-2 rounded-full bg-indigo" />
    </span>
  )
}

export function Stat({
  label,
  value,
  unit,
  note,
  emphasis = false,
}: {
  label: string
  value: ReactNode
  unit?: string
  note?: ReactNode
  emphasis?: boolean
}) {
  return (
    <div>
      <div className="text-[11px] font-semibold tracking-wide text-muted uppercase">{label}</div>
      <div
        className={`mt-1 flex items-baseline gap-1 font-semibold tracking-tight tabular-nums ${emphasis ? 'text-[28px] text-navy' : 'text-[22px] text-ink'}`}
      >
        {value ?? '–'}
        {value != null && unit && <span className="text-[13px] font-medium text-muted">{unit}</span>}
      </div>
      {note && <div className="mt-0.5 text-[11.5px] text-muted">{note}</div>}
    </div>
  )
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
      <span className="flex size-10 items-center justify-center rounded-full bg-indigo/8 text-indigo">
        <Icon className="size-5" strokeWidth={2} aria-hidden />
      </span>
      <p className="text-sm font-semibold text-navy">{title}</p>
      {children && <p className="max-w-xs text-[13px] text-muted">{children}</p>}
    </div>
  )
}
