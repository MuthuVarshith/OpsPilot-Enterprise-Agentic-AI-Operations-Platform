import { useDeferredValue, useRef, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { Empty, Loaded, PageHeader, Panel, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog } from '@/components/ui/dialog'
import { Field, Input, Select } from '@/components/ui/form'
import { Table, Td, Th } from '@/components/ui/table'
import { useAuth } from '@/hooks/use-auth'
import { useAction, useDocument, useDocuments, useIndexStatus, useKnowledgeSearch } from '@/hooks/queries'
import { cn, formatDate, label, percent } from '@/lib/utils'
import { api } from '@/services/api'
import type { KnowledgeDocument } from '@/types/api'

const CATEGORIES = ['troubleshooting', 'runbook', 'api', 'database', 'authentication', 'incident_report', 'other']
const REFRESH = [['documents'], ['knowledge-search'], ['index']]

function CategorySelect({ any, ...props }: { any?: boolean } & React.ComponentProps<typeof Select>) {
  return <Select {...props}>{any && <option value="">Any category</option>}{CATEGORIES.map((c) => <option key={c} value={c}>{c === 'api' ? 'API' : label(c)}</option>)}</Select>
}

export default function KnowledgePage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const [q, setQ] = useState(params.get('q') ?? '')
  const [category, setCategory] = useState('')
  const [removing, setRemoving] = useState<KnowledgeDocument | null>(null)
  const search = useDeferredValue(q.trim())
  const documents = useDocuments(category)
  const hits = useKnowledgeSearch(search, category)
  const open = params.get('document')
  const chunk = params.get('chunk')
  const show = (id: string | null, passage?: string) => setParams(id ? { document: id, ...(passage ? { chunk: passage } : {}) } : {})
  const remove = useAction((id: string) => api.delete(`/knowledge/documents/${id}`), { done: 'Document deleted', refresh: REFRESH, onDone: () => setRemoving(null) })

  return (
    <>
      <PageHeader title="Knowledge base" description="Runbooks, guides and past incidents that the agents search and cite.">{can('knowledge:write') && <Upload />}</PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <Input type="search" aria-label="Search the knowledge base" placeholder="Describe a problem, or paste an error" className="max-w-md" value={q} onChange={(e) => setQ(e.target.value)} />
        <CategorySelect any aria-label="Category" className="w-auto" value={category} onChange={(e) => setCategory(e.target.value)} />
      </div>
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_20rem]">
        {search.length >= 2 ? (
          <Panel title="Best matching passages">
            <Loaded query={hits}>{({ items }) => items.length ? (
              <ol className="grid gap-5">{items.map((h) => (
                <li key={h.chunk_id} className="grid gap-1">
                  <h3><button type="button" className="text-left underline-offset-2 hover:underline" onClick={() => show(h.document_id, h.chunk_id)}>{h.heading ?? h.title}</button></h3>
                  <p className="max-w-[78ch] text-sm whitespace-pre-wrap">{h.passage}</p>
                  <p className="text-sm text-muted-foreground">{h.filename}{h.page ? `, page ${h.page}` : ''}. Found by {h.matched_by.map((m) => label(m).toLowerCase()).join(' and ')}{h.similarity != null && `, similarity ${percent(h.similarity)}`}</p>
                </li>
              ))}</ol>
            ) : <p className="text-sm text-muted-foreground">No passage is close enough. Try other words or another category.</p>}</Loaded>
          </Panel>
        ) : (
          <Panel flush>
            <Loaded query={documents} rows={6}>{(page) => page.items.length ? (
              <Table>
                <thead><tr><Th className="pl-4">Document</Th><Th>Category</Th><Th>Version</Th><Th className="text-right">Passages</Th><Th>Added</Th>{can('knowledge:write') && <Th><span className="sr-only">Actions</span></Th>}</tr></thead>
                <tbody>{page.items.map((d) => (
                  <tr key={d.id} className="hover:bg-sunken">
                    <Td className="min-w-60 pl-4"><button type="button" className="text-left font-medium underline-offset-2 hover:underline" onClick={() => show(d.id)}>{d.title}</button><div className="text-muted-foreground">{d.filename}</div></Td>
                    <Td className="whitespace-nowrap">{d.category === 'api' ? 'API' : label(d.category)}</Td><Td>{d.version}</Td><Td className="text-right tabular-nums">{d.chunks}</Td><Td className="whitespace-nowrap">{formatDate(d.created_at)}</Td>
                    {can('knowledge:write') && <Td><Button size="sm" variant="ghost" onClick={() => setRemoving(d)} aria-label={`Delete ${d.title}`}>Delete</Button></Td>}
                  </tr>
                ))}</tbody>
              </Table>
            ) : <Empty title="No documents here">Upload a PDF, text or Markdown file so the agents can use it.</Empty>}</Loaded>
          </Panel>
        )}
        <IndexPanel />
      </div>
      <DocumentView id={open} chunk={chunk} onClose={() => show(null)} />
      <Dialog open={!!removing} onOpenChange={() => setRemoving(null)} title={`Delete ${removing?.title ?? 'document'}?`} description="The agents can no longer find it. Past investigations keep the quotes they used.">
        <div className="flex gap-2"><Button variant="destructive" pending={remove.isPending} onClick={() => removing && remove.mutate(removing.id)}>Delete document</Button><Button variant="outline" onClick={() => setRemoving(null)}>Keep it</Button></div>
      </Dialog>
    </>
  )
}

