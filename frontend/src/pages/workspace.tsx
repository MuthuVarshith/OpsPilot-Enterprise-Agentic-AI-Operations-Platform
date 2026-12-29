import { Radio, WifiOff } from 'lucide-react'
import { useMemo, useState } from 'react'
import Markdown from 'react-markdown'
import { Link, useParams } from 'react-router'
import remarkGfm from 'remark-gfm'
import { Empty, Loaded, MockTag, PageHeader, Panel, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { ApprovalDecision } from '@/features/approval-card'
import { BugView } from '@/features/bugs/bug-result'
import { describeEvent, stepName } from '@/features/investigation/events'
import { EvidenceList, Hypotheses, modes, PlanView, RetrievedDocuments, Verification } from '@/features/investigation/sections'
import { ToolDetail } from '@/features/investigation/tool-detail'
import { Trace } from '@/features/investigation/trace'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useReport, useWorkflow } from '@/hooks/queries'
import { useWorkflowStream, type StreamState } from '@/hooks/use-workflow-stream'
import { cn, duration, formatClock, label, withoutMockPrefix } from '@/lib/utils'
import { api } from '@/services/api'
import type { Workflow, WorkflowEvent } from '@/types/api'

const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

export default function WorkspacePage() {
  const { id = '' } = useParams()
  return <Workspace key={id} id={id} />
}

function Workspace({ id }: { id: string }) {
  const stream = useWorkflowStream(id)
  const query = useWorkflow(id, stream.state === 'live')
  return <Loaded query={query} rows={6}>{(w) => <View workflow={w} events={stream.events} connection={stream.state} />}</Loaded>
}

function Connection({ state }: { state: StreamState }) {
  const live = state === 'live'
  const Icon = live ? Radio : WifiOff
  return (
    <span role="status" className={cn('inline-flex items-center gap-1.5 text-sm', live ? 'text-good' : 'text-muted-foreground')}>
      <Icon className="size-4" aria-hidden />{live ? 'Live' : state === 'connecting' ? 'Connecting' : 'Reconnecting, refreshed every 3 seconds'}
    </span>
  )
}

function ReportButton({ workflow }: { workflow: Workflow }) {
  const [open, setOpen] = useState(false)
  const report = useReport(workflow.id, open)
  const download = () => {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([report.data ?? ''], { type: 'text/markdown' }))
    link.download = `${workflow.incident_reference}-report.md`
    link.click()
    URL.revokeObjectURL(link.href)
  }
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>Read the report</Button>
      <Dialog side open={open} onOpenChange={setOpen} title={`Report on ${workflow.incident_reference}`}>
        <Loaded query={report}>{(text) => (
          <>
            <div><Button size="sm" variant="outline" onClick={download}>Download as Markdown</Button></div>
            <div className="report"><Markdown remarkPlugins={[remarkGfm]}>{text}</Markdown></div>
          </>
        )}</Loaded>
      </Dialog>
    </>
  )
}

