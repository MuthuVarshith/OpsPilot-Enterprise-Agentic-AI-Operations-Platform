export type Severity = 'critical' | 'high' | 'medium' | 'low'
export type IncidentStatus =
  | 'open' | 'investigating' | 'awaiting_approval' | 'remediating' | 'resolved' | 'escalated' | 'closed'
export type WorkflowStatus = 'queued' | 'running' | 'waiting_approval' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type DataMode = 'simulated' | 'live' | 'local'
export type Risk = 'read_only' | 'low_risk' | 'sensitive'

export interface Page<T> { items: T[]; total: number; limit: number; offset: number }

export interface User {
  id: string; email: string; full_name: string; role: 'admin' | 'operator' | 'tester' | 'viewer'
  is_active: boolean; permissions: string[]; last_login_at: string | null
}
export interface Session { access_token: string; expires_in: number; user: User }

export type TicketKind = 'incident' | 'bug'
export interface BugFacts { steps: string | null; expected: string | null; actual: string | null }

export interface Incident {
  kind: TicketKind; project: string | null; bug: BugFacts | null
  id: string; reference: string; title: string; description: string; status: IncidentStatus; severity: Severity | null
  incident_type: string | null; environment: string | null; service: string | null; reporter: string; source: string
  external_ref: string | null; resolution: string | null; created_at: string; updated_at: string; resolved_at: string | null
  workflow_id: string | null; workflow_status: WorkflowStatus | null
}
export interface Comment { id: string; author_label: string; body: string; created_at: string }

export interface WorkflowSummary {
  kind: TicketKind
  id: string; incident_id: string; incident_reference: string; incident_title: string; status: WorkflowStatus
  status_reason: string | null; current_node: string | null; outcome: string | null; llm_provider: string; llm_model: string
  requested_by: string; created_at: string; started_at: string | null; finished_at: string | null; active_seconds: number
}
export interface AgentRun {
  id: string; agent: string; title: string; round: number; status: string; summary: string | null; error: string | null
  mocked: boolean; started_at: string; finished_at: string | null; duration_ms: number | null
}
export interface ToolRun {
  id: string; ref: string; tool: string; agent_execution_id: string | null; arguments: Record<string, unknown>; status: string
  mode: DataMode | null; adapter: string | null; output: Record<string, unknown> | null; error: string | null
  error_code: string | null; attempts: number; started_at: string; duration_ms: number | null; approval_request_id: string | null
}
export interface Evidence {
  ref: string; kind: 'fact' | 'observation'; source_type: string; statement: string; excerpt: string | null
  tool_ref: string; chunk_id: string | null
}
export interface Hypothesis {
  id: string; round: number; rank: number; title: string; explanation: string; confidence: number; model_confidence: number
  confidence_reason: string; status: 'proposed' | 'superseded' | 'confirmed' | 'refuted'; supports: string[]; contradicts: string[]
}
export interface Plan {
  id: string; attempt: number; hypothesis_id: string | null; summary: string; risk_summary: string; expected_impact: string
  prerequisites: string[]; manual_steps: string[]; status: string
  actions: { id: string; tool_name: string; arguments: Record<string, unknown>; risk: Risk; rationale: string }[]
}
export interface Approval {
  id: string; workflow_id: string; incident_id: string; incident_reference: string; incident_title: string; tool_name: string
  arguments: Record<string, unknown>; risk: Risk; rationale: string; requested_by: string; status: string; created_at: string
  expires_at: string; decided_at: string | null; decided_by: string | null; comment: string | null; obstacle: string | null
}
export interface ApprovalListItem extends Approval {
  plan_summary: string; risk_summary: string; expected_impact: string; prerequisites: string[]
}
export interface Measurement {
  service: string; status: string; detail: string; metrics: Record<string, number>; measured_at: string
}
export interface Workflow extends WorkflowSummary {
  triage: {
    summary: string; severity: Severity; severity_reason: string; service: string | null; environment: string | null
    incident_type: string; symptoms: string[]; missing_information: string[]
  } | null
  verification: {
    recovered: boolean; summary: string; remaining_concerns: string[]; checks: number; agent_agrees: boolean
    before: Measurement[]; after: Measurement[]
  } | null
  bug: BugFacts | null; bug_result: BugResult | null
  has_report: boolean; agents: AgentRun[]; tools: ToolRun[]; evidence: Evidence[]; hypotheses: Hypothesis[]; plans: Plan[]
  approvals: Approval[]
  llm: {
    provider: string; model: string; mocked: boolean; is_fallback: boolean; calls: number; input_tokens: number | null
    output_tokens: number | null; average_ms: number; retries: number
  }[]
}
export interface TestCounts { status: string; passed: number; failed: number; skipped: number; duration_ms: number }
export interface Attempt { attempt: number; detail: string; ref: string | null }
/** What one run of a bug ticket has found so far. Parts appear as the steps finish. */
export interface BugResult {
  project?: { name: string; source: 'sample' | 'github'; repository: string | null; branch: string }
  commit?: string; files?: number; test_files?: number; requirements?: string[]
  limits?: Record<string, string | number | boolean | null>
  baseline?: TestCounts & { failing: string[]; collection_errors: { id: string; message: string }[]; ref: string }
  reproduction?: Attempt & {
    verdict: string; attempts: (Attempt & { verdict: string })[]
    test: { path: string; content: string; understanding: string; expected_quote: string | null; quote_found: boolean }
    failure: { id: string; exception: string; message: string; frames: { path: string; line: number; function: string; code: string }[] } | null
  }
  cause?: {
    cause: string; explanation: string; path: string; quote: string; found: boolean; ran: boolean; start: number | null
    lines: { number: number; text: string; blamed: boolean; ran: boolean }[]
  }
  fix?: Attempt & { ok: boolean; gave_up: boolean; risk: string; diff: string; after: TestCounts | null; attempts: (Attempt & { ok: boolean })[] }
  warnings?: string[]
  delivery?: { kind: 'pull_request' | 'patch'; detail: string; url: string | null; number: number | null }
  summary?: string; detail?: string
}
export interface Project {
  id: string; name: string; description: string; source: 'sample' | 'github'; repository: string | null; branch: string
  subdirectory: string | null; opens_pull_requests: boolean
}
export interface SandboxStatus { ready: boolean; detail: string; limits: Record<string, string | number | boolean | null> | null }
export interface SampleTicket { id: string; note: string; title: string; description: string; steps: string; expected: string; actual: string; project_id: string }
export interface WorkflowEvent {
  seq: number; workflow_id: string; type: string; agent: string | null; payload: Record<string, unknown>; created_at: string
}

