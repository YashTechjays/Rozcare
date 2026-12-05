export type Health = { status: string; live_model: string }

export async function getHealth(): Promise<Health> {
  const resp = await fetch('/api/health')
  if (!resp.ok) throw new Error(`health ${resp.status}`)
  return resp.json() as Promise<Health>
}

export function callSocketUrl(callId: string, lang: Lang): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}/ws/call/${encodeURIComponent(callId)}?lang=${lang}`
}

export type Lang = 'hi' | 'en'

export type Speaker = 'user' | 'agent'

export type LatencyEvent = {
  type: 'latency'
  turn: number
  ttfa_ms: number
  source: 'rms' | 'vad' | 'kickoff'
  rms_ms: number | null
  vad_ms: number | null
}

export type CallSummary = {
  turns_measured: number
  ttfa_median_ms: number | null
  ttfa_p90_ms: number | null
  greeting_ttfa_ms: number | null
  barge_ins: number
  audio_in_s: number
  audio_out_s: number
  dropped_frames: number
}

export type ServerEvent =
  | { type: 'ready'; call_id: string }
  | { type: 'interrupted' }
  | { type: 'turn_complete' }
  | { type: 'transcript'; speaker: Speaker; text: string }
  | LatencyEvent
  | { type: 'warning'; message: string }
  | { type: 'error'; message: string }
  | { type: 'closed'; summary: CallSummary }
