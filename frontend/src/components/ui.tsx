import { Heart, Info, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import type { ElderStatus } from '../lib/api.ts'

type Tone = 'neutral' | 'amber' | 'teal' | 'primary' | 'red'

/** White rounded card with an icon + title header, the building block of every page. */
export function Card({
  title,
  icon: Icon,
  iconTone = 'text-primary',
  action,
  children,
  flush = false,
  className = '',
}: {
  title: string
  icon?: LucideIcon
  iconTone?: string
  action?: ReactNode
  children: ReactNode
  flush?: boolean
  className?: string
}) {
  return (
    <section className={`rounded-xl border border-line bg-white shadow-card ${className}`}>
      <CardHeader title={title} icon={Icon} iconTone={iconTone} action={action} />
      <div className={flush ? '' : 'p-5'}>{children}</div>
    </section>
  )
}

export function CardHeader({
  title,
  icon: Icon,
  iconTone = 'text-primary',
  action,
}: {
  title: ReactNode
  icon?: LucideIcon
  iconTone?: string
  action?: ReactNode
}) {
  return (
    <header className="flex min-h-14 items-center justify-between gap-3 border-b border-line px-5 py-3.5">
      <h2 className="flex items-center gap-2 text-[15px] font-semibold tracking-tight text-ink">
        {Icon && <Icon className={`size-5 ${iconTone}`} strokeWidth={2} aria-hidden />}
        {title}
      </h2>
      {action}
    </header>
  )
}

/** Page title card: a heart in a tinted circle, the title and a one-line subtitle. */
export function PageHeader({ title, subtitle, action }: { title: string; subtitle: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-line bg-white p-6 shadow-card">
      <div className="flex items-center gap-3">
        <span className="rounded-full bg-primary/10 p-2">
          <Heart className="size-5 text-primary" aria-hidden />
        </span>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
          <p className="text-sm text-muted">{subtitle}</p>
        </div>
      </div>
      {action}
    </div>
  )
}

/** The one thing that needs attention, on a warm yellow ground. */
export function SuggestionCard({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex items-start gap-3 rounded-xl bg-suggestion p-4">
      <span className="mt-0.5 rounded-full bg-amber/20 p-1.5">
        <Info className="size-4 text-amber" aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <p className="mb-0.5 text-sm font-medium text-ink">{title}</p>
        <div className="text-sm text-muted">{children}</div>
      </div>
      {action}
    </div>
  )
}

export function MetricCard({
  label,
  value,
  emoji,
  note,
  focus = false,
}: {
  label: string
  value: ReactNode
  emoji?: string
  note?: ReactNode
  focus?: boolean
}) {
  return (
    <div
      className={`rounded-xl border bg-white p-5 shadow-card transition duration-200 hover:-translate-y-0.5 hover:shadow-lift ${
        focus ? 'border-amber/50 ring-1 ring-amber/30' : 'border-line'
      }`}
    >
      <p className="mb-2 text-xs font-medium tracking-wide text-muted uppercase">{label}</p>
      <div className="flex items-center gap-2">
        {emoji && (
          <span className="text-2xl" aria-hidden>
            {emoji}
          </span>
        )}
        <span className="text-2xl font-semibold text-ink tabular-nums">{value}</span>
      </div>
      {note && <p className="mt-1 text-xs text-muted">{note}</p>}
    </div>
  )
}

const TONES: Record<Tone, string> = {
  neutral: 'border-line bg-white text-ink/70',
  amber: 'border-amber/40 bg-amber/10 text-amber-ink',
  teal: 'border-teal/30 bg-teal/10 text-teal-ink',
  primary: 'border-primary/25 bg-accent text-primary',
  red: 'border-critical/30 bg-critical/10 text-critical-ink',
}

/** Outline badge. */
export function Pill({ children, tone = 'neutral', icon: Icon }: { children: ReactNode; tone?: Tone; icon?: LucideIcon }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${TONES[tone]}`}
    >
      {Icon && <Icon className="size-3" strokeWidth={2.5} aria-hidden />}
      {children}
    </span>
  )
}

const STATUS: Record<ElderStatus, { label: string; tone: Tone; dot: string }> = {
  scheduled: { label: 'Scheduled', tone: 'neutral', dot: 'bg-muted/60' },
  in_call: { label: 'In call', tone: 'primary', dot: 'bg-primary animate-pulse' },
  done: { label: 'Done', tone: 'teal', dot: 'bg-teal' },
  alert: { label: 'Alert', tone: 'amber', dot: 'bg-amber' },
  no_answer: { label: 'No answer', tone: 'neutral', dot: 'bg-muted' },
}

export function StatusPill({ status }: { status: ElderStatus }) {
  const s = STATUS[status]
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${TONES[s.tone]}`}
    >
      <span className={`size-1.5 rounded-full ${s.dot}`} aria-hidden />
      {s.label}
    </span>
  )
}

const BUTTONS = {
  primary: 'bg-primary text-white hover:bg-primary/90',
  teal: 'bg-teal text-white hover:bg-teal/90',
  ink: 'bg-ink text-white hover:bg-ink/90',
  outline: 'border border-line bg-white text-ink hover:bg-accent hover:text-primary',
  ghost: 'text-ink/70 hover:bg-accent hover:text-primary',
}

export function Button({
  children,
  onClick,
  tone = 'primary',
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
  const sizes = size === 'sm' ? 'h-8 px-3 text-xs' : 'h-9 px-4 text-sm'
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex items-center justify-center gap-1.5 rounded-md font-medium whitespace-nowrap transition-colors ${sizes} ${BUTTONS[tone]} focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50`}
    >
      {Icon && <Icon className="size-4" strokeWidth={2.2} aria-hidden />}
      {children}
    </button>
  )
}

export function Avatar({ name, size = 'md' }: { name: string; size?: 'sm' | 'md' | 'lg' }) {
  const initials = name
    .split(/\s+/)
    .map((w) => w[0])
    .slice(0, 2)
    .join('')
    .toUpperCase()
  const sizes = { sm: 'size-7 text-[10px]', md: 'size-9 text-xs', lg: 'size-11 text-sm' }
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center rounded-full bg-primary/10 font-semibold text-primary ${sizes[size]}`}
      aria-hidden
    >
      {initials}
    </span>
  )
}

export function LiveDot({ className = '', tone = 'bg-teal' }: { className?: string; tone?: string }) {
  return (
    <span className={`relative inline-flex size-2.5 ${className}`} aria-hidden>
      <span className={`absolute inset-0 animate-ping rounded-full opacity-60 ${tone}`} />
      <span className={`relative size-2.5 rounded-full ${tone}`} />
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
      <div className="text-xs font-medium tracking-wide text-muted uppercase">{label}</div>
      <div
        className={`mt-1 flex items-baseline gap-1 font-semibold tracking-tight text-ink tabular-nums ${emphasis ? 'text-[28px]' : 'text-2xl'}`}
      >
        {value ?? '–'}
        {value != null && unit && <span className="text-sm font-medium text-muted">{unit}</span>}
      </div>
      {note && <div className="mt-0.5 text-xs text-muted">{note}</div>}
    </div>
  )
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
      <span className="mb-2 flex size-12 items-center justify-center rounded-full bg-subtle text-muted">
        <Icon className="size-6" strokeWidth={1.8} aria-hidden />
      </span>
      <p className="font-medium text-ink">{title}</p>
      {children && <p className="max-w-sm text-sm text-muted">{children}</p>}
    </div>
  )
}
