import { Link, useSearchParams } from 'react-router'
import { Empty, Loaded, PageHeader, Pager, Panel, StatusTag } from '@/components/common'
import { Input } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { Projects } from '@/features/bugs/projects'
import { ReportBug } from '@/features/bugs/report-bug'
import { useAuth } from '@/hooks/use-auth'
import { useIncidents, useProjects, useSampleTickets, useSandbox } from '@/hooks/queries'
import { ago, formatDate } from '@/lib/utils'

const LIMIT = 25

export default function BugsPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const offset = Number(params.get('offset')) || 0
  const write = can('incidents:write')
  const query = useIncidents({ kind: 'bug', q, limit: LIMIT, offset })
  const projects = useProjects()
  const samples = useSampleTickets(write).data?.items ?? []
  const sandbox = useSandbox().data
  return (
    <>
      <PageHeader title="Bug tickets" description="OpsPilot runs the code to reproduce a tester's bug, finds the lines that cause it and tests a fix. An engineer decides what happens with it.">
        {write && <ReportBug projects={projects.data?.items ?? []} samples={samples} />}
      </PageHeader>
      {sandbox && !sandbox.ready && <p role="status" className="mb-4 bg-warning-soft px-4 py-3 text-sm"><span className="font-medium text-warning">The sandbox is not ready.</span> {sandbox.detail}. Tickets can be written, but their code cannot run until this is fixed.</p>}
      <Input type="search" aria-label="Search bug tickets" placeholder="Search title, text or reference" className="mb-4 max-w-xs" value={q} onChange={(e) => setParams(e.target.value ? { q: e.target.value } : {}, { replace: true })} />
      <Panel flush className="mb-5">
        <Loaded query={query} rows={5}>{(page) => page.items.length ? (
          <>
            <Table>
              <thead><tr><Th className="pl-4">Bug</Th><Th>Project</Th><Th>Status</Th><Th>Reported by</Th><Th>Reported</Th><Th>Result</Th></tr></thead>
              <tbody>{page.items.map((i) => (
                <tr key={i.id} className="hover:bg-sunken">
                  <Td className="min-w-64 pl-4"><Link to={`/incidents/${i.id}`} className="font-medium underline-offset-2 hover:underline">{i.title}</Link><div className="text-muted-foreground">{i.reference}</div></Td>
                  <Td className="whitespace-nowrap">{i.project}</Td><Td><StatusTag status={i.status} /></Td><Td className="whitespace-nowrap">{i.reporter}</Td>
                  <Td className="whitespace-nowrap"><time dateTime={i.created_at} title={formatDate(i.created_at)}>{ago(i.created_at)}</time></Td>
                  <Td>{i.workflow_id ? <Link className="whitespace-nowrap text-primary underline underline-offset-2" to={`/investigations/${i.workflow_id}`}>Open</Link> : <span className="whitespace-nowrap text-muted-foreground">Not started</span>}</Td>
                </tr>
              ))}</tbody>
            </Table>
            <Pager page={page} onOffset={(o) => setParams({ ...(q && { q }), ...(o && { offset: String(o) }) })} />
          </>
        ) : q ? <Empty title="No bug ticket matches" /> : <Empty title="No bug tickets yet">{write ? 'Report one, or fill in one of the examples in the form.' : 'Testers report them here.'}</Empty>}</Loaded>
      </Panel>
      <Loaded query={projects}>{(p) => <Projects items={p.items} />}</Loaded>
    </>
  )
}
