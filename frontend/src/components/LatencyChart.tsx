import { useState } from 'react'
import type { LatencyTurn } from '../lib/api.ts'

const WIDTH = 340
const HEIGHT = 168
const PAD = { top: 16, right: 6, bottom: 22, left: 32 }
const TARGET_MS = 1000
const INK = '#0b1220'

type Props = { turns: LatencyTurn[] }

/** Time to first audio per reply turn, with the 1 s target line. Single series: no legend. */
export default function LatencyChart({ turns }: Props) {
  const [hover, setHover] = useState<number | null>(null)
  const replies = turns.filter((t) => t.source === 'rms' || t.source === 'vad')
  if (replies.length === 0) {
    return (
      <div className="flex h-[168px] items-center justify-center rounded-xl bg-subtle/60 text-[13px] text-muted ring-1 ring-black/[0.03] ring-inset">
        No replies measured yet
      </div>
    )
  }

  const max = Math.max(TARGET_MS * 1.5, ...replies.map((t) => t.ttfa_ms))
  const top = Math.ceil(max / 1000) * 1000
  const plotW = WIDTH - PAD.left - PAD.right
  const plotH = HEIGHT - PAD.top - PAD.bottom
  const base = PAD.top + plotH
  const y = (ms: number) => base - (ms / top) * plotH
  const slot = plotW / replies.length
  const barW = Math.max(4, Math.min(20, slot - 2)) // 2px surface gap between bars
  const ticks = Array.from({ length: top / 1000 + 1 }, (_, i) => i * 1000)
  const labelEvery = Math.ceil(replies.length / 8)
  const active = hover == null ? null : replies[hover]

  return (
    <figure className="relative">
      <div className="mb-1 flex items-center justify-end gap-1.5 text-[10.5px] font-medium text-muted">
        <svg width="18" height="2" aria-hidden>
          <line x1="0" x2="18" y1="1" y2="1" stroke={INK} strokeDasharray="4 3" />
        </svg>
        1 s target
      </div>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="w-full overflow-visible"
        role="img"
        aria-label={`Time to first audio for ${replies.length} reply turns`}
        onMouseLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="latency-bar" x1="0" y1="1" x2="0" y2="0">
            <stop offset="0%" stopColor="#0f6a8c" />
            <stop offset="100%" stopColor="#22c3dd" />
          </linearGradient>
        </defs>
        {ticks.map((ms) => (
          <g key={ms}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(ms)} y2={y(ms)} stroke={INK} strokeOpacity={ms === 0 ? 0.25 : 0.07} />
            <text x={PAD.left - 6} y={y(ms) + 3} textAnchor="end" fontSize={9.5} fill={INK} fillOpacity={0.5}>
              {ms === 0 ? '0' : `${ms / 1000}s`}
            </text>
          </g>
        ))}
        {replies.map((t, i) => {
          const x = PAD.left + i * slot + (slot - barW) / 2
          const h = Math.max(1, base - y(t.ttfa_ms))
          const r = Math.min(4, barW / 2, h)
          const yTop = base - h
          // rounded data end at the top, square at the baseline
          const path = `M${x},${base} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + barW - r} Q${x + barW},${yTop} ${x + barW},${yTop + r} V${base} Z`
          return (
            <g key={t.turn} onMouseEnter={() => setHover(i)}>
              <rect x={PAD.left + i * slot} y={PAD.top} width={slot} height={plotH} fill="transparent" />
              <path d={path} fill="url(#latency-bar)" fillOpacity={hover != null && hover !== i ? 0.35 : 1} className="transition-[fill-opacity]" />
              {i % labelEvery === 0 && (
                <text x={x + barW / 2} y={HEIGHT - 6} textAnchor="middle" fontSize={9} fill={INK} fillOpacity={0.45}>
                  {t.turn}
                </text>
              )}
            </g>
          )
        })}
        <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(TARGET_MS)} y2={y(TARGET_MS)} stroke={INK} strokeWidth={1} strokeDasharray="4 3" />
      </svg>
      <figcaption className="mt-1 text-center text-[10.5px] text-muted">turn</figcaption>
      {active && (
        <div
          className="pointer-events-none absolute -top-2 z-10 w-max max-w-52 -translate-x-1/2 -translate-y-full rounded-xl bg-ink/95 px-3 py-2 backdrop-blur text-[11.5px] text-white shadow-lift"
          style={{ left: `${((PAD.left + (hover! + 0.5) * slot) / WIDTH) * 100}%` }}
        >
          <div className="font-semibold tabular-nums">
            Turn {active.turn} · {active.ttfa_ms.toLocaleString()} ms
          </div>
          <div className="text-white/65">from {active.source === 'vad' ? 'Gemini end-of-speech' : 'last voiced frame'}</div>
          {!!active.tool_calls && (
            <div className="text-white/65">
              includes {active.tool_calls} tool call{active.tool_calls > 1 ? 's' : ''} (save / rules)
            </div>
          )}
        </div>
      )}
    </figure>
  )
}
