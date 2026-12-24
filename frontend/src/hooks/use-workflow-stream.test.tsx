import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useWorkflowStream } from './use-workflow-stream'

class FakeSocket {
  static all: FakeSocket[] = []
  sent: string[] = []
  onopen?: () => void
  onmessage?: (e: { data: string }) => void
  onclose?: (e: { code: number }) => void
  constructor(readonly url: string) { FakeSocket.all.push(this) }
  send(text: string) { this.sent.push(text) }
  close() {}
  event(seq: number, type = 'step.started') { this.onmessage?.({ data: JSON.stringify({ seq, type, payload: {}, created_at: '' }) }) }
}
beforeEach(() => { vi.useFakeTimers(); FakeSocket.all = []; vi.stubGlobal('WebSocket', FakeSocket) })
afterEach(() => void vi.useRealTimers())

it('continues after a dropped connection without repeating events', async () => {
  const client = new QueryClient()
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const { result } = renderHook(() => useWorkflowStream('w1'), { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> })
  const first = FakeSocket.all[0]!
  act(() => { first.onopen?.(); first.event(201); first.event(202); first.event(202) })
  expect(result.current.state).toBe('live')
  expect(result.current.events.map((e) => e.seq)).toEqual([201, 202])
  act(() => void vi.advanceTimersByTime(200))
  expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: ['workflow', 'w1'] })

  await act(async () => { first.onclose?.({ code: 1006 }); await vi.advanceTimersByTimeAsync(2500) })
  expect(result.current.state).toBe('offline')
  const second = FakeSocket.all[1]!
  act(() => { second.onopen?.(); second.event(202); second.event(203) })
  expect(JSON.parse(second.sent[0]!)).toMatchObject({ after: 102 })
  expect(result.current.events.map((e) => e.seq)).toEqual([201, 202, 203])
})
