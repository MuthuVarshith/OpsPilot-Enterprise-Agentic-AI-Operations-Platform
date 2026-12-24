import { Fragment, useState } from 'react'
import { Link } from 'react-router'
import { Empty, Json, Loaded, PageHeader, Pager, Panel, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Input, Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { useAudit } from '@/hooks/queries'

const time = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium' })

export default function AuditPage() {
  const [filter, setFilter] = useState({ action: '', actor: '', outcome: '' })
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<string | null>(null)
  const query = useAudit({ ...filter, limit: 50, offset })
  const set = (name: keyof typeof filter) => (e: { target: { value: string } }) => { setFilter({ ...filter, [name]: e.target.value }); setOffset(0) }
  return (
    <>
      <PageHeader title="Audit log" description="Who did what, and whether it was allowed. Entries cannot be changed or deleted, not even by an administrator." />
      <div className="mb-4 flex flex-wrap gap-3">
        <Input type="search" aria-label="Action" placeholder="Action, such as approval" className="max-w-56" value={filter.action} onChange={set('action')} />
        <Input type="search" aria-label="Person or agent" placeholder="Person or agent" className="max-w-56" value={filter.actor} onChange={set('actor')} />
        <Select aria-label="Outcome" className="w-auto" value={filter.outcome} onChange={set('outcome')}><option value="">Any outcome</option><option value="success">Success</option><option value="denied">Denied</option><option value="failure">Failure</option></Select>
      </div>
      <Panel flush><Loaded query={query} rows={8}>{(page) => page.items.length ? (
        <>
          <Table>
            <thead><tr><Th className="pl-4">Time</Th><Th>Who</Th><Th>Action</Th><Th>Outcome</Th><Th>Investigation</Th><Th><span className="sr-only">Details</span></Th></tr></thead>
            <tbody>{page.items.map((e) => (
              <Fragment key={e.id}>
                <tr><Td className="pl-4 whitespace-nowrap tabular-nums">{time.format(new Date(e.created_at))}</Td><Td className="min-w-60 [overflow-wrap:anywhere]">{e.actor}</Td><Td className="font-mono text-[0.8125rem] whitespace-nowrap">{e.action}</Td><Td><StatusTag status={e.outcome} /></Td>
                  <Td>{e.workflow_id ? <Link className="underline underline-offset-2" to={`/investigations/${e.workflow_id}`}>Open</Link> : 'None'}</Td>
                  <Td className="py-1.5"><Button size="sm" variant="ghost" aria-expanded={open === e.id} onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? 'Hide' : 'Details'}</Button></Td></tr>
                {open === e.id && <tr><Td colSpan={6} className="bg-sunken pl-4"><Json value={{ resource: `${e.resource_type} ${e.resource_id ?? ''}`.trim(), ...e.details, correlation_id: e.correlation_id }} /></Td></tr>}
              </Fragment>
            ))}</tbody>
          </Table>
          <Pager page={page} onOffset={setOffset} />
        </>
      ) : <Empty title="No entry matches these filters" />}</Loaded></Panel>
    </>
  )
}
