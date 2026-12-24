import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { api } from '@/services/api'
import type { WorkflowEvent } from '@/types/api'

export type StreamState = 'connecting' | 'live' | 'offline'

/**
 * Follows one investigation. The server first replays saved events, then sends new ones. After a dropped connection the
 * replay starts from the last event that arrived, so nothing is missed or shown twice.
 */
export function useWorkflowStream(workflowId: string) {
  const client = useQueryClient()
  const [events, setEvents] = useState<WorkflowEvent[]>([])
  const [state, setState] = useState<StreamState>('connecting')
  const seen = useRef(new Set<number>())

  useEffect(() => {
    let socket: WebSocket | null = null
    let closed = false
    let failures = 0
    let retry: ReturnType<typeof setTimeout> | undefined
    let refetch: ReturnType<typeof setTimeout> | undefined
    seen.current = new Set()
    setEvents([])

    const refresh = () => {
      refetch ??= setTimeout(() => {
        refetch = undefined
        void client.invalidateQueries({ queryKey: ['workflow', workflowId] })
      }, 150)
    }

    const connect = () => {
      if (closed) return
      const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
      socket = new WebSocket(`${scheme}://${location.host}/api/v1/workflows/${workflowId}/stream`)
      socket.onopen = () => {
        const last = Math.max(0, ...seen.current)
        socket?.send(JSON.stringify({ token: api.token, after: Math.max(0, last - 100) }))
      }
      socket.onmessage = (message: MessageEvent<string>) => {
        failures = 0
        setState('live')
        const event = JSON.parse(message.data) as WorkflowEvent
        if (event.type === 'ping' || seen.current.has(event.seq)) return
        seen.current.add(event.seq)
        setEvents((all) => [...all, event].sort((a, b) => a.seq - b.seq))
        refresh()
        if (event.type === 'workflow.status') {
          void client.invalidateQueries({ queryKey: ['incidents'] })
          void client.invalidateQueries({ queryKey: ['approvals'] })
        }
      }
      socket.onclose = async (event) => {
        if (closed) return
        setState('offline')
        failures += 1
        if (event.code === 4401) await api.refresh().catch(() => null)
        retry = setTimeout(connect, Math.min(1000 * 2 ** failures, 20_000))
      }
    }
    connect()
    return () => {
      closed = true
      clearTimeout(retry)
      clearTimeout(refetch)
      socket?.close()
    }
  }, [workflowId, client])

  return { events, state }
}
