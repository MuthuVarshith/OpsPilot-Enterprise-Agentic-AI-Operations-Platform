import { ArrowDown, ArrowUp } from 'lucide-react'
import { Link } from 'react-router'
import { Arguments, ModeTag, StatusTag } from '@/components/common'
import { Table, Td, Th } from '@/components/ui/table'
import { cn, label, metricName, metricValue, percent, withoutMockPrefix } from '@/lib/utils'
import type { Evidence, Hypothesis, Plan, ToolRun, Workflow } from '@/types/api'

export function Ref({ id, onSelect }: { id: string; onSelect: (id: string) => void }) {
  return <button type="button" onClick={() => onSelect(id)} className="rounded-sm bg-primary-soft px-1.5 text-[0.8125rem] leading-5 font-medium text-primary hover:underline" aria-label={`Show ${id}`}>{id}</button>
}

export function Hypotheses({ items, onSelect }: { items: Hypothesis[]; onSelect: (id: string) => void }) {
  const round = Math.max(...items.map((h) => h.round))
  const current = items.filter((h) => h.round === round).sort((a, b) => a.rank - b.rank)
  const earlier = items.length - current.length
  return (
    <div className="grid gap-4">
      {current.map((h) => (
        <article key={h.id} className={cn('grid gap-1.5 pl-3.5', h.status === 'confirmed' ? 'edge-outcome' : 'edge-hypothesis', h.status === 'refuted' && 'opacity-75')}>
          <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
            <h3 className="min-w-0 flex-1 basis-64">{withoutMockPrefix(h.title)}</h3>
            {h.status === 'proposed' ? <span className="text-sm text-hypothesis">Not proven</span> : <StatusTag status={h.status} />}
          </div>
          <div className="flex items-center gap-2 text-sm">
            <span className="h-1.5 w-28 bg-border" aria-hidden><span className="block h-full bg-hypothesis" style={{ width: percent(h.confidence) }} /></span>
            <span className="font-medium tabular-nums">{percent(h.confidence)} confidence</span>
          </div>
          <p className="max-w-[78ch] text-sm">{withoutMockPrefix(h.explanation)}</p>
          <p className="max-w-[78ch] text-sm text-muted-foreground">
            {h.confidence_reason}{h.model_confidence > h.confidence && ` The model itself said ${percent(h.model_confidence)}.`}
          </p>
          <div className="flex flex-wrap items-center gap-1.5 text-sm">
            <span>Supported by</span>{h.supports.length ? h.supports.map((r) => <Ref key={r} id={r} onSelect={onSelect} />) : 'nothing'}
            {h.contradicts.length > 0 && <><span className="ml-2">Against it</span>{h.contradicts.map((r) => <Ref key={r} id={r} onSelect={onSelect} />)}</>}
          </div>
        </article>
      ))}
      {earlier > 0 && <p className="text-sm text-muted-foreground">{earlier} earlier {earlier === 1 ? 'cause was' : 'causes were'} replaced after more evidence came in.</p>}
    </div>
  )
}

const SOURCES: Record<string, string> = { infrastructure: 'Service status', changes: 'Releases and settings', documentation: 'Document', past_incidents: 'Past incident' }

export function EvidenceList({ items, highlight, onSelect }: { items: Evidence[]; highlight: string | null; onSelect: (id: string) => void }) {
  return (
    <ul className="grid gap-3">
      {items.map((e) => (
        <li key={e.ref} id={`evidence-${e.ref}`} className={cn('grid gap-1 py-0.5 pl-3.5', e.kind === 'fact' ? 'edge-fact' : 'edge-observation', highlight === e.ref && 'bg-primary-soft/60')}>
          <p className="max-w-[78ch] text-sm"><span className="font-semibold">{e.ref}</span> {withoutMockPrefix(e.statement)}</p>
          {e.excerpt && <blockquote className="max-w-full font-mono text-[0.8125rem] leading-5 [overflow-wrap:anywhere] text-muted-foreground">{e.excerpt}</blockquote>}
          <p className="flex flex-wrap items-center gap-2 text-[0.8125rem] text-muted-foreground">
            {e.kind === 'fact' ? 'Fact, quoted from the result' : 'Observation, not a direct quote'}, {(SOURCES[e.source_type] ?? label(e.source_type)).toLowerCase()} <Ref id={e.tool_ref} onSelect={onSelect} />
          </p>
        </li>
      ))}
    </ul>
  )
}

