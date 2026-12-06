import { ClipboardCheck, HeartPulse, LayoutDashboard, PhoneCall, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { NavLink } from 'react-router'
import type { AppConfig } from '../lib/api.ts'

export function BrandMark({ size = 'md' }: { size?: 'sm' | 'md' | 'lg' }) {
  const box = { sm: 'size-7 rounded-lg', md: 'size-9 rounded-xl', lg: 'size-11 rounded-2xl' }[size]
  const glyph = { sm: 'size-4', md: 'size-[18px]', lg: 'size-5' }[size]
  return (
    <span
      className={`relative flex ${box} shrink-0 items-center justify-center bg-linear-to-br from-cyan via-primary to-primary-deep text-white shadow-glow`}
      aria-hidden
    >
      <span className="absolute inset-px rounded-[inherit] bg-linear-to-b from-white/25 to-transparent" />
      <HeartPulse className={`relative ${glyph}`} strokeWidth={2.3} />
    </span>
  )
}

function Wordmark({ dark = false }: { dark?: boolean }) {
  return (
    <span className={`text-[19px] font-semibold tracking-[-0.02em] ${dark ? 'text-white' : 'text-ink'}`}>
      Roz<span className={dark ? 'text-cyan' : 'text-primary'}>Care</span>
    </span>
  )
}

type NavItem = { to: string; label: string; description: string; icon: LucideIcon; end?: boolean }

const NAV: NavItem[] = [
  { to: '/', label: 'Care console', description: "Today's check-ins", icon: LayoutDashboard, end: true },
  { to: '/tests', label: 'Test results', description: 'Scripted calls', icon: ClipboardCheck },
]

/** Page frame: a night sidebar on the left, the page scrolling on a cool light canvas. */
export default function AppShell({ config, children }: { config: AppConfig | null; children: ReactNode }) {
  return (
    <div className="flex h-full w-full overflow-hidden bg-canvas">
      <Sidebar config={config} />
      <main className="scroll-quiet relative min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
        <div
          className="pointer-events-none absolute inset-x-0 top-0 h-80 bg-[radial-gradient(60%_100%_at_50%_0%,rgb(34_195_221/0.08),transparent)]"
          aria-hidden
        />
        <MobileBar />
        <div className="relative mx-auto w-full max-w-[1520px] px-4 py-6 lg:px-8 lg:py-8">{children}</div>
      </main>
    </div>
  )
}

function Sidebar({ config }: { config: AppConfig | null }) {
  return (
    <aside className="relative hidden w-[268px] shrink-0 flex-col overflow-hidden bg-night text-white lg:flex">
      <div
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(120%_50%_at_0%_0%,rgb(15_106_140/0.45),transparent_60%),radial-gradient(100%_40%_at_100%_100%,rgb(34_195_221/0.12),transparent_60%)]"
        aria-hidden
      />
      <div className="relative flex items-center gap-3 px-5 pt-6 pb-7">
        <BrandMark />
        <div className="min-w-0 leading-tight">
          <Wordmark dark />
          <div className="truncate text-[11.5px] text-white/45">{config?.provider_name ?? 'Care console'}</div>
        </div>
      </div>

      <p className="relative px-6 pb-2 text-[10.5px] font-semibold tracking-[0.16em] text-white/30 uppercase">Workspace</p>
      <nav className="relative flex-1 space-y-1 overflow-y-auto px-3">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `group relative flex items-center gap-3 rounded-xl px-3 py-2.5 transition ${
                isActive ? 'bg-white/[0.08] text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]' : 'text-white/55 hover:bg-white/[0.04] hover:text-white'
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span className="absolute top-2.5 bottom-2.5 -left-3 w-1 rounded-r-full bg-cyan shadow-[0_0_12px_rgb(34_195_221/0.8)]" aria-hidden />
                )}
                <item.icon className={`size-[18px] shrink-0 ${isActive ? 'text-cyan' : ''}`} strokeWidth={2} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{item.label}</span>
                  <span className="block truncate text-[11.5px] text-white/40">{item.description}</span>
                </span>
              </>
            )}
          </NavLink>
        ))}

        <a
          href="/call/kamla"
          target="_blank"
          rel="noreferrer"
          className="group relative mt-5 block overflow-hidden rounded-2xl bg-linear-to-br from-primary to-primary-deep p-4 shadow-glow transition hover:brightness-110"
        >
          <span className="absolute -top-8 -right-8 size-24 rounded-full bg-cyan/30 blur-2xl" aria-hidden />
          <span className="relative flex size-9 items-center justify-center rounded-xl bg-white/15 ring-1 ring-white/20">
            <PhoneCall className="size-[18px]" aria-hidden />
          </span>
          <span className="relative mt-3 block text-sm font-semibold">Elder call page</span>
          <span className="relative block text-[11.5px] text-white/65">Demo call as Kamla Sharma ↗</span>
        </a>
      </nav>

      {config && (
        <div className="relative mx-3 mb-3 space-y-1">
          <p className="px-3 pb-1 text-[10.5px] font-semibold tracking-[0.16em] text-white/30 uppercase">Systems</p>
          <StatusRow ok label={config.live_model} hint="Gemini Live on Vertex AI" />
          <StatusRow
            ok={config.ticketing_enabled ?? config.freshdesk_enabled}
            label={config.ticketing_label ?? (config.freshdesk_enabled ? `Freshdesk · ${config.freshdesk_domain}` : 'Freshdesk not configured')}
            hint="CRM / ticketing"
          />
        </div>
      )}

      <div className="relative border-t border-white/[0.07] p-3">
        <div className="flex items-center gap-3 rounded-xl p-2">
          <span className="relative">
            <span className="flex size-9 items-center justify-center rounded-full bg-linear-to-br from-amber-200 to-orange-300 text-xs font-semibold text-amber-900">
              SV
            </span>
            <span className="absolute -right-0.5 -bottom-0.5 size-3 rounded-full bg-teal ring-2 ring-night" aria-hidden />
          </span>
          <div className="min-w-0 flex-1 leading-tight">
            <p className="truncate text-sm font-medium">Sunita Verma</p>
            <p className="truncate text-[11.5px] text-white/45">Care manager · on duty</p>
          </div>
        </div>
      </div>
    </aside>
  )
}

function StatusRow({ ok, label, hint }: { ok: boolean; label: string; hint: string }) {
  return (
    <div title={hint} className="flex items-center gap-2.5 rounded-lg px-3 py-1.5">
      <span className="relative flex size-2 shrink-0" aria-hidden>
        <span className={`size-2 rounded-full ${ok ? 'bg-teal' : 'bg-white/25'}`} />
        {ok && <span className="absolute inset-0 animate-ping rounded-full bg-teal/60" />}
      </span>
      <span className="truncate font-mono text-[11px] text-white/55">{label}</span>
    </div>
  )
}

function MobileBar() {
  return (
    <div className="sticky top-0 z-20 flex items-center gap-3 bg-night px-4 py-3 text-white lg:hidden">
      <BrandMark size="sm" />
      <Wordmark dark />
      <nav className="ml-auto flex gap-1 text-sm">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `rounded-full px-3 py-1.5 ${isActive ? 'bg-white/10 font-medium text-white' : 'text-white/55'}`
            }
          >
            {item.label.replace('Care ', '')}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