function View({ workflow: w, events, connection }: { workflow: Workflow; events: WorkflowEvent[]; connection: StreamState }) {
  const { can } = useAuth()
  const [selected, setSelected] = useState<string | null>(null)
  const [highlight, setHighlight] = useState<string | null>(null)
  const [tab, setTab] = useState('activity')
  const [cancelling, setCancelling] = useState(false)
  const refresh = [['workflow', w.id], ['incidents'], ['workflows'], ['approvals']]
  const cancel = useAction(() => api.post(`/workflows/${w.id}/cancel`), { done: 'Investigation cancelled', refresh, onDone: () => setCancelling(false) })
  const resume = useAction(() => api.post(`/workflows/${w.id}/resume`), { done: 'Investigation resumed', refresh })
  const bug = w.kind === 'bug'
  const mocked = w.llm_provider === 'mock' || w.llm.some((l) => l.mocked)
  const tool = w.tools.find((t) => t.ref === selected)
  const pending = w.approvals.filter((a) => a.status === 'pending')
  const active = ['queued', 'running', 'waiting_approval', 'paused'].includes(w.status)
  const working = w.agents.filter((a) => a.status === 'running').map((a) => a.title)
  const plan = [...w.plans].sort((a, b) => b.attempt - a.attempt)[0]
  const mock = mocked ? <MockTag /> : undefined

  const show = (ref: string) => {
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
    const scroll = (element: Element | null) => element?.scrollIntoView({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' })
    if (ref.startsWith('E')) {
      setHighlight(ref)
      scroll(document.getElementById(`evidence-${ref}`))
    } else {
      setSelected(ref)
      setTab('tools')
      if (!matchMedia('(min-width: 1280px)').matches) requestAnimationFrame(() => scroll(document.getElementById('inspector')))
    }
  }

  return (
    <>
      <PageHeader title={w.incident_title} description={
        <span className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
          <Link className="font-medium text-primary underline underline-offset-2" to={`/incidents/${w.incident_id}`}>{w.incident_reference}</Link>
          <StatusTag status={w.status === 'completed' && w.outcome ? w.outcome : w.status} />
          {modes(w.tools)}{mock}
          <Connection state={connection} />
        </span>
      }>
        {w.has_report && <ReportButton workflow={w} />}
        {can('workflows:run') && ['paused', 'failed'].includes(w.status) && <Button pending={resume.isPending} onClick={() => resume.mutate(undefined)}>Resume</Button>}
        {can('workflows:run') && active && <Button variant="destructive" onClick={() => setCancelling(true)}>Cancel investigation</Button>}
      </PageHeader>
      <Dialog open={cancelling} onOpenChange={setCancelling} title="Cancel this investigation?" description="It stops after the current tool call. Fixes that already ran stay in place.">
        <div className="flex gap-2">
          <Button variant="destructive" pending={cancel.isPending} onClick={() => cancel.mutate(undefined)}>Cancel investigation</Button>
          <Button variant="outline" onClick={() => setCancelling(false)}>Keep it running</Button>
        </div>
      </Dialog>

      {pending.length > 0 && (
        <section aria-label="Approval needed" className="mb-5 border-2 border-warning bg-surface p-4">
          <h2 className="mb-3 text-base text-warning">A person has to approve this fix</h2>
          {bug && plan && <div className="mb-4 text-sm"><p className="max-w-[78ch]">{plan.expected_impact}</p>
            {plan.prerequisites.length > 0 && <ul className="mt-1 list-disc pl-4 text-warning">{plan.prerequisites.map((p) => <li key={p}>{p}</li>)}</ul>}</div>}
          <div className="grid gap-6">{pending.map((a) => <ApprovalDecision key={a.id} approval={a} />)}</div>
        </section>
      )}

      <Panel flush className="mb-5" title={active ? stepName(w.current_node) : 'What happened'}
        description={active ? (working.length ? `Working now: ${working.join(', ')}` : w.status === 'waiting_approval' ? bug ? 'Nothing leaves OpsPilot until someone decides' : 'Nothing runs until someone decides' : w.status_reason ?? undefined)
          : [`${w.agents.length} agent runs and ${w.tools.length} tool calls, ${duration(w.active_seconds * 1000)} of work`, w.status_reason && withoutMockPrefix(w.status_reason)].filter(Boolean).join('. ')}>
        <Trace workflow={w} selected={selected} onSelect={show} />
      </Panel>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_27rem]">
        {bug ? <BugView workflow={w} active={active} mock={mock} onSelect={show} /> : <div className="grid min-w-0 gap-5">
          {w.verification && <Panel title="Result of the fix" action={mock}><Verification result={w.verification} onSelect={show} /></Panel>}
          <Panel title="Possible causes" action={w.hypotheses.length ? mock : undefined}>
            {w.hypotheses.length ? <Hypotheses items={w.hypotheses} onSelect={show} /> : <p className="text-sm text-muted-foreground">{active ? 'Causes appear once the evidence is in.' : 'No cause was found.'}</p>}
          </Panel>
          {plan && <Panel title={w.plans.length > 1 ? `Fix, attempt ${plan.attempt}` : 'Fix'} action={mock}><PlanView plan={plan} /></Panel>}
          <Panel title="Evidence" description={w.evidence.length ? `${count(w.evidence.filter((e) => e.kind === 'fact').length, 'fact')} and ${count(w.evidence.filter((e) => e.kind === 'observation').length, 'observation')}` : undefined}>
            {w.evidence.length ? <EvidenceList items={w.evidence} highlight={highlight} onSelect={show} /> : <p className="text-sm text-muted-foreground">{active ? 'The agents are still collecting evidence.' : 'No evidence was collected.'}</p>}
          </Panel>
          <Panel title="Documents found"><RetrievedDocuments tools={w.tools} evidence={w.evidence} onSelect={show} /></Panel>
        </div>}

        <aside id="inspector" className="min-w-0 border bg-surface xl:sticky xl:top-4 xl:max-h-[calc(100dvh-2rem)] xl:overflow-y-auto">
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="sticky top-0 z-10 bg-surface px-4 pt-1.5">
              <TabsTrigger value="activity">Activity</TabsTrigger>
              <TabsTrigger value="tools">Tool calls ({w.tools.length})</TabsTrigger>
              {!bug && <TabsTrigger value="triage">Triage</TabsTrigger>}
              <TabsTrigger value="run">Run details</TabsTrigger>
            </TabsList>
            <TabsContent value="activity" className="p-4"><Activity events={events} /></TabsContent>
            <TabsContent value="tools" className="p-4">
              {tool ? (
                <div className="grid gap-3"><div><Button size="sm" variant="outline" onClick={() => setSelected(null)}>All tool calls</Button></div><ToolDetail tool={tool} /></div>
              ) : w.tools.length ? (
                <ul className="-mx-2">{w.tools.map((t) => (
                  <li key={t.id}><button type="button" onClick={() => show(t.ref)} className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-sunken">
                    <span className="w-8 shrink-0 font-medium tabular-nums">{t.ref}</span><span className="min-w-0 flex-1 truncate">{label(t.tool)}</span>
                    {t.status === 'succeeded' ? <span className="text-muted-foreground tabular-nums">{duration(t.duration_ms)}</span> : <StatusTag status={t.status} />}
                  </button></li>
                ))}</ul>
              ) : <p className="text-sm text-muted-foreground">No tool has been called yet.</p>}
            </TabsContent>
            <TabsContent value="triage" className="grid gap-3 p-4 text-sm">
              {w.triage ? (
                <>
                  <p>{withoutMockPrefix(w.triage.summary)}</p>
                  <p><span className="font-medium">{label(w.triage.severity)} severity.</span> {withoutMockPrefix(w.triage.severity_reason)}</p>
                  <div><h3>Symptoms</h3><ul className="list-disc pl-4">{w.triage.symptoms.map((s) => <li key={s}>{withoutMockPrefix(s)}</li>)}</ul></div>
                  {w.triage.missing_information.length > 0 && <div><h3>Not in the report</h3><ul className="list-disc pl-4">{w.triage.missing_information.map((s) => <li key={s}>{withoutMockPrefix(s)}</li>)}</ul></div>}
                </>
              ) : <p className="text-muted-foreground">Triage has not finished.</p>}
            </TabsContent>
            <TabsContent value="run" className="grid gap-4 p-4 text-sm">
              <p>Started by {w.requested_by}.</p>
              <div className="grid gap-2"><h3>Language model use</h3>
                {w.llm.length ? w.llm.map((l) => (
                  <p key={l.provider + l.model}>{l.model} ({label(l.provider)}){l.is_fallback && ', used as the fallback'}: {l.calls} calls{l.input_tokens != null && `, ${l.input_tokens.toLocaleString()} tokens in and ${l.output_tokens?.toLocaleString() ?? 0} out`}{l.retries > 0 && `, ${l.retries} retries`}.{l.mocked && ' This is the built-in rule engine, not a language model.'}</p>
                )) : <p className="text-muted-foreground">No calls yet.</p>}</div>
              <div className="grid gap-2"><h3>Agent runs</h3><ul className="grid gap-2.5">{w.agents.map((a) => (
                <li key={a.id}><p className="flex flex-wrap items-center gap-2 font-medium">{a.title}{a.round > 1 && `, round ${a.round}`} <StatusTag status={a.status} /><span className="font-normal text-muted-foreground">{a.duration_ms != null && duration(a.duration_ms)}</span></p>
                  <p className="text-muted-foreground">{a.error ?? (a.summary && withoutMockPrefix(a.summary))}</p></li>
              ))}</ul></div>
            </TabsContent>
          </Tabs>
        </aside>
      </div>
    </>
  )
}

function Activity({ events }: { events: WorkflowEvent[] }) {
  const lines = useMemo(() => events.map((e) => ({ e, text: describeEvent(e) })).filter((l) => l.text).reverse(), [events])
  if (!lines.length) return <Empty title="No activity yet" />
  return (
    <ol className="grid gap-2 text-sm" aria-label="Activity, newest first">
      {lines.map(({ e, text }) => (
        <li key={e.seq} className="grid grid-cols-[5.25rem_minmax(0,1fr)] gap-2">
          <time dateTime={e.created_at} className="text-muted-foreground tabular-nums">{formatClock(e.created_at)}</time>
          <span className={cn('[overflow-wrap:anywhere]', e.type === 'step.started' && 'font-semibold', e.type === 'tool.finished' && 'text-muted-foreground')}>{text}</span>
        </li>
      ))}
    </ol>
  )
}