export function PlanView({ plan }: { plan: Plan }) {
  return (
    <div className="grid gap-4">
      <p className="max-w-[78ch]">{withoutMockPrefix(plan.summary)}</p>
      <ol className="grid gap-3">
        {plan.actions.map((a, i) => (
          <li key={a.id} className="grid gap-2 border bg-sunken p-3">
            <p className="flex flex-wrap items-center gap-2 font-medium">{plan.actions.length > 1 && `${i + 1}. `}{label(a.tool_name)}
              {a.risk === 'sensitive' && <span className="text-sm font-normal text-warning">Needs approval</span>}</p>
            <Arguments value={a.arguments} />
            <p className="text-sm text-muted-foreground">{withoutMockPrefix(a.rationale)}</p>
          </li>
        ))}
        {!plan.actions.length && <li className="text-sm text-muted-foreground">The plan has no automatic action.</li>}
      </ol>
      <div className="grid gap-4 text-sm sm:grid-cols-2">
        <div><h3>Expected result</h3><p>{withoutMockPrefix(plan.expected_impact)}</p></div>
        <div><h3>Risk</h3><p>{withoutMockPrefix(plan.risk_summary)}</p></div>
        {plan.prerequisites.length > 0 && <div><h3>Before running it</h3><ul className="list-disc pl-4">{plan.prerequisites.map((p) => <li key={p}>{withoutMockPrefix(p)}</li>)}</ul></div>}
        {plan.manual_steps.length > 0 && <div><h3>Left for people to do</h3><ul className="list-disc pl-4">{plan.manual_steps.map((p) => <li key={p}>{withoutMockPrefix(p)}</li>)}</ul></div>}
      </div>
    </div>
  )
}

export function Verification({ result, onSelect }: { result: NonNullable<Workflow['verification']>; onSelect: (id: string) => void }) {
  return (
    <div className={cn('grid gap-4 pl-3.5', result.recovered ? 'edge-outcome' : 'edge-observation')}>
      <div>
        <h3>{result.recovered ? 'The service recovered' : 'The service did not recover'}</h3>
        <p className="mt-1 max-w-[78ch] text-sm">{withoutMockPrefix(result.summary)} Decided by {result.checks} measurements, not by the model.</p>
        {!result.agent_agrees && <p className="mt-1 text-sm text-warning">The verification agent disagreed. The measurements count.</p>}
      </div>
      {result.after.map((after) => {
        const before = result.before.find((b) => b.service === after.service)
        const keys = Object.keys(after.metrics).filter((k) => before?.metrics[k] !== after.metrics[k])
        return (
          <div key={after.service} className="grid gap-1">
            <p className="flex flex-wrap items-center gap-2 text-sm font-medium">{after.service}
              {before && <><span className="font-normal text-muted-foreground">was</span><StatusTag status={before.status} /></>}<span className="font-normal text-muted-foreground">now</span><StatusTag status={after.status} />
              {((after as { refs?: string[] }).refs ?? []).map((r) => <Ref key={r} id={r} onSelect={onSelect} />)}</p>
            <Table>
              <thead><tr><Th className="pl-0">Measure</Th><Th className="text-right">Before</Th><Th className="text-right">After</Th></tr></thead>
              <tbody>{keys.map((k) => {
                const from = before?.metrics[k]
                const to = after.metrics[k]!
                const Arrow = from !== undefined && to < from ? ArrowDown : ArrowUp
                return (
                  <tr key={k}><Td className="py-1.5 pl-0">{metricName(k)}</Td><Td className="py-1.5 text-right tabular-nums">{metricValue(k, from)}</Td>
                    <Td className="py-1.5 text-right font-medium tabular-nums">{from !== undefined && <Arrow className="mr-1 inline size-3.5 text-muted-foreground" aria-hidden />}{metricValue(k, to)}</Td></tr>
                )
              })}</tbody>
            </Table>
          </div>
        )
      })}
      {result.remaining_concerns.length > 0 && <div className="text-sm"><h3>Still worth watching</h3><ul className="list-disc pl-4">{result.remaining_concerns.map((c) => <li key={c}>{withoutMockPrefix(c)}</li>)}</ul></div>}
    </div>
  )
}

interface Passage { chunk_id: string; document_id?: string; title: string; heading: string | null; page: number | null; passage: string; similarity: number | null; document?: string }

export function RetrievedDocuments({ tools, evidence, onSelect }: { tools: ToolRun[]; evidence: Evidence[]; onSelect: (id: string) => void }) {
  const found = new Map<string, Passage & { ref: string }>()
  for (const t of tools) for (const p of Array.isArray(t.output?.results) ? (t.output.results as Passage[]) : []) if (!found.has(p.chunk_id)) found.set(p.chunk_id, { ...p, ref: t.ref })
  const cited = new Set(evidence.map((e) => e.chunk_id).filter(Boolean))
  const items = [...found.values()].sort((a, b) => Number(cited.has(b.chunk_id)) - Number(cited.has(a.chunk_id)))
  if (!items.length) return <p className="text-sm text-muted-foreground">No document matched.</p>
  return (
    <ul className="grid gap-3">
      {items.map((p) => (
        <li key={p.chunk_id} className="grid gap-1 text-sm">
          <p className="flex flex-wrap items-center gap-2"><Link className="font-medium underline-offset-2 hover:underline" to={p.document_id ? `/knowledge?document=${p.document_id}` : `/knowledge?q=${encodeURIComponent(p.title)}`}>{p.heading ?? p.title}{p.page ? `, page ${p.page}` : ''}</Link>
            {cited.has(p.chunk_id) && <span className="text-[0.8125rem] font-medium text-primary">Used as evidence</span>}<Ref id={p.ref} onSelect={onSelect} /></p>
          <p className="line-clamp-3 max-w-[78ch] text-muted-foreground">{p.passage}</p>
        </li>
      ))}
    </ul>
  )
}

export const modes = (tools: ToolRun[]) => [...new Set(tools.map((t) => t.mode).filter((m) => m && m !== 'local'))].map((m) => <ModeTag key={m} mode={m!} />)
