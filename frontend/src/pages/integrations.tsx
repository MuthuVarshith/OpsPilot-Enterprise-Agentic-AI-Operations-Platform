import { useState } from 'react'
import { Json, Loaded, ModeTag, PageHeader, Panel, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useIntegrations, useTools } from '@/hooks/queries'
import { ago, label } from '@/lib/utils'
import { api } from '@/services/api'
import type { Integration } from '@/types/api'

export default function IntegrationsPage() {
  const integrations = useIntegrations()
  const tools = useTools()
  return (
    <>
      <PageHeader title="Integrations" description="Where the tools get their data. Each connection uses the simulated lab until you configure a real system." />
      <Panel flush className="mb-5"><Loaded query={integrations}>{({ items }) => <ul>{items.map((i) => <Row key={i.capability} item={i} />)}</ul>}</Loaded></Panel>
      <Panel flush title="Tools the agents can call" description="Agents have no other way to act. There is no shell, SQL or free-form command.">
        <Loaded query={tools}>{({ items }) => (
          <Table>
            <thead><tr><Th className="pl-4">Tool</Th><Th>Category</Th><Th>Effect</Th><Th>Permission needed</Th><Th>For you</Th></tr></thead>
            <tbody>{items.map((t) => (
              <tr key={t.name}><Td className="min-w-72 pl-4"><span className="font-medium">{label(t.name)}</span><p className="text-muted-foreground">{t.description}</p></Td><Td>{label(t.category)}</Td>
                <Td className="whitespace-nowrap">{t.requires_approval ? <span className="text-warning">Changes a service, needs approval</span> : t.risk === 'read_only' ? 'Reads only' : 'Updates records'}</Td>
                <Td className="font-mono text-[0.8125rem] whitespace-nowrap">{t.permission}</Td><Td>{t.allowed_for_you ? 'Allowed' : 'Not allowed'}</Td></tr>
            ))}</tbody>
          </Table>
        )}</Loaded>
      </Panel>
    </>
  )
}

function Row({ item }: { item: Integration }) {
  const { can } = useAuth()
  const [output, setOutput] = useState<unknown>(null)
  const refresh = [['integrations'], ['services'], ['audit']]
  const change = useAction((adapter: string) => api.patch(`/integrations/${item.capability}`, { adapter }), { done: `${item.label} now uses another connection`, refresh })
  const test = useAction(() => api.post<Record<string, unknown>>(`/integrations/${item.capability}/test`), { refresh, onDone: setOutput })
  const current = item.options.find((o) => o.name === item.adapter)
  const unavailable = item.options.filter((o) => o.missing_settings.length > 0)
  return (
    <li className="grid gap-x-6 gap-y-3 border-b px-4 py-4 last:border-b-0 md:grid-cols-[minmax(0,1fr)_16rem_auto] md:items-start">
      <div className="min-w-0">
        <h2 className="flex flex-wrap items-center gap-2 text-base">{item.label} {current && <ModeTag mode={current.mode} />}</h2>
        {item.last_check ? <p className="mt-1 flex flex-wrap items-center gap-2 text-sm"><StatusTag status={item.last_check.ok ? 'success' : 'failed'} /> {item.last_check.detail} <span className="text-muted-foreground">{ago(item.last_check.at)}</span></p>
          : <p className="mt-1 text-sm text-muted-foreground">Not tested yet</p>}
        {unavailable.map((o) => <p key={o.name} className="mt-1 text-sm text-muted-foreground">To use {o.label}, set <span className="font-mono text-[0.8125rem]">{o.missing_settings.join(', ')}</span> on the server.</p>)}
        {output !== null && test.isSuccess && typeof output === 'object' && Object.keys(output).some((k) => !['ok', 'detail', 'at'].includes(k)) && <details className="mt-2 text-sm"><summary>Test result</summary><Json value={output} /></details>}
      </div>
      <Select aria-label={`Connection for ${item.label}`} value={item.adapter} disabled={!can('integrations:write') || change.isPending} onChange={(e) => change.mutate(e.target.value)}>
        {item.options.map((o) => <option key={o.name} value={o.name} disabled={o.missing_settings.length > 0}>{o.label}{o.missing_settings.length > 0 ? ' (not configured)' : ''}</option>)}
      </Select>
      {can('integrations:write') && <Button variant="outline" pending={test.isPending} onClick={() => test.mutate(undefined)}>Test connection</Button>}
    </li>
  )
}
