import { useState, type FormEvent } from 'react'
import { Facts, Json, Loaded, MockTag, PageHeader, Panel } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, Input, Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useSystem, useUsers } from '@/hooks/queries'
import { ago, label } from '@/lib/utils'
import { api } from '@/services/api'

const LIMITS: Record<string, string> = {
  agent_max_steps: 'Tool rounds per agent', max_investigation_rounds: 'Investigation rounds', max_remediation_attempts: 'Fix attempts', node_timeout_seconds: 'Seconds per step',
  workflow_timeout_seconds: 'Seconds per investigation', approval_ttl_minutes: 'Minutes until an approval expires', approval_require_separation: 'Someone else must approve',
}

export default function SettingsPage() {
  const { user, can } = useAuth()
  const system = useSystem()
  const [result, setResult] = useState<unknown>(null)
  const check = useAction(() => api.post('/system/llm-check'), { refresh: [], onDone: setResult })
  const admin = can('users:manage')
  return (
    <>
      <PageHeader title="Settings" description="Models and limits come from the server's environment file, so keys never pass through the browser." />
      <div className="grid gap-5">
        <Loaded query={system}>{(s) => (
          <>
            <Panel title="Language model" action={admin && <Button size="sm" variant="outline" pending={check.isPending} onClick={() => check.mutate(undefined)}>Check the connection</Button>}>
              <div className="grid gap-4">
                {s.llm.notice && <p className="text-sm text-hypothesis">{s.llm.notice}</p>}
                <ul className="grid gap-3">{s.llm.providers.map((p) => (
                  <li key={p.provider}><p className="flex flex-wrap items-center gap-2 font-medium">{p.model} {p.mocked && <MockTag />}<span className="text-sm font-normal text-muted-foreground">{label(p.provider)}, {p.role === 'primary' ? 'in use' : 'used when the first one fails'}</span></p><p className="max-w-[78ch] text-sm">{p.notes}</p></li>
                ))}</ul>
                <p className="text-sm text-muted-foreground">Gemini key: {s.llm.credentials.gemini ? 'set' : 'not set'}. NVIDIA key: {s.llm.credentials.nvidia ? 'set' : 'not set'}. {s.llm.free_models_only ? 'Only models with a free tier are accepted.' : 'Models without a free tier are accepted.'}</p>
                {result !== null && <Json value={result} />}
              </div>
            </Panel>
            <Panel title="Limits and safety"><Facts className="grid-cols-2 md:grid-cols-4" items={Object.entries(s.limits).map(([k, v]) => [LIMITS[k] ?? label(k), typeof v === 'boolean' ? (v ? 'Yes' : 'No') : v.toLocaleString()])} /></Panel>
            <Panel title="Document search"><Facts className="grid-cols-2 md:grid-cols-4" items={[['Method', s.embeddings.backend === 'hashing' ? 'Shared words (hashing)' : 'Meaning (Sentence Transformers)'], ['Model', s.embeddings.model ?? 'None'], ['Vector size', s.embeddings.dimension], ['State', s.embeddings.ready ? 'Ready' : s.embeddings.error ?? 'Loading']]} /></Panel>
          </>
        )}</Loaded>
        {admin ? <Users me={user!.id} /> : <Panel title="Your account"><Facts className="grid-cols-2 md:grid-cols-4" items={[['Name', user?.full_name], ['Email', user?.email], ['Role', label(user?.role)]]} /></Panel>}
      </div>
    </>
  )
}

function Users({ me }: { me: string }) {
  const query = useUsers(true)
  const [open, setOpen] = useState(false)
  const refresh = [['users']]
  const update = useAction(({ id, ...body }: { id: string; role?: string; is_active?: boolean }) => api.patch(`/users/${id}`, body), { done: 'Account updated', refresh })
  const create = useAction((body: object) => api.post('/users', body), { done: 'Account created', refresh, onDone: () => setOpen(false) })
  const submit = (e: FormEvent<HTMLFormElement>) => { e.preventDefault(); create.mutate(Object.fromEntries(new FormData(e.currentTarget))) }
  const roles = <><option value="admin">Admin</option><option value="operator">Operator</option><option value="tester">Tester</option><option value="viewer">Viewer</option></>
  return (
    <Panel flush title="People" description="Operators run investigations and decide on approvals. Testers report bugs and start their reproduction. Viewers only read." action={<Button size="sm" onClick={() => setOpen(true)}>Add a person</Button>}>
      <Loaded query={query}>{(users) => (
        <Table>
          <thead><tr><Th className="pl-4">Name</Th><Th>Role</Th><Th>Last sign-in</Th><Th>Access</Th></tr></thead>
          <tbody>{users.map((u) => (
            <tr key={u.id}><Td className="pl-4"><span className="font-medium">{u.full_name}</span><div className="text-muted-foreground">{u.email}</div></Td>
              <Td><Select aria-label={`Role of ${u.full_name}`} className="w-32" value={u.role} disabled={u.id === me || update.isPending} onChange={(e) => update.mutate({ id: u.id, role: e.target.value })}>{roles}</Select></Td>
              <Td className="whitespace-nowrap">{u.last_login_at ? ago(u.last_login_at) : 'Never'}</Td>
              <Td>{u.id === me ? 'You' : <Button size="sm" variant={u.is_active ? 'destructive' : 'outline'} disabled={update.isPending} onClick={() => update.mutate({ id: u.id, is_active: !u.is_active })} aria-label={`${u.is_active ? 'Block' : 'Unblock'} ${u.full_name}`}>{u.is_active ? 'Block' : 'Unblock'}</Button>}</Td></tr>
          ))}</tbody>
        </Table>
      )}</Loaded>
      <Dialog open={open} onOpenChange={setOpen} title="Add a person">
        <form onSubmit={submit} className="grid gap-4">
          <Field label="Full name">{(p) => <Input {...p} name="full_name" required maxLength={120} autoComplete="off" />}</Field>
          <Field label="Email">{(p) => <Input {...p} name="email" type="email" required autoComplete="off" />}</Field>
          <Field label="Role">{(p) => <Select {...p} name="role" defaultValue="viewer">{roles}</Select>}</Field>
          <Field label="First password" hint="At least 12 characters">{(p) => <Input {...p} name="password" type="password" required minLength={12} autoComplete="new-password" />}</Field>
          <Button type="submit" pending={create.isPending}>Add person</Button>
        </form>
      </Dialog>
    </Panel>
  )
}
