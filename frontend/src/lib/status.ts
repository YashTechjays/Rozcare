import type { ElderStatus } from './api.ts'

export type Tone = 'neutral' | 'amber' | 'teal' | 'primary' | 'red'

/** How each elder status looks: label, badge tone, dot colour and avatar ring. */
export const STATUS: Record<ElderStatus, { label: string; tone: Tone; dot: string; ring: string }> = {
  scheduled: { label: 'Scheduled', tone: 'neutral', dot: 'bg-faint', ring: 'ring-line' },
  in_call: { label: 'In call', tone: 'primary', dot: 'bg-primary animate-pulse', ring: 'ring-primary' },
  done: { label: 'Done', tone: 'teal', dot: 'bg-teal', ring: 'ring-teal' },
  alert: { label: 'Alert', tone: 'amber', dot: 'bg-amber', ring: 'ring-amber' },
  no_answer: { label: 'No answer', tone: 'neutral', dot: 'bg-muted', ring: 'ring-line' },
}
