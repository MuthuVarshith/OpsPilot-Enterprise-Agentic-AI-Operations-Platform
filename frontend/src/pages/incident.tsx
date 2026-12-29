import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { Empty, Facts, Loaded, PageHeader, Panel, SeverityTag, StatusTag } from '@/components/common'
import { BugFactsView } from '@/features/bugs/bug-result'
import { Button } from '@/components/ui/button'
import { Field, Select, Textarea } from '@/components/ui/form'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useComments, useIncident, useWorkflows } from '@/hooks/queries'
import { ago, duration, formatDate, label, withoutMockPrefix } from '@/lib/utils'
import { api } from '@/services/api'
import type { Incident } from '@/types/api'

export default function IncidentPage() {
  const { id = '' } = useParams()
  return <Loaded query={useIncident(id)} rows={6}>{(incident) => <Detail incident={incident} />}</Loaded>
}

function Detail({ incident: i }: { incident: Incident }) {
  const { can } = useAuth()
  const navigate = useNavigate()
  const runs = useWorkflows({ incident_id: i.id, limit: 20 })
  const comments = useComments(i.id)
  const [text, setText] = useState('')
  const refresh = [['incidents'], ['workflows']]
  const start = useAction(() => api.post<{ workflow_id: string }>(`/incidents/${i.id}/investigate`), { refresh, onDone: (r) => void navigate(`/investigations/${r.workflow_id}`) })
  const update = useAction((body: Partial<Incident>) => api.patch(`/incidents/${i.id}`, body), { done: 'Incident updated', refresh })
  const comment = useAction(() => api.post(`/incidents/${i.id}/comments`, { body: text.trim() }), { done: 'Comment added', refresh, onDone: () => setText('') })
  const busy = !!i.workflow_status && ['queued', 'running', 'waiting_approval', 'paused'].includes(i.workflow_status)

  return (
    <>
      <PageHeader title={i.title} description={<span className="flex flex-wrap items-center gap-3"><span className="font-medium">{i.reference}</span><StatusTag status={i.status} /><SeverityTag severity={i.severity} /></span>}>
        {i.workflow_id && <Button asChild variant={busy ? 'default' : 'outline'}><Link to={`/investigations/${i.workflow_id}`}>Open the investigation</Link></Button>}
        {can('workflows:run') && !busy && <Button pending={start.isPending} onClick={() => start.mutate(undefined)}>{i.kind === 'bug' ? (i.workflow_id ? 'Try again' : 'Reproduce this bug') : i.workflow_id ? 'Investigate again' : 'Start investigation'}</Button>}
      </PageHeader>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="grid gap-5">
          <Panel title="Description"><p className="max-w-[78ch] whitespace-pre-wrap">{i.description}</p></Panel>
          {i.bug && <Panel title="What the tester did"><BugFactsView facts={i.bug} /></Panel>}
          {i.resolution && <Panel title="Resolution"><p className="edge-outcome max-w-[78ch] pl-3.5 whitespace-pre-wrap">{withoutMockPrefix(i.resolution)}</p></Panel>}
          <Panel title="Comments">
            <Loaded query={comments}>{(items) => (
              <div className="grid gap-4">
                {!items.length && <p className="text-sm text-muted-foreground">No comments yet.</p>}
                <ul className="grid gap-4">{items.map((c) => (
                  <li key={c.id}><p className="text-sm"><span className="font-medium">{c.author_label}</span> <time className="text-muted-foreground" dateTime={c.created_at} title={formatDate(c.created_at)}>{ago(c.created_at)}</time></p>
                    <p className="max-w-[78ch] text-sm [overflow-wrap:anywhere] whitespace-pre-wrap">{c.body}</p></li>
                ))}</ul>
                {can('incidents:write') && (
                  <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) comment.mutate(undefined) }}>
                    <Field label="Add a comment">{(p) => <Textarea {...p} value={text} maxLength={20000} onChange={(e) => setText(e.target.value)} />}</Field>
                    <div><Button type="submit" variant="outline" disabled={!text.trim()} pending={comment.isPending}>Add comment</Button></div>
                  </form>
                )}
              </div>
            )}</Loaded>
          </Panel>
        </div>
        <div className="grid gap-5">
          <Panel title="Details">
            <Facts className="grid-cols-2 lg:grid-cols-1" items={[
              ...(i.kind === 'bug' ? [['Project', i.project]] : [['Service', i.service], ['Environment', i.environment], ['Type', i.incident_type && label(i.incident_type)]]) as [string, string | null][], ['Reported by', i.reporter], ['Reported', formatDate(i.created_at)],
              ...(i.resolved_at ? [['Resolved', formatDate(i.resolved_at)], ['Time to resolve', duration(new Date(i.resolved_at).getTime() - new Date(i.created_at).getTime())]] as [string, string][] : []),
              ...(i.external_ref ? [['External ticket', i.external_ref]] as [string, string][] : []),
            ]} />
            {can('incidents:write') && !busy && (
              <Field label="Change status" className="mt-4">{(p) => (
                <Select {...p} value={i.status} disabled={update.isPending} onChange={(e) => update.mutate({ status: e.target.value as Incident['status'] })}>
                  {[...new Set([i.status, 'open', 'resolved', 'escalated', 'closed'])].map((s) => <option key={s} value={s}>{label(s)}</option>)}
                </Select>
              )}</Field>
            )}
          </Panel>
          <Panel title="Investigations">
            <Loaded query={runs}>{(page) => page.items.length ? (
              <ul className="grid gap-3 text-sm">{page.items.map((w) => (
                <li key={w.id}><Link className="font-medium underline-offset-2 hover:underline" to={`/investigations/${w.id}`}>{formatDate(w.created_at)}</Link>
                  <p className="mt-0.5"><StatusTag status={w.status === 'completed' && w.outcome ? w.outcome : w.status} /></p></li>
              ))}</ul>
            ) : <Empty title="Not investigated yet" />}</Loaded>
          </Panel>
        </div>
      </div>
    </>
  )
}
