import { Link, useSearchParams } from 'react-router'
import { Empty, Loaded, PageHeader, Pager, Panel, SeverityTag, StatusTag } from '@/components/common'
import { Input, Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { CreateIncident } from '@/features/incidents/create-incident'
import { useAuth } from '@/hooks/use-auth'
import { useIncidents } from '@/hooks/queries'
import { ago, formatDate, label } from '@/lib/utils'

const STATUSES = ['open', 'investigating', 'awaiting_approval', 'remediating', 'resolved', 'escalated', 'closed']
const LIMIT = 25

export default function IncidentsPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const get = (name: string) => params.get(name) ?? ''
  const set = (name: string, value: string) => setParams((old) => {
    const next = new URLSearchParams(old)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'offset') next.delete('offset')
    return next
  }, { replace: name !== 'offset' })
  const filtered = ['q', 'status', 'severity'].some((n) => get(n))
  const query = useIncidents({ kind: 'incident', q: get('q'), status: get('status'), severity: get('severity'), limit: LIMIT, offset: Number(get('offset')) || 0 })

  return (
    <>
      <PageHeader title="Incidents" description="Everything reported by people, demo scenarios and connected ticketing.">{can('incidents:write') && <CreateIncident />}</PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <Input type="search" aria-label="Search incidents" placeholder="Search title, text or reference" className="max-w-xs" value={get('q')} onChange={(e) => set('q', e.target.value)} />
        <Select aria-label="Status" className="w-auto" value={get('status')} onChange={(e) => set('status', e.target.value)}><option value="">Any status</option>{STATUSES.map((s) => <option key={s} value={s}>{label(s)}</option>)}</Select>
        <Select aria-label="Severity" className="w-auto" value={get('severity')} onChange={(e) => set('severity', e.target.value)}><option value="">Any severity</option>{['critical', 'high', 'medium', 'low'].map((s) => <option key={s} value={s}>{label(s)}</option>)}</Select>
      </div>
      <Panel flush>
        <Loaded query={query} rows={6}>{(page) => page.items.length ? (
          <>
            <Table>
              <thead><tr><Th className="pl-4">Incident</Th><Th>Severity</Th><Th>Status</Th><Th>Service</Th><Th>Type</Th><Th>Reported</Th><Th>Investigation</Th></tr></thead>
              <tbody>{page.items.map((i) => (
                <tr key={i.id} className="hover:bg-sunken">
                  <Td className="min-w-64 pl-4"><Link to={`/incidents/${i.id}`} className="font-medium underline-offset-2 hover:underline">{i.title}</Link><div className="text-muted-foreground">{i.reference}</div></Td>
                  <Td><SeverityTag severity={i.severity} /></Td><Td><StatusTag status={i.status} /></Td><Td className="whitespace-nowrap">{i.service ?? 'Not set'}</Td><Td className="whitespace-nowrap">{i.incident_type ? label(i.incident_type) : 'Not set'}</Td>
                  <Td className="whitespace-nowrap"><time dateTime={i.created_at} title={formatDate(i.created_at)}>{ago(i.created_at)}</time></Td>
                  <Td>{i.workflow_id ? <Link className="whitespace-nowrap text-primary underline underline-offset-2" to={`/investigations/${i.workflow_id}`}>Open</Link> : <span className="whitespace-nowrap text-muted-foreground">Not started</span>}</Td>
                </tr>
              ))}</tbody>
            </Table>
            <Pager page={page} onOffset={(o) => set('offset', o ? String(o) : '')} />
          </>
        ) : filtered ? <Empty title="No incident matches these filters" /> : <Empty title="No incidents yet">Report one here, or start a demo scenario from the <Link className="underline" to="/">overview</Link>.</Empty>}</Loaded>
      </Panel>
    </>
  )
}
