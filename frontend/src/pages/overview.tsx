import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Empty, Loaded, MockTag, ModeTag, PageHeader, Panel, SeverityTag, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useIncidents, useMetrics, useScenarios, useServices, useSystem } from '@/hooks/queries'
import { ago, duration, label, percent } from '@/lib/utils'
import { api } from '@/services/api'
import type { Metrics } from '@/types/api'

const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })

export default function OverviewPage() {
  const { can } = useAuth()
  const [days, setDays] = useState(7)
  const metrics = useMetrics(days)
  const system = useSystem().data
  return (
    <>
      <PageHeader title="Operations overview" />
      <div className="grid gap-5">
        <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <OpenIncidents />
          <Services />
        </div>
        {system?.demo_mode && can('workflows:run') && <Scenarios />}
        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg">How it has been going</h2>
          <Select aria-label="Period" className="w-auto" value={days} onChange={(e) => setDays(Number(e.target.value))}><option value={1}>Last day</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option></Select>
        </div>
        <Loaded query={metrics} rows={6}>{(m) => <History metrics={m} />}</Loaded>
      </div>
    </>
  )
}

function OpenIncidents() {
  const query = useIncidents({ kind: 'incident', status: ['open', 'investigating', 'awaiting_approval', 'remediating', 'escalated'], limit: 8 })
  return (
    <Panel flush title={query.data ? `${query.data.total} open ${query.data.total === 1 ? 'incident' : 'incidents'}` : 'Open incidents'} action={<Link className="text-sm text-primary underline underline-offset-2" to="/incidents">All incidents</Link>}>
      <Loaded query={query}>{(page) => page.items.length ? (
        <ul>{page.items.map((i) => (
          <li key={i.id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 border-t px-4 py-2.5 sm:grid-cols-[minmax(0,1fr)_6rem_10.5rem]">
            <div className="min-w-0"><Link className="block truncate font-medium underline-offset-2 hover:underline" to={i.workflow_id ? `/investigations/${i.workflow_id}` : `/incidents/${i.id}`}>{i.title}</Link>
              <p className="text-sm text-muted-foreground">{i.reference}, reported {ago(i.created_at)}</p></div>
            <span className="hidden sm:block"><SeverityTag severity={i.severity} /></span><StatusTag status={i.status} />
          </li>
        ))}</ul>
      ) : <Empty title="No open incidents">New reports show up here within a few seconds.</Empty>}</Loaded>
    </Panel>
  )
}

function Services() {
  const query = useServices()
  return (
    <Panel flush title="Services" action={query.data && <ModeTag mode={query.data.mode} />}>
      <Loaded query={query}>{({ items }) => (
        <ul>{items.map((s) => (
          <li key={s.name} className="flex items-center gap-3 border-t px-4 py-2">
            <div className="min-w-0 flex-1"><p className="text-sm font-medium">{s.name}</p>{s.state !== 'healthy' && <p className="text-sm text-muted-foreground">{s.detail}</p>}</div>
            <StatusTag status={s.state} />
          </li>
        ))}</ul>
      )}</Loaded>
    </Panel>
  )
}

function Scenarios() {
  const navigate = useNavigate()
  const query = useScenarios(true)
  const refresh = [['incidents'], ['services'], ['workflows']]
  const start = useAction((id: string) => api.post<{ workflow_id: string }>(`/demo/scenarios/${id}/start?investigate=true`), { refresh, onDone: (r) => void navigate(`/investigations/${r.workflow_id}`) })
  const reset = useAction(() => api.post('/demo/reset'), { done: 'Demo lab reset. All services are healthy.', refresh })
  return (
    <Panel flush title="Demo scenarios" description="Breaks a service in the simulated lab, reports the incident and starts the agents."
      action={<Button size="sm" variant="outline" pending={reset.isPending} onClick={() => reset.mutate(undefined)}>Reset the lab</Button>}>
      <Loaded query={query}>{({ items }) => (
        <ul className="grid border-t md:grid-cols-3 md:divide-x">{items.map((s) => (
          <li key={s.id} className="flex flex-col items-start gap-3 border-b px-4 py-4 md:border-b-0">
            <div className="flex-1"><h3>{s.title}</h3><p className="mt-1 text-sm text-muted-foreground">{s.summary}</p></div>
            <Button size="sm" pending={start.isPending && start.variables === s.id} disabled={start.isPending} onClick={() => start.mutate(s.id)} aria-label={`Start scenario: ${s.title}`}>Start scenario</Button>
          </li>
        ))}</ul>
      )}</Loaded>
    </Panel>
  )
}

const tooltip = {
  contentStyle: { background: 'var(--surface)', border: '1px solid var(--border)', color: 'var(--foreground)' }, itemStyle: { color: 'var(--foreground)' }, cursor: { fill: 'var(--foreground)', fillOpacity: 0.06 },
}
const tick = { fill: 'var(--muted-foreground)', fontSize: 12 }

function History({ metrics: m }: { metrics: Metrics }) {
  const [asTable, setAsTable] = useState(false)
  const outcomes = Object.entries(m.workflows.by_outcome)
  return (
    <div className="grid gap-5">
      <dl className="grid grid-cols-2 border bg-surface lg:grid-cols-4">
        {([
          ['Incidents resolved', String(m.resolution.count), m.resolution.median_seconds != null ? `Half took less than ${duration(m.resolution.median_seconds * 1000)}` : 'None in this period'],
          ['Investigations finished', String(m.workflows.by_status.completed ?? 0), outcomes.length ? outcomes.map(([k, v]) => `${v} ${label(k).toLowerCase()}`).join(', ') : 'None in this period'],
          ['Average wait for approval', duration(m.approvals.average_wait_seconds == null ? null : m.approvals.average_wait_seconds * 1000), `${m.approvals.pending} waiting now`],
          ['Tool calls that failed', m.tools.failure_rate == null ? 'No data' : percent(m.tools.failure_rate), `${m.tools.calls} calls`],
        ] as const).map(([name, value, note]) => (
          <div key={name} className="border-border/70 px-4 py-3.5 not-first:border-l max-lg:nth-[3]:border-l-0 max-lg:nth-[n+3]:border-t">
            <dt className="text-sm text-muted-foreground">{name}</dt><dd className="text-xl font-semibold">{value}</dd><dd className="text-sm text-muted-foreground">{note}</dd>
          </div>
        ))}
      </dl>
      <div className="grid items-start gap-5 xl:grid-cols-2">
        <Panel title="Incidents per day" action={<Button size="sm" variant="outline" onClick={() => setAsTable(!asTable)}>{asTable ? 'Show chart' : 'Show table'}</Button>}>
          {asTable ? (
            <Table><thead><tr><Th className="pl-0">Day</Th><Th className="text-right">Opened</Th><Th className="text-right">Resolved</Th></tr></thead>
              <tbody>{m.incidents.daily.map((d) => <tr key={d.day}><Td className="pl-0">{day(d.day)}</Td><Td className="text-right">{d.opened}</Td><Td className="text-right">{d.resolved}</Td></tr>)}</tbody></Table>
          ) : (
            <>
              <p className="mb-2 flex gap-4 text-sm"><span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-[2px] bg-[var(--chart-2)]" />Opened</span><span className="inline-flex items-center gap-1.5"><span className="size-2.5 rounded-[2px] bg-[var(--chart-1)]" />Resolved</span></p>
              <div className="h-56"><ResponsiveContainer>
                <BarChart data={m.incidents.daily} barGap={2} margin={{ top: 4, right: 0, left: 0, bottom: 0 }} accessibilityLayer>
                  <CartesianGrid stroke="var(--border)" vertical={false} /><XAxis dataKey="day" tickFormatter={day} tick={tick} stroke="var(--border)" tickLine={false} minTickGap={16} />
                  <YAxis allowDecimals={false} width={28} tick={tick} axisLine={false} tickLine={false} /><Tooltip {...tooltip} labelFormatter={(d) => day(String(d))} />
                  <Bar name="Opened" dataKey="opened" fill="var(--chart-2)" maxBarSize={18} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  <Bar name="Resolved" dataKey="resolved" fill="var(--chart-1)" maxBarSize={18} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer></div>
            </>
          )}
        </Panel>
        <Panel flush title="Agents">
          {m.agents.length ? <Table><thead><tr><Th className="pl-4">Agent</Th><Th className="text-right">Runs</Th><Th className="text-right">Average</Th><Th className="text-right">Longest</Th><Th className="pr-4 text-right">Failed</Th></tr></thead>
            <tbody>{m.agents.map((a) => <tr key={a.agent}><Td className="pl-4">{label(a.agent)}</Td><Td className="text-right tabular-nums">{a.runs}</Td><Td className="text-right whitespace-nowrap tabular-nums">{duration(a.average_ms)}</Td><Td className="text-right whitespace-nowrap tabular-nums">{duration(a.max_ms)}</Td><Td className="pr-4 text-right tabular-nums">{a.failed}</Td></tr>)}</tbody></Table>
            : <Empty title="No agent ran in this period" />}
        </Panel>
        <Panel flush title="Tools">
          {m.tools.items.length ? <div className="max-h-80 overflow-y-auto"><Table><thead><tr><Th className="pl-4">Tool</Th><Th className="text-right">Calls</Th><Th className="text-right">Average</Th><Th className="text-right">Failed</Th><Th className="pr-4 text-right">Refused</Th></tr></thead>
            <tbody>{m.tools.items.map((t) => <tr key={t.tool}><Td className="pl-4">{label(t.tool)}</Td><Td className="text-right tabular-nums">{t.calls}</Td><Td className="text-right whitespace-nowrap tabular-nums">{duration(t.average_ms)}</Td><Td className="text-right tabular-nums">{t.failed}</Td><Td className="pr-4 text-right tabular-nums">{t.denied}</Td></tr>)}</tbody></Table></div>
            : <Empty title="No tool was called in this period" />}
        </Panel>
        <Panel flush title="Language model">
          {m.llm.length ? <Table><thead><tr><Th className="pl-4">Model</Th><Th className="text-right">Calls</Th><Th className="text-right">Average</Th><Th className="text-right">Tokens</Th><Th className="pr-4 text-right">Failed</Th></tr></thead>
            <tbody>{m.llm.map((l) => <tr key={l.provider + l.model}><Td className="pl-4">{l.model} {l.mocked && <MockTag />}</Td><Td className="text-right tabular-nums">{l.calls}</Td><Td className="text-right whitespace-nowrap tabular-nums">{duration(l.average_ms)}</Td><Td className="text-right tabular-nums">{l.input_tokens == null ? 'None' : (l.input_tokens + (l.output_tokens ?? 0)).toLocaleString()}</Td><Td className="pr-4 text-right tabular-nums">{l.failed}</Td></tr>)}</tbody></Table>
            : <Empty title="No model was called in this period" />}
        </Panel>
      </div>
    </div>
  )
}
