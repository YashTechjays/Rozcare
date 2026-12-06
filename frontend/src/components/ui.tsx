import { type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import type { ElderStatus } from '../lib/api.ts'
import { STATUS } from '../lib/status.ts'

import type { Tone } from '../lib/status.ts'

export type { Tone }

const SURFACE = 'rounded-2xl border border-black/[0.06] bg-white shadow-card'

/** White card with an icon-tile header: the building block of every page. */
export function Card({
  title,
  subtitle,
  icon,
  iconTone,
  action,
  children,
  flush = false,
  className = '',
}: {
  title: string
  subtitle?: ReactNode
  icon?: LucideIcon
  iconTone?: Tone
  action?: ReactNode
  children: ReactNode
  flush?: boolean
  className?: string
}) {
  return (
    <section className={`${SURFACE} overflow-hidden ${className}`}>
      <CardHeader title={title} subtitle={subtitle} icon={icon} iconTone={iconTone} action={action} />
      <div className={flush ? '' : 'p-5'}>{children}</div>
    </section>
  )
}

/** Panel = a card whose body is laid out by the caller (timelines, scrolling lists). */
export function Panel({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`${SURFACE} flex min-h-0 flex-col overflow-hidden ${className}`}>{children}</section>
}

const ICON_TILE: Record<Tone, string> = {
  neutral: 'bg-subtle text-ink-soft',
  primary: 'bg-primary/[0.08] text-primary',
  teal: 'bg-teal/10 text-teal-ink',
  amber: 'bg-amber/12 text-amber-ink',
  red: 'bg-critical/10 text-critical-ink',
}

export function IconTile({ icon: Icon, tone = 'primary', size = 'md' }: { icon: LucideIcon; tone?: Tone; size?: 'sm' | 'md' | 'lg' }) {
  const box = { sm: 'size-7 rounded-lg', md: 'size-8 rounded-[10px]', lg: 'size-10 rounded-xl' }[size]
  const glyph = { sm: 'size-3.5', md: 'size-4', lg: 'size-5' }[size]
  return (
    <span className={`flex shrink-0 items-center justify-center ${box} ${ICON_TILE[tone]}`} aria-hidden>
      <Icon className={glyph} strokeWidth={2.1} />
    </span>
  )
}

export function CardHeader({
  title,
  subtitle,
  icon,
  iconTone = 'primary',
  action,
}: {
  title: ReactNode
  subtitle?: ReactNode
  icon?: LucideIcon
  iconTone?: Tone
  action?: ReactNode
}) {
  return (
    <header className="flex min-h-15 items-center justify-between gap-3 border-b border-line/80 px-5 py-3.5">
      <div className="flex min-w-0 items-center gap-3">
        {icon && <IconTile icon={icon} tone={iconTone} />}
        <div className="min-w-0 leading-tight">
          <h2 className="truncate text-[15px] font-semibold tracking-[-0.01em] text-ink">{title}</h2>
          {subtitle && <p className="mt-0.5 truncate text-xs text-muted">{subtitle}</p>}
        </div>
      </div>
      {action}
    </header>
  )
}

/** The dark signature band at the top of each page. */
export function Hero({
  eyebrow,
  title,
  children,
  aside,
}: {
  eyebrow: ReactNode
  title: ReactNode
  children?: ReactNode
  aside?: ReactNode
}) {
  return (
    <section className="mesh-night relative overflow-hidden rounded-3xl px-6 py-7 text-white shadow-lift sm:px-8 sm:py-8">
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.18] [background-image:radial-gradient(rgb(255_255_255/0.5)_1px,transparent_1px)] [background-size:22px_22px] [mask-image:linear-gradient(to_left,black,transparent_70%)]"
        aria-hidden
      />
      <div className="relative flex flex-wrap items-center justify-between gap-6">
        <div className="min-w-0 max-w-2xl">
          <p className="text-xs font-medium tracking-[0.14em] text-cyan uppercase">{eyebrow}</p>
          <h1 className="mt-2 text-[28px] leading-[1.15] font-semibold tracking-[-0.02em] sm:text-[32px]">{title}</h1>
          {children && <div className="mt-2 text-[15px] leading-relaxed text-white/65">{children}</div>}
        </div>
        {aside}
      </div>
    </section>
  )
}

