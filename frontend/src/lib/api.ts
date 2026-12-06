import { setTicketProvider } from './format.ts'
// REST + WebSocket helpers and the shapes the backend returns.

export type Lang = 'hi' | 'en'
export type Speaker = 'user' | 'agent'

export type Health = { status: string; live_model: string }

export type AppConfig = {
  live_model: string
  provider_name: string
  freshdesk_enabled: boolean
  freshdesk_domain: string | null
  ticketing_provider?: string
  ticketing_enabled?: boolean
  ticketing_label?: string
  store_backend: string
  cost_rates: Record<string, number>
}

export type ElderStatus = 'scheduled' | 'in_call' | 'done' | 'alert' | 'no_answer'

export type ElderSummary = {
  id: string
  name: string
  age: number
  city: string
  language: Lang
  call_window: string
  status: ElderStatus
  last_call_id: string | null
}

export type Elder = {
  id: string
  name: string
  age: number
  city: string
  language: Lang
}

export type FamilyMember = { name: string; relation: string; city: string }

/** What the family and care team write about a person; the agent reads it before every call. */
export type ElderProfile = {
  about: string
  personality: string[]
  likes: string[]
  routines: string[]
  talk_tips: string[]
  worries: string[]
  family: FamilyMember[]
}

export type ElderFull = Elder & {
  call_window: string
  profile?: ElderProfile
  care_plan: { medicines: { name: string; dose: string; times: string[] }[]; conditions: string[]; notes: string }
}

/** What the calls learned: symptom pattern, mood line, dose adherence and remembered notes. */
export type ElderHistory = {
  symptoms: { symptom: string; count: number; dates: string[] }[]
  mood: { date: string; score: number; word: string }[]
  adherence: Record<string, Record<string, 'taken' | 'missed'>>
  notes: { kind: string; text: string; date: string }[]
  days: number
}

export type CallQuality = {
  turns_measured: number
  ttfa_median_ms: number | null
  ttfa_p90_ms: number | null
  greeting_ttfa_ms: number | null
  barge_ins: number
  audio_in_s: number
  audio_out_s: number
  dropped_frames: number
}

export type LatencyTurn = {
  turn: number
  ttfa_ms: number
  source: 'rms' | 'vad' | 'kickoff' | 'update' | 'overlap'
  rms_ms: number | null
  vad_ms: number | null
  tool_calls?: number
}

export type CallListItem = {
  id: string
  elder_id: string
  elder_name: string
  channel: string
  status: string
  started_at: string
  ended_at: string | null
  quality: CallQuality | null
  cost_inr: number | null
}

export type Visit = {
  id: string
  call_id: string
  alert_id: string | null
  kind: string
  proposed_time: string
  state: 'pending_approval' | 'approved' | 'rejected'
  approved_by: string | null
  sync_status?: string
}

export type Alert = {
  id: string
  elder_id: string
  elder_name?: string
  call_id: string
  level: 'amber' | 'red'
  rule_id: string
  reason: string
  callback_by: string
  state: 'open' | 'approved' | 'rejected' | 'closed'
  freshdesk_ticket_id: number | string | null // ticket / Case id (field name predates Salesforce)
  ticket_number?: string | number | null
  ticket_url: string | null
  sync_status: string
  sync_error?: string | null
  created_at: string
  visits?: Visit[]
}

export type TimelineItem = {
  at: string
  kind: 'turn' | 'care_log' | 'rules' | 'alert' | 'visit' | 'notification'
  text: string
  speaker?: Speaker
  id?: string
  level?: string
  state?: string
  undone?: boolean
  ticket_id?: number | string | null
  ticket_number?: string | number | null
  ticket_provider?: string
  ticket_url?: string | null
  sync_status?: string
}

