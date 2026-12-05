import { ClipboardCheck, HeartPulse, LayoutDashboard } from 'lucide-react'
import { NavLink } from 'react-router'
import type { AppConfig } from '../lib/api.ts'
import { Avatar } from './ui.tsx'

export function BrandMark({ size = 'md' }: { size?: 'md' | 'lg' }) {
  const box = size === 'lg' ? 'size-10' : 'size-8'
  return (
    <span
      className={`flex ${box} items-center justify-center rounded-[3px] bg-linear-to-br from-indigo to-[#8f96ff] text-white shadow-md shadow-indigo/40`}
      aria-hidden
    >
      <HeartPulse className={size === 'lg' ? 'size-5' : 'size-[18px]'} strokeWidth={2.4} />
    </span>
  )
}

const tab = ({ isActive }: { isActive: boolean }) =>
  `inline-flex h-8 items-center gap-1.5 rounded-full px-3.5 text-[13px] font-medium transition ${
    isActive ? 'bg-white/12 text-white ring-1 ring-white/15 ring-inset' : 'text-white/60 hover:text-white'
  }`

export default function AppHeader({ config }: { config: AppConfig | null }) {
  return (
    <header className="sticky top-0 z-20 border-b border-white/5 bg-navy bg-[radial-gradient(1200px_200px_at_15%_-40%,rgb(104_114_255/0.35),transparent)] text-white">
      <div className="mx-auto flex h-16 max-w-[1680px] items-center gap-6 px-6">
        <div className="flex items-center gap-3">
          <BrandMark />
          <div className="leading-tight">
            <div className="text-[15px] font-semibold tracking-tight">RozCare</div>
            <div className="text-[11px] text-white/50">{config?.provider_name ?? 'Care console'}</div>
          </div>
        </div>

        <nav className="ml-4 flex items-center gap-1">
          <NavLink to="/" end className={tab}>
            <LayoutDashboard className="size-3.5" aria-hidden /> Console
          </NavLink>
          <NavLink to="/tests" className={tab}>
            <ClipboardCheck className="size-3.5" aria-hidden /> Test results
          </NavLink>
        </nav>

        <div className="ml-auto flex items-center gap-2.5">
          {config && (
            <>
              <SystemChip ok label={config.live_model} hint="Gemini Live on Vertex AI" />
              <SystemChip
                ok={config.freshdesk_enabled}
                label={config.freshdesk_enabled ? `Freshdesk · ${config.freshdesk_domain}` : 'Freshdesk off'}
                hint="Ticketing"
              />
            </>
          )}
          <span className="mx-1 h-6 w-px bg-white/10" aria-hidden />
          <div className="flex items-center gap-2.5">
            <Avatar name="Sunita Verma" size="sm" />
            <div className="hidden leading-tight xl:block">
              <div className="text-[12.5px] font-medium">Sunita Verma</div>
              <div className="text-[11px] text-white/50">Care manager</div>
            </div>
          </div>
        </div>
      </div>
    </header>
  )
}

function SystemChip({ ok, label, hint }: { ok: boolean; label: string; hint: string }) {
  return (
    <span
      title={hint}
      className="hidden items-center gap-1.5 rounded-full bg-white/[0.06] px-3 py-1 text-[11.5px] text-white/75 ring-1 ring-white/10 ring-inset md:inline-flex"
    >
      <span className={`size-1.5 rounded-full ${ok ? 'bg-teal shadow-[0_0_8px] shadow-teal' : 'bg-white/30'}`} aria-hidden />
      {label}
    </span>
  )
}
