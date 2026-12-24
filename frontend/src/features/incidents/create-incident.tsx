import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, Input, Select, Textarea } from '@/components/ui/form'
import { useAction, useServices } from '@/hooks/queries'
import { api } from '@/services/api'
import type { Incident } from '@/types/api'

export function CreateIncident() {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()
  const services = useServices().data?.items ?? []
  const create = useAction(
    async ({ investigate, ...body }: Record<string, string | null> & { investigate: string | null }) => {
      const incident = await api.post<Incident>('/incidents', body)
      if (!investigate) return `/incidents/${incident.id}`
      const { workflow_id } = await api.post<{ workflow_id: string }>(`/incidents/${incident.id}/investigate`)
      return `/investigations/${workflow_id}`
    },
    { done: 'Incident reported', refresh: [['incidents'], ['workflows']], onDone: (path) => { setOpen(false); void navigate(path) } },
  )
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const value = (name: string) => String(form.get(name) ?? '').trim() || null
    create.mutate({ title: value('title'), description: value('description'), severity: value('severity'), service: value('service'), environment: value('environment'), investigate: value('investigate') })
  }
  return (
    <>
      <Button onClick={() => setOpen(true)}>Report an incident</Button>
      <Dialog open={open} onOpenChange={setOpen} title="Report an incident" description="Write what you see. The agents work out the rest.">
        <form onSubmit={submit} className="grid gap-4">
          <Field label="Title">{(p) => <Input {...p} name="title" required minLength={5} maxLength={300} />}</Field>
          <Field label="Description" hint="Who is affected, since when, and any error text">{(p) => <Textarea {...p} name="description" required minLength={10} maxLength={20000} />}</Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Service">{(p) => <Select {...p} name="service"><option value="">Not sure</option>{services.map((s) => <option key={s.name}>{s.name}</option>)}</Select>}</Field>
            <Field label="Severity">{(p) => <Select {...p} name="severity"><option value="">Let triage decide</option><option value="critical">Critical</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></Select>}</Field>
          </div>
          <Field label="Environment">{(p) => <Input {...p} name="environment" defaultValue="production" maxLength={40} />}</Field>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="investigate" value="yes" defaultChecked className="size-4 accent-primary" /> Start the investigation right away</label>
          <Button type="submit" pending={create.isPending}>Report incident</Button>
        </form>
      </Dialog>
    </>
  )
}
