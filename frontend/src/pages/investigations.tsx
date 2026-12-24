import { useState } from 'react'
import { Link } from 'react-router'
import { Empty, Loaded, MockTag, PageHeader, Pager, Panel, StatusTag } from '@/components/common'
import { Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { stepName } from '@/features/investigation/events'
import { useWorkflows } from '@/hooks/queries'
import { ago, duration, formatDate, label } from '@/lib/utils'

export default function InvestigationsPage() {
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useWorkflows({ status, limit: 25, offset })
  return (
    <>
      <PageHeader title="Investigations" description="Each run of the agents, with every tool call and decision it made." />
      <div className="mb-4"><Select aria-label="Status" className="w-auto" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0) }}>
        <option value="">Any status</option>{['queued', 'running', 'waiting_approval', 'paused', 'completed', 'failed', 'cancelled'].map((s) => <option key={s} value={s}>{label(s)}</option>)}
      </Select></div>
      <Panel flush><Loaded query={query}>{(page) => page.items.length ? (
        <>
          <Table>
            <thead><tr><Th className="pl-4">Incident</Th><Th>Status</Th><Th>Step</Th><Th>Working time</Th><Th>Model</Th><Th>Started</Th></tr></thead>
            <tbody>{page.items.map((w) => (
              <tr key={w.id} className="hover:bg-sunken">
                <Td className="min-w-64 pl-4"><Link className="font-medium underline-offset-2 hover:underline" to={`/investigations/${w.id}`}>{w.incident_title}</Link><div className="text-muted-foreground">{w.incident_reference}, started by {w.requested_by}</div></Td>
                <Td><StatusTag status={w.status === 'completed' && w.outcome ? w.outcome : w.status} /></Td><Td>{w.finished_at ? 'Finished' : stepName(w.current_node)}</Td>
                <Td className="whitespace-nowrap tabular-nums">{duration(w.active_seconds * 1000)}</Td><Td className="whitespace-nowrap">{w.llm_provider === 'mock' ? <MockTag /> : w.llm_model}</Td>
                <Td className="whitespace-nowrap"><time dateTime={w.created_at} title={formatDate(w.created_at)}>{ago(w.created_at)}</time></Td>
              </tr>
            ))}</tbody>
          </Table>
          <Pager page={page} onOffset={setOffset} />
        </>
      ) : <Empty title={status ? 'No investigation has this status' : 'No investigations yet'}>{!status && <>Open an <Link className="underline" to="/incidents">incident</Link> and start one.</>}</Empty>}</Loaded></Panel>
    </>
  )
}
