import { label, percent, withoutMockPrefix } from '@/lib/utils'
import type { WorkflowEvent } from '@/types/api'

const STEPS: Record<string, string> = {
  intake: 'Reading the incident', triage: 'Triage', plan: 'Planning the investigation', log_agent: 'Checking logs', infra_agent: 'Checking infrastructure',
  knowledge_agent: 'Searching the knowledge base', aggregate: 'Collecting the evidence', root_cause: 'Ranking possible causes', remediation: 'Planning a fix',
  approval: 'Asking for approval', baseline: 'Measuring before the fix', execute: 'Applying the fix', verify: 'Checking the result',
  load_code: 'Loading the code', existing_tests: 'Running the existing tests', write_test: 'Writing a test from the ticket', reproduce: 'Trying to reproduce the bug',
  propose_fix: 'Finding the cause and a fix', check_fix: 'Running all tests with the fix', request_approval: 'Preparing the approval', deliver: 'Handing over the fix', finish: 'Updating the ticket',
  incident_update: 'Updating the incident', report: 'Writing the report',
}
export const stepName = (step: string | null) => (step ? (STEPS[step] ?? label(step)) : 'Not started')

/** One line for the activity list, or null for events that say nothing on their own. */
export function describeEvent({ type, payload: p, agent }: WorkflowEvent): string | null {
  const text = (value: unknown) => withoutMockPrefix(String(value ?? ''))
  switch (type) {
    case 'workflow.status': return `Investigation is now ${label(String(p.status)).toLowerCase()}${p.reason ? `. ${text(p.reason)}` : ''}`
    case 'step.started': return stepName(String(p.step))
    case 'agent.started': return `${text(p.title)} started`
    case 'agent.note': return text(p.text)
    case 'agent.finished': return p.error ? `${label(agent)} failed: ${text(p.error)}` : text(p.summary) || `${label(agent)} finished`
    case 'tool.finished': return `${text(p.ref)} ${label(String(p.tool))}: ${p.error ? text(p.error) : label(String(p.status)).toLowerCase()}`
    case 'evidence.collected': return `${text(p.total)} findings kept: ${text(p.facts)} facts, ${text(p.observations)} observations`
    case 'evidence.rejected': return `Findings dropped because the tool results do not back them up${Array.isArray(p.items) ? `: ${p.items.length}` : ''}`
    case 'hypotheses.ranked': {
      const top = (p.hypotheses as { title: string; confidence: number }[] | undefined)?.[0]
      return top ? `Most likely cause: ${text(top.title)} (${percent(top.confidence)})` : 'No likely cause found'
    }
    case 'plan.proposed': return `Fix proposed: ${text((p.plan as { summary?: string } | undefined)?.summary)}`
    case 'plan.refused': return `Part of the plan was refused by the safety rules: ${text((p.problems as string[] | undefined)?.join('. '))}`
    case 'approval.decided': return `${text(p.by) || 'Nobody'} ${p.approved ? 'approved' : 'did not approve'} the fix`
    case 'verification.check': return `Health check${p.check ? ` ${text(p.check)}` : ''}: ${((p.after ?? []) as { service: string; status: string }[]).map((m) => `${m.service} ${m.status}`).join(', ')}`
    case 'verification.finished': return p.recovered ? 'The service recovered' : 'The service did not recover'
    case 'report.ready': return 'The report is ready'
    default: return null
  }
}