export type CallDetail = {
  call: {
    id: string
    elder_id: string
    status: string
    started_at: string
    ended_at: string | null
    summary: string | null
    quality: CallQuality | null
    latency_turns: LatencyTurn[]
    cost_inr: number | null
  }
  elder: { id: string; name: string; city: string }
  live: boolean
  alerts: Alert[]
  visits: Visit[]
  timeline: TimelineItem[]
  /** Download URLs of the call's debug files (absent when tracing is off). */
  trace?: { trace?: string; caller?: string; agent?: string }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!resp.ok) {
    const detail = await resp.text()
    throw new Error(`${resp.status} ${detail}`)
  }
  return resp.json() as Promise<T>
}

export const getHealth = () => request<Health>('/api/health')
export const getConfig = () =>
  request<AppConfig>('/api/config').then((c) => {
    setTicketProvider(c.ticketing_provider)
    return c
  })
export const getElders = () => request<ElderSummary[]>('/api/elders')
export const getElder = (id: string) => request<Elder>(`/api/elders/${encodeURIComponent(id)}`)
export const getElderFull = (id: string) => request<ElderFull>(`/api/elders/${encodeURIComponent(id)}`)
export const getElderHistory = (id: string) =>
  request<ElderHistory>(`/api/elders/${encodeURIComponent(id)}/history`)
export const putProfile = (id: string, profile: ElderProfile) =>
  request<ElderProfile>(`/api/elders/${encodeURIComponent(id)}/profile`, {
    method: 'PUT',
    body: JSON.stringify(profile),
  })
export const getCalls = () => request<CallListItem[]>('/api/calls')
export const getCall = (id: string) => request<CallDetail>(`/api/calls/${encodeURIComponent(id)}`)
export const getAlerts = () => request<Alert[]>('/api/alerts')

export const createCall = (elderId: string, language: Lang) =>
  request<{ id: string; language: Lang }>('/api/calls', {
    method: 'POST',
    body: JSON.stringify({ elder_id: elderId, language }),
  })

export const decideVisit = (id: string, decision: 'approve' | 'reject') =>
  request<Visit>(`/api/visits/${id}/decision`, {
    method: 'POST',
    body: JSON.stringify({ decision }),
  })

export const decideAlert = (id: string, decision: 'approve' | 'reject') =>
  request<Alert>(`/api/alerts/${id}/decision`, {
    method: 'POST',
    body: JSON.stringify({ decision }),
  })

export const retryAlertSync = (id: string) =>
  request<Alert>(`/api/alerts/${id}/retry-sync`, { method: 'POST' })

export function callSocketUrl(callId: string, lang: Lang): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}/ws/call/${encodeURIComponent(callId)}?lang=${lang}`
}

export type LatencyEvent = { type: 'latency' } & LatencyTurn

export type ServerEvent =
  | { type: 'ready'; call_id: string }
  | { type: 'interrupted' }
  | { type: 'flush' }
  | { type: 'turn_complete' }
  | { type: 'transcript'; speaker: Speaker; text: string }
  | LatencyEvent
  | { type: 'tool'; name: string; status: string | undefined }
  | { type: 'agent_hangup' }
  | { type: 'warning'; message: string }
  | { type: 'error'; message: string }
  | { type: 'closed'; summary: CallQuality }

export type CallSummary = CallQuality

export type TestRun = {
  id: string
  call_id: string | null
  checks: Record<string, boolean | null>
  notes: string
  updated_at: string
}

export type TestCase = {
  id: string
  language: Lang
  language_name: string
  condition: 'quiet' | 'tv'
  condition_name: string
  scenario: string
  title: string
  elder_id: string
  script: string
  expect: string
  checks: string[]
  run: TestRun | null
  auto: {
    ttfa_median_ms: number | null
    ttfa_p90_ms: number | null
    barge_ins: number | null
    alerts: string[]
    ticket_created: boolean
    doses_logged: string[]
  } | null
}

export const getTests = () => request<TestCase[]>('/api/tests')

export const saveTest = (id: string, run: Omit<TestRun, 'id' | 'updated_at'>) =>
  request<TestRun>(`/api/tests/${id}`, { method: 'PUT', body: JSON.stringify(run) })
