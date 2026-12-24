import { describe, expect, it } from 'vitest'
import { buildTimeline, spread } from './timeline'
import type { AgentRun, Approval, ToolRun } from '@/types/api'

const at = (ms: number) => new Date(1_700_000_000_000 + ms).toISOString()
const agent = (id: string, name: string, from: number, to: number | null) => ({ id, agent: name, title: name, started_at: at(from), finished_at: to === null ? null : at(to), status: to === null ? 'running' : 'succeeded' }) as AgentRun
const tool = (ref: string, from: number, owner: string | null, name = 'search_logs') => ({ id: ref, ref, tool: name, agent_execution_id: owner, started_at: at(from), duration_ms: 5, status: 'succeeded' }) as ToolRun
const now = 1_700_000_000_000 + 10_000

describe('buildTimeline', () => {
  it('puts agents that worked at the same time in one column', () => {
    const columns = buildTimeline({ agents: [agent('a', 'triage_agent', 0, 10), agent('b', 'log_agent', 20, 60), agent('c', 'infra_agent', 25, 80)], tools: [], approvals: [] }, now)
    expect(columns.map((c) => c.title)).toEqual(['Triage', 'Investigate'])
    expect(columns[1]!.duration).toBe(60)
    expect(columns[1]!.lanes.infra_agent!.bars[0]!.left).toBeCloseTo(5 / 60)
  })
  it('puts tool calls in the lane of their agent, at the time they ran', () => {
    const [column] = buildTimeline({ agents: [agent('b', 'log_agent', 0, 100)], tools: [tool('T1', 50, 'b')], approvals: [] }, now)
    expect(column!.lanes.log_agent!.marks).toMatchObject([{ ref: 'T1', left: 0.5 }])
    expect(column!.lanes.workflow).toBeUndefined()
  })
  it('names the column that changes a service', () => {
    const [column] = buildTimeline({ agents: [], tools: [tool('T9', 0, null, 'rollback_deployment')], approvals: [] }, now)
    expect(column!.title).toBe('Apply fix')
  })
  it('never shows a negative time when a record is newer than the page clock', () => {
    const approvals = [{ id: 'p', status: 'pending', created_at: at(5000), decided_at: null, expires_at: at(99_000) }] as Approval[]
    const columns = buildTimeline({ agents: [], tools: [tool('T1', 5040, null, 'change_incident_status')], approvals }, now - 5500)
    expect(columns).toHaveLength(1)
    expect(columns[0]!.duration).toBeGreaterThanOrEqual(0)
  })
  it('counts a pending approval up to now', () => {
    const approvals = [{ id: 'p', status: 'pending', created_at: at(4000), decided_at: null, expires_at: at(99_000) }] as Approval[]
    const [column] = buildTimeline({ agents: [], tools: [], approvals }, now)
    expect(column).toMatchObject({ title: 'Approval', running: true, duration: 6000 })
  })
})

it('keeps marks apart, in order and inside the column', () => {
  const marks = [0.98, 0.99, 1].map((left, i) => ({ id: String(i), ref: `T${i}`, tool: 'x', status: 'succeeded', left }))
  const x = spread(marks, 100).map((m) => m.x)
  expect(x[2]).toBeLessThanOrEqual(100)
  expect(x[1]! - x[0]!).toBeGreaterThanOrEqual(13)
  expect(x[2]! - x[1]!).toBeGreaterThanOrEqual(13)
})
