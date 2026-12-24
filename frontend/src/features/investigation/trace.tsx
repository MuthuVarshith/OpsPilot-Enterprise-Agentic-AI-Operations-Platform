import { useEffect, useMemo, useState } from 'react'
import { buildTimeline, LANES, spread, type Column } from '@/features/investigation/timeline'
import { cn, duration, label } from '@/lib/utils'
import type { Workflow } from '@/types/api'

const MARK_COLORS: Record<string, string> = {
  succeeded: 'bg-primary', running: 'bg-surface border-2 border-primary', failed: 'bg-critical', denied: 'bg-critical', unknown: 'bg-warning', timed_out: 'bg-warning',
}
const BAR_COLORS: Record<string, string> = {
  failed: 'border-critical bg-critical-soft', timed_out: 'border-warning bg-warning-soft', pending: 'border-dashed border-warning bg-warning-soft',
  approved: 'border-dashed border-warning bg-warning-soft', consumed: 'border-dashed border-warning bg-warning-soft',
  rejected: 'border-critical bg-critical-soft', expired: 'border-dashed border-muted-foreground bg-foreground/7',
}
const INSET = 12

function useNow(active: boolean) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [active])
  return now
}

function Cell({ column, lane, selected, onSelect }: { column: Column; lane: string; selected: string | null; onSelect: (ref: string) => void }) {
  const content = column.lanes[lane]
  const inner = column.minWidth - INSET * 2
  return (
    <div className="relative h-9 border-l border-border/70">
      {content?.bars.map((b) => (
        <div key={b.id} title={`${b.title}: ${label(b.status).toLowerCase()}`}
          className={cn('absolute top-1.5 h-6 rounded-sm border', BAR_COLORS[b.status] ?? 'border-primary/50 bg-primary-soft')}
          style={{ left: `calc(3px + (100% - 6px) * ${b.left})`, width: `max(8px, calc((100% - 6px) * ${b.width}))` }} />
      ))}
      {content && spread(content.marks, inner).map((m) => (
        <button key={m.id} type="button" onClick={() => onSelect(m.ref)} aria-pressed={selected === m.ref}
          aria-label={`${m.ref}, ${label(m.tool)}, ${label(m.status).toLowerCase()}`} title={`${m.ref} ${label(m.tool)}`}
          className="group absolute top-0 flex h-9 w-[13px] -translate-x-1/2 items-center justify-center"
          style={{ left: `calc(${INSET}px + (100% - ${INSET * 2}px) * ${inner ? m.x / inner : 0})` }}>
          <span className={cn('h-4 w-[7px] rounded-[2px] group-hover:h-6', MARK_COLORS[m.status] ?? 'bg-muted-foreground', selected === m.ref && 'h-6 ring-2 ring-foreground')} />
        </button>
      ))}
    </div>
  )
}

/** The investigation as it ran: one lane per agent, one column per step, one mark per tool call. */
export function Trace({ workflow, selected, onSelect }: { workflow: Workflow; selected: string | null; onSelect: (ref: string) => void }) {
  const active = !workflow.finished_at
  const now = useNow(active)
  const columns = useMemo(() => buildTimeline(workflow, now), [workflow, now])
  const lanes = LANES.filter(([id]) => columns.some((c) => c.lanes[id]))
  if (!columns.length) return <p className="px-4 pb-5 text-sm text-muted-foreground">Nothing has run yet. Steps appear here as they start.</p>
  return (
    <div>
      <div className="overflow-x-auto pb-1" tabIndex={0} role="group" aria-label="Timeline of steps and tool calls">
        <div className="grid min-w-full" style={{ gridTemplateColumns: `7.5rem ${columns.map((c) => `minmax(${c.minWidth}px, ${Math.min(c.minWidth, 400)}fr)`).join(' ')}` }}>
          <div className="sticky left-0 z-10 bg-surface" />
          {columns.map((c) => (
            <div key={c.key} className="border-l border-border/70 px-1.5 pb-1.5 text-sm leading-tight">
              <p className="font-medium">{c.title}</p>
              <p className={cn('text-[0.8125rem] tabular-nums', c.running ? 'font-medium text-warning' : 'text-muted-foreground')}>{c.running ? `${duration(c.duration)} so far` : duration(c.duration)}</p>
            </div>
          ))}
          {lanes.map(([id, name], row) => (
            <div key={id} className="contents [&>*]:border-t">
              <div className="sticky left-0 z-10 flex items-center bg-surface pl-4 text-sm">{name}</div>
              {columns.map((c) => <Cell key={`${c.key}-${row}`} column={c} lane={id} selected={selected} onSelect={onSelect} />)}
            </div>
          ))}
        </div>
      </div>
      <p className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t px-4 py-2 text-[0.8125rem] text-muted-foreground">
        <span className="inline-flex items-center gap-1.5"><span className="h-3.5 w-[7px] rounded-[2px] bg-primary" /> Tool call, select to read its result</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-3.5 w-[7px] rounded-[2px] bg-critical" /> Failed call</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-3.5 w-5 rounded-sm border border-primary/50 bg-primary-soft" /> Agent working</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-3.5 w-5 rounded-sm border border-dashed border-warning bg-warning-soft" /> Waiting for a person</span>
        <span>Each column has its own time scale.</span>
      </p>
    </div>
  )
}
