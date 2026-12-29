import type { Workflow } from '@/types/api'

export interface Mark { id: string; ref: string; tool: string; status: string; left: number }
export interface Bar { id: string; status: string; left: number; width: number; title: string }
export interface Column { key: string; title: string; duration: number; running: boolean; minWidth: number; lanes: Record<string, { bars: Bar[]; marks: Mark[] }> }

export const LANES: [string, string][] = [
  ['workflow', 'Workflow'], ['triage_agent', 'Triage'], ['log_agent', 'Logs'], ['infra_agent', 'Infrastructure'], ['knowledge_agent', 'Knowledge'],
  ['root_cause_agent', 'Root cause'], ['remediation_agent', 'Remediation'], ['reproduction_agent', 'Reproduction'], ['fix_agent', 'Fix'], ['approval', 'Approval'], ['verification_agent', 'Verification'],
]
const STEP_TITLES: Record<string, string> = {
  triage_agent: 'Triage', root_cause_agent: 'Causes', remediation_agent: 'Plan', verification_agent: 'Verify', approval: 'Approval', reproduction_agent: 'Write test', fix_agent: 'Write fix',
}
const SENSITIVE = new Set(['restart_service', 'rollback_deployment', 'update_service_config', 'scale_service', 'open_pull_request'])
const MARK = 13

interface Item { lane: string; id: string; start: number; end: number; status: string; title: string; mark?: { ref: string; tool: string } }

/**
 * Turns saved start and end times into columns, one per step. Work that overlapped shares a column. Inside a column the
 * position is the real time. Columns have different scales, because a tool call takes milliseconds and an approval hours.
 */
export function buildTimeline(workflow: Pick<Workflow, 'agents' | 'tools' | 'approvals'>, clock: number): Column[] {
  // The page's clock ticks once a second, so a record that just arrived can be newer than it.
  const now = Math.max(clock, ...[...workflow.agents.map((a) => a.started_at), ...workflow.tools.map((t) => t.started_at), ...workflow.approvals.map((a) => a.created_at)].map((t) => new Date(t).getTime() + 1))
  const time = (iso: string | null) => (iso ? new Date(iso).getTime() : now)
  const items: Item[] = [
    ...workflow.agents.map((a) => ({ lane: a.agent, id: a.id, start: time(a.started_at), end: time(a.finished_at), status: a.status, title: a.title })),
    ...workflow.approvals.map((a) => ({
      lane: 'approval', id: a.id, start: time(a.created_at), end: a.status === 'pending' ? now : time(a.decided_at ?? a.expires_at), status: a.status, title: 'Waiting for a person',
    })),
  ]
  const owner = new Map(workflow.agents.map((a) => [a.id, a.agent]))
  const calls: Item[] = workflow.tools.map((t) => {
    const start = time(t.started_at)
    return {
      lane: owner.get(t.agent_execution_id ?? '') ?? 'workflow', id: t.id, start, status: t.status, title: t.tool,
      end: t.duration_ms == null ? (t.status === 'running' ? now : start) : start + t.duration_ms, mark: { ref: t.ref, tool: t.tool },
    }
  })
  items.push(...calls.filter((c) => c.lane === 'workflow'))
  items.sort((a, b) => a.start - b.start || a.end - b.end)

  const groups: Item[][] = []
  let end = -Infinity
  for (const item of items) {
    const group = groups.at(-1)
    const alone = (i: Item) => i.lane === 'workflow'
    const joins = group && (item.start < end || (alone(item) && group.every(alone)))
    if (joins) group.push(item)
    else groups.push([item])
    end = joins ? Math.max(end, item.end) : item.end
  }

  let triaged = false
  return groups.map((group) => {
    const start = Math.min(...group.map((i) => i.start))
    const finish = Math.max(...group.map((i) => i.end))
    const span = Math.max(finish - start, 1)
    const inside = calls.filter((c) => c.lane === 'workflow' ? group.includes(c) : group.some((i) => i.lane === c.lane && c.start >= i.start && c.start <= i.end))
    const lanes: Column['lanes'] = {}
    const lane = (name: string) => (lanes[name] ??= { bars: [], marks: [] })
    for (const item of group) {
      if (!item.mark) lane(item.lane).bars.push({ id: item.id, status: item.status, title: item.title, left: (item.start - start) / span, width: (item.end - item.start) / span })
    }
    for (const call of inside) lane(call.lane).marks.push({ id: call.id, status: call.status, ...call.mark!, left: (call.start - start) / span })
    const names = [...new Set(group.map((i) => i.lane))]
    const agents = names.filter((n) => n !== 'workflow')
    const title = agents.length > 1 ? 'Investigate' : agents[0] ? (STEP_TITLES[agents[0]] ?? 'Investigate')
      : group.some((i) => SENSITIVE.has(i.title)) ? 'Apply fix' : group.some((i) => i.title === 'run_tests_in_sandbox') ? 'Run tests' : 'Update'
    const second = agents[0] === 'triage_agent' && triaged
    triaged ||= agents[0] === 'triage_agent'
    const most = Math.max(1, ...Object.values(lanes).map((l) => l.marks.length))
    return { key: group[0]!.id, title: second ? 'Assign' : title, duration: finish - start, running: group.some((i) => i.status === 'running' || i.status === 'pending'), minWidth: Math.max(84, most * MARK + 24), lanes }
  })
}

/** Moves marks that would cover each other apart, keeping their order. */
export function spread(marks: Mark[], width: number): (Mark & { x: number })[] {
  const placed = [...marks].sort((a, b) => a.left - b.left).map((m) => ({ ...m, x: m.left * width }))
  placed.forEach((m, i) => { if (i) m.x = Math.max(m.x, placed[i - 1]!.x + MARK) })
  for (let i = placed.length - 1; i >= 0; i--) {
    const limit = i === placed.length - 1 ? width : placed[i + 1]!.x - MARK
    placed[i]!.x = Math.min(placed[i]!.x, limit)
  }
  return placed
}
