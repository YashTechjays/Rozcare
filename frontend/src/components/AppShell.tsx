import { ClipboardCheck, HeartPulse, LayoutDashboard, PhoneCall, Sparkles, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { NavLink } from 'react-router'
import type { AppConfig } from '../lib/api.ts'
import { Avatar } from './ui.tsx'

export function BrandMark({ size = 'md' }: { size?: 'md' | 'lg' }) {
  const box = size === 'lg' ? 'size-10 rounded-xl' : 'size-8 rounded-lg'
  return (
    <span
      className={`flex ${box} shrink-0 items-center justify-center bg-linear-to-br from-primary to-primary-deep text-white shadow-sm`}
      aria-hidden
    >
      <HeartPulse className={size === 'lg' ? 'size-5' : 'size-[18px]'} strokeWidth={2.2} />
    </span>
  )
}

type NavItem = { to: string; label: string; description: string; icon: LucideIcon; end?: boolean }

const NAV: NavItem[] = [
  { to: '/', label: 'Care console', description: "Today's check-ins", icon: LayoutDashboard, end: true },
  { to: '/tests', label: 'Test results', description: 'Scripted calls', icon: ClipboardCheck },
]

/** Page frame: white sidebar on the left, the page scrolling on a near-white ground. */
export default function AppShell({ config, children }: { config: AppConfig | null; children: ReactNode }) {
  return (
    <div className="flex h-full w-full overflow-hidden bg-canvas">
      <Sidebar config={config} />
      <main className="scroll-quiet min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
        <MobileBar />
        <div className="mx-auto w-full max-w-[1500px] px-4 py-6 lg:px-8">{children}</div>
      </main>
    </div>
  )
}

function Sidebar({ config }: { config: AppConfig | null }) {
  return (
    <aside className="hidden w-72 shrink-0 flex-col border-r border-line bg-white lg:flex">
      <div className="flex items-center gap-2.5 border-b border-line p-4">
        <BrandMark />
        <div className="leading-tight">
          <div className="text-xl font-semibold tracking-tight text-ink">
            Roz<span className="text-primary">Care</span>
          </div>
          <div className="text-xs text-muted">{config?.provider_name ?? 'Care console'}</div>
        </div>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto p-3">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2.5 transition-colors hover:bg-primary/10 ${
                isActive ? 'bg-primary/15 font-medium text-primary' : 'text-ink'
              }`
            }
          >
            {({ isActive }) => (
              <>
                <item.icon className={`size-5 shrink-0 ${isActive ? 'text-primary' : ''}`} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm">{item.label}</span>
                  <span className="block truncate text-xs font-normal text-muted">{item.description}</span>
                </span>
              </>
            )}
          </NavLink>
        ))}
        <a
          href="/call/kamla"
          target="_blank"
          rel="noreferrer"
          className="flex items-center gap-3 rounded-lg border border-primary/20 bg-primary/5 px-3 py-2.5 text-primary transition-colors hover:bg-primary/10"
        >
          <span className="relative shrink-0">
            <PhoneCall className="size-5" aria-hidden />
            <Sparkles className="absolute -top-1 -right-1 size-3" aria-hidden />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium">Elder call page</span>
            <span className="block truncate text-xs text-muted">Demo: Kamla Sharma</span>
          </span>
        </a>
      </nav>

      {config && (
        <div className="mx-3 mb-2 space-y-1.5">
          <StatusChip ok label={config.live_model} hint="Gemini Live on Vertex AI" />
          <StatusChip
            ok={config.freshdesk_enabled}
            label={config.freshdesk_enabled ? `Freshdesk · ${config.freshdesk_domain}` : 'Freshdesk not configured'}
            hint="Ticketing"
          />
        </div>
      )}

      <div className="border-t border-line p-3">
        <div className="flex items-center gap-3 rounded-lg p-2">
          <Avatar name="Sunita Verma" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-ink">Sunita Verma</p>
            <p className="truncate text-xs text-primary/70">Care manager</p>
          </div>
        </div>
      </div>
    </aside>
  )
}

function StatusChip({ ok, label, hint }: { ok: boolean; label: string; hint: string }) {
  return (
    <div title={hint} className="flex items-center gap-2 rounded-lg border border-line bg-white px-3 py-2">
      <span className="relative flex size-2.5 shrink-0" aria-hidden>
        <span className={`size-2.5 rounded-full ${ok ? 'bg-teal' : 'bg-muted/40'}`} />
        {ok && <span className="absolute inset-0 animate-ping rounded-full bg-teal/50" />}
      </span>
      <span className="truncate text-xs text-muted">{label}</span>
    </div>
  )
}

function MobileBar() {
  return (
    <div className="flex items-center gap-3 border-b border-line bg-white px-4 py-3 lg:hidden">
      <BrandMark />
      <span className="text-lg font-semibold text-ink">
        Roz<span className="text-primary">Care</span>
      </span>
      <nav className="ml-auto flex gap-1 text-sm">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `rounded-md px-2.5 py-1.5 ${isActive ? 'bg-primary/15 font-medium text-primary' : 'text-muted'}`
            }
          >
            {item.label.replace('Care ', '')}
          </NavLink>
        ))}
      </nav>
    </div>
  )
}