/** KPI tile: icon, label, a big number, a note and an optional mini visual underneath. */
export function KpiCard({
  label,
  value,
  icon,
  tone = 'primary',
  note,
  visual,
  focus = false,
}: {
  label: string
  value: ReactNode
  icon: LucideIcon
  tone?: Tone
  note?: ReactNode
  visual?: ReactNode
  focus?: boolean
}) {
  return (
    <div
      className={`group relative flex flex-col overflow-hidden rounded-2xl border bg-white p-5 shadow-card transition duration-300 hover:-translate-y-0.5 hover:shadow-lift ${
        focus ? 'border-amber/40 ring-4 ring-amber/10' : 'border-black/[0.06]'
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-[13px] font-medium text-muted">{label}</p>
        <IconTile icon={icon} tone={tone} size="sm" />
      </div>
      <div className="mt-3 text-[32px] leading-none font-semibold tracking-[-0.03em] text-ink tabular-nums">{value}</div>
      {note && <p className="mt-2 text-xs text-muted">{note}</p>}
      {visual && <div className="mt-auto pt-4">{visual}</div>}
    </div>
  )
}

const TONES: Record<Tone, string> = {
  neutral: 'bg-subtle text-ink-soft ring-black/[0.06]',
  amber: 'bg-amber/10 text-amber-ink ring-amber/25',
  teal: 'bg-teal/10 text-teal-ink ring-teal/20',
  primary: 'bg-primary/[0.07] text-primary ring-primary/15',
  red: 'bg-critical/[0.08] text-critical-ink ring-critical/20',
}

/** Soft badge. */
export function Pill({ children, tone = 'neutral', icon: Icon }: { children: ReactNode; tone?: Tone; icon?: LucideIcon }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ring-1 ring-inset ${TONES[tone]}`}
    >
      {Icon && <Icon className="size-3" strokeWidth={2.5} aria-hidden />}
      {children}
    </span>
  )
}


export function StatusPill({ status }: { status: ElderStatus }) {
  const s = STATUS[status]
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ring-1 ring-inset ${TONES[s.tone]}`}
    >
      <span className={`size-1.5 rounded-full ${s.dot}`} aria-hidden />
      {s.label}
    </span>
  )
}

const BUTTONS = {
  primary:
    'bg-linear-to-b from-primary to-primary-deep text-white shadow-[0_1px_0_rgb(255_255_255/0.15)_inset,0_6px_16px_-6px_rgb(15_106_140/0.6)] hover:brightness-110',
  teal: 'bg-linear-to-b from-teal to-teal-ink text-white shadow-[0_1px_0_rgb(255_255_255/0.15)_inset,0_6px_16px_-6px_rgb(18_183_106/0.55)] hover:brightness-110',
  ink: 'bg-ink text-white hover:bg-ink/90',
  outline: 'border border-line bg-white text-ink shadow-card hover:border-primary/30 hover:text-primary',
  ghost: 'text-ink-soft hover:bg-subtle hover:text-ink',
  glass: 'glass-dark text-white hover:bg-white/15',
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
  const sizes = size === 'sm' ? 'h-8 px-3.5 text-xs' : 'h-10 px-5 text-sm'
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex items-center justify-center gap-1.5 rounded-full font-semibold whitespace-nowrap transition duration-200 active:scale-[0.98] ${sizes} ${BUTTONS[tone]} focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50`}
    >
      {Icon && <Icon className="size-4" strokeWidth={2.2} aria-hidden />}
      {children}
    </button>
  )
}

/** Same look as Button, for links (open a call page in a new tab). */
export function LinkButton({
  href,
  children,
  icon: Icon,
  tone = 'primary',
  size = 'sm',
  title,
}: {
  href: string
  children: ReactNode
  icon?: LucideIcon
  tone?: keyof typeof BUTTONS
  size?: 'sm' | 'md'
  title?: string
}) {
  const sizes = size === 'sm' ? 'h-8 px-3.5 text-xs' : 'h-10 px-5 text-sm'
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      title={title}
      onClick={(ev) => ev.stopPropagation()}
      className={`inline-flex items-center justify-center gap-1.5 rounded-full font-semibold whitespace-nowrap transition duration-200 active:scale-[0.98] ${sizes} ${BUTTONS[tone]}`}
    >
      {Icon && <Icon className="size-3.5" strokeWidth={2.2} aria-hidden />}
      {children}
    </a>
  )
}

