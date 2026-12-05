/**
 * Browser-side call log: every control message and server event goes to the devtools console
 * under the "[RozCare]" prefix (filter on it). Audio is counted, not printed.
 */

const PREFIX = '[RozCare]'

export type CallLog = {
  info: (what: string, data?: unknown) => void
  error: (what: string, data?: unknown) => void
  sent: (message: unknown) => void
  received: (event: { type: string }) => void
  audioIn: (bytes: number) => void
  audioOut: (bytes: number) => void
  totals: () => { mic_bytes: number; mic_frames: number; agent_bytes: number; agent_chunks: number }
}

export function createCallLog(): CallLog {
  const started = performance.now()
  const totals = { mic_bytes: 0, mic_frames: 0, agent_bytes: 0, agent_chunks: 0 }
  const stamp = () => `+${((performance.now() - started) / 1000).toFixed(2)}s`
  return {
    info: (what, data) => console.info(PREFIX, stamp(), what, ...(data === undefined ? [] : [data])),
    error: (what, data) => console.error(PREFIX, stamp(), what, ...(data === undefined ? [] : [data])),
    sent: (message) => console.info(PREFIX, stamp(), '→ server', message),
    received: (event) => {
      const log = event.type === 'error' ? console.error : console.info
      log(PREFIX, stamp(), `← ${event.type}`, event)
    },
    audioIn: (bytes) => {
      totals.mic_bytes += bytes
      totals.mic_frames += 1
    },
    audioOut: (bytes) => {
      totals.agent_bytes += bytes
      totals.agent_chunks += 1
    },
    totals: () => ({ ...totals }),
  }
}
