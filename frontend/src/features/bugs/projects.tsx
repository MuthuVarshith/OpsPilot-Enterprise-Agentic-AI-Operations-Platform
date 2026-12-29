import { useState, type FormEvent } from 'react'
import { Empty, Panel } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, Input } from '@/components/ui/form'
import { useAuth } from '@/hooks/use-auth'
import { useAction } from '@/hooks/queries'
import { api } from '@/services/api'
import type { Project } from '@/types/api'

/** Which code bug tickets can be about. Only administrators change it, because its code will be run. */
export function Projects({ items }: { items: Project[] }) {
  const { can } = useAuth()
  const [editing, setEditing] = useState<Project | 'new' | null>(null)
  const project = editing === 'new' ? null : editing
  const save = useAction((body: object) => (project ? api.put(`/projects/${project.id}`, body) : api.post('/projects', body)), { done: 'Project saved', refresh: [['projects']], onDone: () => setEditing(null) })
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const entries = [...new FormData(e.currentTarget)].map(([k, v]) => [k, String(v).trim()] as const)
    save.mutate(Object.fromEntries(entries.filter(([, v]) => v)))
  }
  return (
    <Panel flush title="Projects" description="Python projects with pytest tests" action={can('projects:write') && <Button size="sm" onClick={() => setEditing('new')}>Add a project</Button>}>
      {items.length ? (
        <ul>{items.map((p) => (
          <li key={p.id} className="flex flex-wrap items-start justify-between gap-3 border-t px-4 py-3 text-sm">
            <div className="min-w-0"><p className="font-medium">{p.name}</p>
              <p className="max-w-[78ch] text-muted-foreground">{p.description}</p>
              <p className="break-all text-muted-foreground">{p.source === 'sample' ? 'Comes with OpsPilot. Fixes end as a patch file.' : `${p.repository}, branch ${p.branch}${p.subdirectory ? `, folder ${p.subdirectory}` : ''}. ${p.opens_pull_requests ? 'Fixes end as a pull request.' : 'Fixes end as a patch file, because the server has no GitHub token.'}`}</p></div>
            {p.source === 'github' && can('projects:write') && <Button size="sm" variant="outline" aria-label={`Edit ${p.name}`} onClick={() => setEditing(p)}>Edit</Button>}
          </li>
        ))}</ul>
      ) : <Empty title="No projects yet">An administrator can add one.</Empty>}
      <Dialog open={editing !== null} onOpenChange={(o) => { if (!o) setEditing(null) }} title={project ? `Edit ${project.name}` : 'Add a project'} description="Its tests will run in the sandbox, without network access and without any of your keys.">
        <form onSubmit={submit} className="grid gap-4">
          <Field label="Name">{(p) => <Input {...p} name="name" required maxLength={100} defaultValue={project?.name} />}</Field>
          <Field label="What it is">{(p) => <Input {...p} name="description" required maxLength={2000} defaultValue={project?.description} />}</Field>
          <Field label="GitHub repository" hint="owner/name">{(p) => <Input {...p} name="repository" required pattern="[\w\-]+/[\w.\-]+" defaultValue={project?.repository ?? ''} />}</Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Branch">{(p) => <Input {...p} name="branch" required defaultValue={project?.branch ?? 'main'} />}</Field>
            <Field label="Folder" hint="Only if the project is not at the top">{(p) => <Input {...p} name="subdirectory" defaultValue={project?.subdirectory ?? ''} />}</Field>
          </div>
          <Button type="submit" pending={save.isPending}>Save project</Button>
        </form>
      </Dialog>
    </Panel>
  )
}
