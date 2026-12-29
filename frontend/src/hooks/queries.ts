import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api, errorText, query } from '@/services/api'
import type {
  ApprovalListItem, AuditEvent, Comment, DocumentDetail, Incident, IndexStatus, Integration, KnowledgeDocument, Metrics, Page, Project, SampleTicket, SandboxStatus,
  Scenario, SearchHit, ServiceState, SystemInfo, Tool, User, Workflow, WorkflowSummary,
} from '@/types/api'

type Params = Record<string, string | number | string[] | null | undefined>
const LIVE = 5000

export const useIncidents = (params: Params) =>
  useQuery({ queryKey: ['incidents', params], queryFn: () => api.get<Page<Incident>>(`/incidents${query(params)}`), placeholderData: keepPreviousData, refetchInterval: LIVE })
export const useIncident = (id: string) =>
  useQuery({ queryKey: ['incidents', id], queryFn: () => api.get<Incident>(`/incidents/${id}`), refetchInterval: LIVE })
export const useComments = (id: string) =>
  useQuery({ queryKey: ['incidents', id, 'comments'], queryFn: () => api.get<Comment[]>(`/incidents/${id}/comments`), refetchInterval: LIVE })
export const useWorkflows = (params: Params) =>
  useQuery({ queryKey: ['workflows', params], queryFn: () => api.get<Page<WorkflowSummary>>(`/workflows${query(params)}`), placeholderData: keepPreviousData, refetchInterval: LIVE })
/** Refetched on every live event. The interval only matters while the live connection is down. */
export const useWorkflow = (id: string, live: boolean) =>
  useQuery({ queryKey: ['workflow', id], queryFn: () => api.get<Workflow>(`/workflows/${id}`), refetchInterval: live ? 30_000 : 3000 })
export const useReport = (id: string, enabled: boolean) =>
  useQuery({ queryKey: ['workflow', id, 'report'], queryFn: () => api.get<string>(`/workflows/${id}/report`), enabled })
export const useApprovals = (params: Params) =>
  useQuery({ queryKey: ['approvals', params], queryFn: () => api.get<Page<ApprovalListItem>>(`/approvals${query(params)}`), placeholderData: keepPreviousData, refetchInterval: LIVE })
export const useServices = () =>
  useQuery({ queryKey: ['services'], queryFn: () => api.get<{ items: ServiceState[]; mode: string }>('/services'), refetchInterval: 10_000 })
export const useMetrics = (days: number) =>
  useQuery({ queryKey: ['metrics', days], queryFn: () => api.get<Metrics>(`/metrics/overview?days=${days}`), refetchInterval: 15_000, placeholderData: keepPreviousData })
export const useSystem = () => useQuery({ queryKey: ['system'], queryFn: () => api.get<SystemInfo>('/system'), staleTime: 60_000 })
export const useScenarios = (enabled: boolean) =>
  useQuery({ queryKey: ['scenarios'], queryFn: () => api.get<{ items: Scenario[] }>('/demo/scenarios'), enabled })
export const useProjects = () => useQuery({ queryKey: ['projects'], queryFn: () => api.get<{ items: Project[] }>('/projects') })
export const useSandbox = () => useQuery({ queryKey: ['sandbox'], queryFn: () => api.get<SandboxStatus>('/sandbox'), refetchInterval: 15_000 })
export const useSampleTickets = (enabled: boolean) =>
  useQuery({ queryKey: ['sample-tickets'], queryFn: () => api.get<{ items: SampleTicket[] }>('/bugs/samples'), enabled })
export const useDocuments = (category: string) =>
  useQuery({ queryKey: ['documents', category], queryFn: () => api.get<Page<KnowledgeDocument>>(`/knowledge/documents${query({ category, limit: 100 })}`) })
export const useDocument = (id: string | null) =>
  useQuery({ queryKey: ['documents', 'one', id], queryFn: () => api.get<DocumentDetail>(`/knowledge/documents/${id}`), enabled: id !== null })
export const useKnowledgeSearch = (q: string, category: string) =>
  useQuery({ queryKey: ['knowledge-search', q, category], queryFn: () => api.get<{ items: SearchHit[] }>(`/knowledge/search${query({ q, category })}`), enabled: q.length >= 2 })
export const useIndexStatus = () =>
  useQuery({ queryKey: ['index'], queryFn: () => api.get<IndexStatus>('/knowledge/index'), refetchInterval: (s) => (s.state.data?.ready ? 60_000 : 3000) })
export const useIntegrations = () => useQuery({ queryKey: ['integrations'], queryFn: () => api.get<{ items: Integration[] }>('/integrations') })
export const useTools = () => useQuery({ queryKey: ['tools'], queryFn: () => api.get<{ items: Tool[] }>('/tools') })
export const useAudit = (params: Params) =>
  useQuery({ queryKey: ['audit', params], queryFn: () => api.get<Page<AuditEvent>>(`/audit-logs${query(params)}`), placeholderData: keepPreviousData })
export const useUsers = (enabled: boolean) => useQuery({ queryKey: ['users'], queryFn: () => api.get<User[]>('/users'), enabled })

/** A change that reports its result and refreshes what it touched. */
export function useAction<V, R = unknown>(run: (value: V) => Promise<R>, options: { done?: string; refresh: QueryKey[]; onDone?: (result: R) => void }) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: run,
    onSuccess: (result) => {
      if (options.done) toast.success(options.done)
      options.onDone?.(result)
    },
    onError: (error) => toast.error(errorText(error)),
    onSettled: () => Promise.all(options.refresh.map((queryKey) => client.invalidateQueries({ queryKey }))),
  })
}