function DocumentView({ id, chunk, onClose }: { id: string | null; chunk: string | null; onClose: () => void }) {
  const query = useDocument(id)
  return (
    <Dialog side open={id !== null} onOpenChange={(o) => !o && onClose()} title={query.data?.title ?? 'Document'}>
      <Loaded query={query}>{(d) => (
        <>
          <p className="text-sm text-muted-foreground">{d.filename}, version {d.version}, added {formatDate(d.created_at)}</p>
          <ol className="grid gap-3">{d.content.map((c) => (
            <li key={c.chunk_id} ref={(el) => { if (el && c.chunk_id === chunk) el.scrollIntoView({ block: 'center' }) }} className={cn('grid gap-1 border-t pt-3 text-sm', c.chunk_id === chunk && 'edge-fact bg-primary-soft/50 pl-3')}>
              <h3>{c.heading ?? `Passage ${c.position + 1}`}{c.page ? `, page ${c.page}` : ''}</h3><p className="whitespace-pre-wrap">{c.text}</p>
            </li>
          ))}</ol>
        </>
      )}</Loaded>
    </Dialog>
  )
}

function Upload() {
  const [open, setOpen] = useState(false)
  const file = useRef<HTMLInputElement>(null)
  const upload = useAction((form: FormData) => api.post('/knowledge/documents', form), { done: 'Document added', refresh: REFRESH, onDone: () => setOpen(false) })
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    if (!form.get('source')) form.delete('source')
    upload.mutate(form)
  }
  return (
    <>
      <Button onClick={() => setOpen(true)}>Add a document</Button>
      <Dialog open={open} onOpenChange={setOpen} title="Add a document" description="PDF, plain text or Markdown. A file with the same name becomes a new version.">
        <form onSubmit={submit} className="grid gap-4">
          <Field label="File">{(p) => <Input {...p} ref={file} name="file" type="file" required accept=".pdf,.txt,.md" className="py-1.5" />}</Field>
          <Field label="Category">{(p) => <CategorySelect {...p} name="category" defaultValue="runbook" />}</Field>
          <Field label="Source" hint="Optional, for example the team or wiki it came from">{(p) => <Input {...p} name="source" maxLength={100} />}</Field>
          <Button type="submit" pending={upload.isPending}>Add document</Button>
        </form>
      </Dialog>
    </>
  )
}

function IndexPanel() {
  const { can } = useAuth()
  const query = useIndexStatus()
  const rebuild = useAction(() => api.post('/knowledge/index/rebuild'), { done: 'Rebuild started. Search keeps using the current index until it is done.', refresh: REFRESH })
  return (
    <Panel title="Search index">
      <Loaded query={query}>{(i) => (
        <div className="grid gap-3 text-sm">
          <p>{i.chunks} passages, {i.semantic ? 'searched by meaning and by keyword' : 'searched by shared words and by keyword'}.</p>
          {!i.semantic && <p className="text-hypothesis">The hashing backend is on. It does not understand meaning. Set EMBEDDING_BACKEND to sentence-transformers for semantic search.</p>}
          {i.error && <p className="text-critical">{i.error}</p>}
          <ul className="grid gap-2">{i.generations.map((g) => <li key={g.id}><p className="font-medium [overflow-wrap:anywhere]">{g.model}</p><p className="flex flex-wrap items-center gap-2 text-muted-foreground"><StatusTag status={g.status} /> {g.embedded_chunks} passages, {g.dimension} dimensions</p></li>)}</ul>
          {can('knowledge:write') && <div><Button size="sm" variant="outline" pending={rebuild.isPending} onClick={() => rebuild.mutate(undefined)}>Rebuild the index</Button></div>}
        </div>
      )}</Loaded>
    </Panel>
  )
}
