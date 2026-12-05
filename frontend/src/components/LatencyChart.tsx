import { useState } from 'react'
import type { LatencyTurn } from '../lib/api.ts'

const WIDTH = 320
const HEIGHT = 140
const PAD = { top: 14, right: 8, bottom: 20, left: 34 }
const TARGET_MS = 1000

type Props = { turns: LatencyTurn[] }

/** Time to first audio per reply turn, with the 1 s target line. Single series: no legend. */
export default function LatencyChart({ turns }: Props) {
  const [hover, setHover] = useState<LatencyTurn | null>(null)
  const replies = turns.filter((t) => t.source === 'rms' || t.source === 'vad')
  if (replies.length === 0) {
    return <p className="text-sm text-navy/50">No reply turns measured yet.</p>
  }

  const max = Math.max(TARGET_MS * 1.5, ...replies.map((t) => t.ttfa_ms))
  const top = Math.ceil(max / 500) * 500
  const plotW = WIDTH - PAD.left - PAD.right
  const plotH = HEIGHT - PAD.top - PAD.bottom
  const y = (ms: number) => PAD.top + plotH - (ms / top) * plotH
  const slot = plotW / replies.length
  const barW = Math.max(3, Math.min(22, slot - 2)) // 2px surface gap between bars
  const ticks = [0, top / 2, top]

  return (
    <figure className="relative">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="w-full"
        role="img"
        aria-label={`Time to first audio for ${replies.length} reply turns`}
      >
        {ticks.map((ms) => (
          <g key={ms}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(ms)} y2={y(ms)} stroke="#191a42" strokeOpacity={0.08} />
            <text x={PAD.left - 4} y={y(ms) + 3} textAnchor="end" fontSize={9} fill="#191a42" fillOpacity={0.55}>
              {ms >= 1000 ? `${ms / 1000}s` : `${ms}`}
            </text>
          </g>
        ))}
        {replies.map((t, i) => {
          const x = PAD.left + i * slot + (slot - barW) / 2
          const h = Math.max(1, PAD.top + plotH - y(t.ttfa_ms))
          const r = Math.min(4, barW / 2, h)
          const yTop = PAD.top + plotH - h
          // rounded data end at the top, square at the baseline
          const path = `M${x},${PAD.top + plotH} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + barW - r} Q${x + barW},${yTop} ${x + barW},${yTop + r} V${PAD.top + plotH} Z`
          return (
            <g key={t.turn} onMouseEnter={() => setHover(t)} onMouseLeave={() => setHover(null)}>
              <rect x={PAD.left + i * slot} y={PAD.top} width={slot} height={plotH} fill="transparent" />
              <path d={path} fill="#6872ff" fillOpacity={hover && hover.turn !== t.turn ? 0.45 : 1} />
            </g>
          )
        })}
        <line
          x1={PAD.left}
          x2={WIDTH - PAD.right}
          y1={y(TARGET_MS)}
          y2={y(TARGET_MS)}
          stroke="#121212"
          strokeWidth={1}
          strokeDasharray="4 3"
        />
        <text x={WIDTH - PAD.right} y={y(TARGET_MS) - 3} textAnchor="end" fontSize={9} fill="#121212">
          1 s target
        </text>
        <line x1={PAD.left} x2={WIDTH - PAD.right} y1={PAD.top + plotH} y2={PAD.top + plotH} stroke="#191a42" strokeOpacity={0.3} />
        <text x={PAD.left} y={HEIGHT - 6} fontSize={9} fill="#191a42" fillOpacity={0.55}>
          turn {replies[0].turn}
        </text>
        <text x={WIDTH - PAD.right} y={HEIGHT - 6} textAnchor="end" fontSize={9} fill="#191a42" fillOpacity={0.55}>
          turn {replies[replies.length - 1].turn}
        </text>
      </svg>
      {hover && (
        <div className="pointer-events-none absolute top-0 right-0 border border-navy/15 bg-white px-2 py-1 text-xs shadow-sm">
          <div className="font-semibold">Turn {hover.turn}: {hover.ttfa_ms} ms</div>
          <div className="text-navy/60">
            measured from {hover.source === 'vad' ? 'Gemini end-of-speech' : 'last voiced frame'}
          </div>
          {!!hover.tool_calls && (
            <div className="text-navy/60">
              includes {hover.tool_calls} tool call{hover.tool_calls > 1 ? 's' : ''} (save / rules)
            </div>
          )}
        </div>
      )}
    </figure>
  )
}
