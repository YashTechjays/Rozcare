import { useEffect, useRef } from 'react'

export type ConsoleEvent = {
  id: number
  type: string
  at: string
  call_id?: string
  [key: string]: unknown
}

/** Subscribe to the backend's Server-Sent Events. EventSource reconnects by itself. */
export function useConsoleEvents(onEvent: (event: ConsoleEvent) => void): void {
  const handler = useRef(onEvent)
  useEffect(() => {
    handler.current = onEvent
  })

  useEffect(() => {
    const source = new EventSource('/api/events')
    source.onmessage = (msg: MessageEvent<string>) => {
      handler.current(JSON.parse(msg.data) as ConsoleEvent)
    }
    return () => source.close()
  }, [])
}