export interface KnowledgeDocument {
  id: string; filename: string; title: string; category: string; source: string; version: number; page_count: number | null
  chunks: number; created_at: string
}
export interface DocumentDetail extends KnowledgeDocument {
  content: { chunk_id: string; position: number; heading: string | null; page: number | null; text: string }[]
}
export interface SearchHit {
  chunk_id: string; document_id: string; filename: string; title: string; category: string; heading: string | null
  page: number | null; reference: string; passage: string; similarity: number | null; matched_by: string[]
}
export interface IndexStatus {
  configured_model: string; dimension: number; pipeline_version: number; semantic: boolean; chunks: number; ready: boolean
  error: string | null
  generations: { id: string; model: string; dimension: number; pipeline_version: number; status: string; embedded_chunks: number; activated_at: string | null }[]
}

export interface Integration {
  capability: string; label: string; adapter: string
  options: { name: string; label: string; mode: DataMode; missing_settings: string[] }[]
  last_check: { ok: boolean; detail: string; at: string } | null
}
export interface Tool {
  name: string; category: string; description: string; permission: string; risk: Risk; requires_approval: boolean
  allowed_for_you: boolean; timeout_seconds: number; max_attempts: number
}
export interface AuditEvent {
  id: string; created_at: string; actor: string; action: string; outcome: string; resource_type: string
  resource_id: string | null; workflow_id: string | null; correlation_id: string | null; details: Record<string, unknown>
}
export interface ServiceState {
  name: string; kind: string; description: string; owner_team: string; depends_on: string[]; state: string; detail: string
}
export interface Metrics {
  days: number
  incidents: { by_status: Record<string, number>; open_by_severity: Record<string, number>; daily: { day: string; opened: number; resolved: number }[] }
  resolution: { count: number; average_seconds: number | null; median_seconds: number | null }
  workflows: { by_status: Record<string, number>; by_outcome: Record<string, number> }
  approvals: { pending: number; average_wait_seconds: number | null }
  agents: { agent: string; runs: number; average_ms: number | null; max_ms: number | null; failed: number }[]
  tools: { calls: number; failure_rate: number | null; items: { tool: string; calls: number; average_ms: number | null; failed: number; denied: number; retries: number }[] }
  llm: { provider: string; model: string; mocked: boolean; calls: number; average_ms: number | null; input_tokens: number | null; output_tokens: number | null; retries: number; failed: number; fallback_calls: number }[]
}
export interface SystemInfo {
  environment: string; demo_mode: boolean
  llm: {
    notice: string | null; free_models_only: boolean; credentials: { gemini: boolean; nvidia: boolean }
    providers: { provider: string; model: string; mocked: boolean; role: 'primary' | 'fallback'; notes: string; supports_tools: boolean }[]
  }
  embeddings: { backend: string; model: string | null; dimension: number; ready: boolean; error: string | null }
  limits: Record<string, number | boolean>
}
export interface Scenario { id: string; title: string; description: string; service: string; summary: string }
