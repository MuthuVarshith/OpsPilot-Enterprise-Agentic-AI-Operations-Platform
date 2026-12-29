import { useState } from 'react'
import { Link } from 'react-router'
import { Empty, Loaded, PageHeader, Pager, Panel, StatusTag } from '@/components/common'
import { Table, Td, Th } from '@/components/ui/table'
import { ApprovalDecision } from '@/features/approval-card'
import { useApprovals } from '@/hooks/queries'
import { argumentsText, formatDate, label, withoutMockPrefix } from '@/lib/utils'

export default function ApprovalsPage() {
  const [offset, setOffset] = useState(0)
  const pending = useApprovals({ status: 'pending', limit: 50 })
  const decided = useApprovals({ status: ['approved', 'consumed', 'rejected', 'expired', 'cancelled'], limit: 20, offset })
  return (
    <>
      <PageHeader title="Approvals" description="Changes to running services and fixes for bug tickets wait here. The person who started an investigation cannot approve its fixes." />
      <Panel flush className="mb-5" title="Waiting for a decision">
        <Loaded query={pending}>{(page) => page.items.length ? (
          <ul>{page.items.map((a) => (
            <li key={a.id} className="grid gap-x-10 gap-y-5 border-t px-4 py-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div className="grid content-start gap-3 text-sm">
                <p><Link className="font-medium text-primary underline underline-offset-2" to={`/investigations/${a.workflow_id}`}>{a.incident_reference} {a.incident_title}</Link></p>
                <p>{withoutMockPrefix(a.plan_summary)}</p>
                <div><h3>Expected result</h3><p>{withoutMockPrefix(a.expected_impact)}</p></div>
                <div><h3>Risk</h3><p>{withoutMockPrefix(a.risk_summary)}</p></div>
                {a.prerequisites.length > 0 && <div><h3>Before running it</h3><ul className="list-disc pl-4">{a.prerequisites.map((p) => <li key={p}>{withoutMockPrefix(p)}</li>)}</ul></div>}
              </div>
              <ApprovalDecision approval={a} />
            </li>
          ))}</ul>
        ) : <Empty title="Nothing is waiting">When an investigation wants to change a running service or hand over a code fix, the request appears here.</Empty>}</Loaded>
      </Panel>
      <Panel flush title="Decided">
        <Loaded query={decided}>{(page) => page.items.length ? (
          <>
            <Table>
              <thead><tr><Th className="pl-4">Action</Th><Th>Ticket</Th><Th>Decision</Th><Th>By</Th><Th>Decided</Th><Th>Comment</Th></tr></thead>
              <tbody>{page.items.map((a) => (
                <tr key={a.id}><Td className="min-w-56 pl-4"><span className="font-medium">{label(a.tool_name)}</span><div className="text-muted-foreground">{argumentsText(a.arguments)}</div></Td>
                  <Td><Link className="whitespace-nowrap underline underline-offset-2" to={`/investigations/${a.workflow_id}`}>{a.incident_reference}</Link></Td><Td><StatusTag status={a.status} /></Td>
                  <Td className="whitespace-nowrap">{a.decided_by ?? 'Nobody'}</Td><Td className="whitespace-nowrap">{a.decided_at ? formatDate(a.decided_at) : 'Not decided'}</Td><Td className="min-w-40">{a.comment ?? 'None'}</Td></tr>
              ))}</tbody>
            </Table>
            <Pager page={page} onOffset={setOffset} />
          </>
        ) : <Empty title="No decisions yet" />}</Loaded>
      </Panel>
    </>
  )
}