// Avatar tints: picked from the name so each elder keeps one colour everywhere.
const AVATAR_TINTS = [
  'from-sky-100 to-cyan-50 text-primary-deep',
  'from-emerald-100 to-teal-50 text-teal-ink',
  'from-amber-100 to-orange-50 text-amber-ink',
  'from-rose-100 to-pink-50 text-rose-700',
  'from-indigo-100 to-violet-50 text-indigo-700',
]

function tintFor(name: string): string {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return AVATAR_TINTS[h % AVATAR_TINTS.length]
}

export function Avatar({ name, size = 'md', ring }: { name: string; size?: 'sm' | 'md' | 'lg'; ring?: string }) {
  const initials = name
    .split(/\s+/)
    .map((w) => w[0])
    .slice(0, 2)
    .join('')
    .toUpperCase()
  const sizes = { sm: 'size-7 text-[10px]', md: 'size-9 text-xs', lg: 'size-11 text-sm' }
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center rounded-full bg-linear-to-br font-semibold ${tintFor(name)} ${sizes[size]} ${
        ring ? `ring-2 ring-offset-2 ring-offset-white ${ring}` : 'ring-1 ring-black/[0.04]'
      }`}
      aria-hidden
    >
      {initials}
    </span>
  )
}

export function LiveDot({ className = '', tone = 'bg-teal' }: { className?: string; tone?: string }) {
  return (
    <span className={`relative inline-flex size-2 ${className}`} aria-hidden>
      <span className={`absolute inset-0 animate-ping rounded-full opacity-70 ${tone}`} />
      <span className={`relative size-2 rounded-full ${tone}`} />
    </span>
  )
}

/** Five bars moving like a voice: shown while someone is speaking. */
export function Equalizer({
  className = '',
  bar = 'bg-current',
  bars = 5,
  thick = false,
}: {
  className?: string
  bar?: string
  bars?: number
  thick?: boolean
}) {
  return (
    <span className={`inline-flex items-center ${thick ? 'gap-1.5' : 'gap-[3px]'} ${className}`} aria-hidden>
      {Array.from({ length: bars }, (_, i) => (
        <span
          key={i}
          className={`h-full ${thick ? 'w-[5px]' : 'w-[3px]'} origin-center animate-eq rounded-full ${bar}`}
          style={{ animationDelay: `${(i % 3) * 0.18 + i * 0.07}s` }}
        />
      ))}
    </span>
  )
}

/** A small number with a label, on a tinted tile. */
export function Stat({
  label,
  value,
  unit,
  note,
}: {
  label: string
  value: ReactNode
  unit?: string
  note?: ReactNode
}) {
  return (
    <div className="rounded-xl bg-subtle/70 px-3.5 py-3 ring-1 ring-black/[0.03] ring-inset">
      <div className="text-xs font-medium text-muted">{label}</div>
      <div className="mt-1 flex items-baseline gap-1 text-xl font-semibold tracking-[-0.02em] text-ink tabular-nums">
        {value ?? '–'}
        {value != null && unit && <span className="text-xs font-medium text-muted">{unit}</span>}
      </div>
      {note && <div className="mt-0.5 text-[11px] leading-snug text-muted">{note}</div>}
    </div>
  )
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <span className="relative mb-2 flex size-14 items-center justify-center">
        <span className="absolute inset-0 rounded-2xl bg-linear-to-br from-accent to-subtle" />
        <span className="absolute inset-0 rotate-6 rounded-2xl ring-1 ring-primary/10" />
        <Icon className="relative size-6 text-primary" strokeWidth={1.8} aria-hidden />
      </span>
      <p className="font-semibold text-ink">{title}</p>
      {children && <p className="max-w-sm text-sm leading-relaxed text-muted">{children}</p>}
    </div>
  )
}

/** Inline error banner. */
export function ErrorBanner({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-2xl border border-amber/30 bg-suggestion px-4 py-3 text-sm text-amber-ink" role="alert">
      {children}
    </p>
  )
}
