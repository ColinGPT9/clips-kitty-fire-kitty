import { useEffect, useRef } from 'react'
import type { StudioEvent } from './types'

const WS_URL = 'ws://127.0.0.1:8765/ws'

/** Subscribe to live backend events; reconnects automatically. */
export function useEvents(onEvent: (event: StudioEvent) => void): void {
  const handler = useRef(onEvent)
  handler.current = onEvent

  useEffect(() => {
    // Clips Kitty Fire Kitty (the hosted page): no socket. The engine's /ws there would
    // broadcast every visitor's jobs, so it is closed and the page polls.
    if (import.meta.env.VITE_HOSTED === '1') return
    let socket: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | null = null
    let closed = false

    const connect = (): void => {
      socket = new WebSocket(WS_URL)
      socket.onmessage = (msg) => {
        try {
          handler.current(JSON.parse(msg.data as string) as StudioEvent)
        } catch {
          /* malformed event: ignore */
        }
      }
      socket.onclose = () => {
        if (!closed) retry = setTimeout(connect, 2000)
      }
    }
    connect()

    return () => {
      closed = true
      if (retry) clearTimeout(retry)
      socket?.close()
    }
  }, [])
}
