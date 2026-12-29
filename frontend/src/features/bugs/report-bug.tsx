import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, Input, Select, Textarea } from '@/components/ui/form'
import { useAuth } from '@/hooks/use-auth'
import { useAction } from '@/hooks/queries'
import { api } from '@/services/api'
import type { Incident, Project, SampleTicket } from '@/types/api'

export function ReportBug({ projects, samples }: { projects: Project[]; samples: SampleTicket[] }) {
  const { can } = useAuth()
  const [open, setOpen] = useState(false)
  const [sample, setSample] = useState('')
  const navigate = useNavigate()
  const start = can('workflows:run')
  const create = useAction(
    async ({ run, ...body }: Record<string, string>) => {
      const bug = await api.post<Incident>('/bugs', body)
      if (!run) return `/incidents/${bug.id}`
      const { workflow_id } = await api.post<{ workflow_id: string }>(`/incidents/${bug.id}/investigate`)
      return `/investigations/${workflow_id}`
    },
    { done: 'Bug reported', refresh: [['incidents'], ['workflows']], onDone: (path) => { setOpen(false); void navigate(path) } },
  )
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const entries = [...new FormData(event.currentTarget)].map(([k, v]) => [k, String(v).trim()] as const)
    create.mutate(Object.fromEntries(entries.filter(([, v]) => v)))
  }
  const filled = samples.find((s) => s.id === sample)
  return (
    <>
      <Button disabled={!projects.length} onClick={() => setOpen(true)}>Report a bug</Button>
      <Dialog open={open} onOpenChange={setOpen} title="Report a bug" description="OpsPilot runs the project's code in a sandbox and tries to make the bug happen.">
        {samples.length > 0 && (
          <Field label="Fill in an example" hint={filled?.note}>{(p) => (
            <Select {...p} value={sample} onChange={(e) => setSample(e.target.value)}><option value="">None</option>{samples.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}</Select>
          )}</Field>
        )}
        <form key={sample} onSubmit={submit} className="grid gap-4">
          <Field label="Project">{(p) => <Select {...p} name="project_id" required defaultValue={filled?.project_id}>{projects.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select>}</Field>
          <Field label="Title">{(p) => <Input {...p} name="title" required minLength={5} maxLength={300} defaultValue={filled?.title} />}</Field>
          <Field label="Description">{(p) => <Textarea {...p} name="description" required minLength={10} maxLength={20000} defaultValue={filled?.description} />}</Field>
          <Field label="Steps to reproduce" hint="Real values help most: what you typed, which order, which date">{(p) => <Textarea {...p} name="steps" required minLength={5} maxLength={20000} defaultValue={filled?.steps} />}</Field>
          <Field label="What you expected">{(p) => <Textarea {...p} className="min-h-16" name="expected" required maxLength={5000} defaultValue={filled?.expected} />}</Field>
          <Field label="What happened instead">{(p) => <Textarea {...p} className="min-h-16" name="actual" required maxLength={5000} defaultValue={filled?.actual} />}</Field>
          {start && <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="run" value="yes" defaultChecked className="size-4 accent-primary" /> Try to reproduce it right away</label>}
          <Button type="submit" pending={create.isPending}>Send report</Button>
        </form>
      </Dialog>
    </>
  )
}
