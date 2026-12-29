import {
  Ban, Check, CircleAlert, CircleDashed, CircleDot, CircleHelp, Clock, Hand, LoaderCircle, Pause, TriangleAlert, X, type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { asChange, CodeChange } from '@/components/code'
import { Button } from '@/components/ui/button'
import { cn, label } from '@/lib/utils'
import { errorText } from '@/services/api'
import type { DataMode, Page, Severity } from '@/types/api'

type Tone = 'good' | 'warning' | 'critical' | 'active' | 'neutral'
const TONES: Record<Tone, string> = {
  good: 'bg-good-soft text-good',
  warning: 'bg-warning-soft text-warning',
  critical: 'bg-critical-soft text-critical',
  active: 'bg-primary-soft text-primary',
  neutral: 'bg-foreground/7 text-foreground',
}
const STATUS: Record<string, [Tone, LucideIcon, string?]> = {
  open: ['neutral', CircleDot], investigating: ['active', LoaderCircle], awaiting_approval: ['warning', Hand], remediating: ['active', LoaderCircle],
  resolved: ['good', Check], escalated: ['critical', TriangleAlert], closed: ['neutral', Check],
  queued: ['neutral', Clock], running: ['active', LoaderCircle], waiting_approval: ['warning', Hand, 'Waiting for approval'], paused: ['warning', Pause],
  completed: ['good', Check], succeeded: ['good', Check], failed: ['critical', X], cancelled: ['neutral', Ban],
  pending: ['warning', Clock], approved: ['active', Check], rejected: ['critical', X], expired: ['neutral', Clock], consumed: ['good', Check, 'Approved and used'],
  denied: ['critical', Ban], unknown: ['warning', CircleHelp, 'Result unknown'], timed_out: ['warning', Clock],
  not_recovered: ['critical', TriangleAlert, 'Not recovered'], no_action: ['neutral', CircleDashed, 'No action taken'], execution_failed: ['critical', X],
  healthy: ['good', Check], degraded: ['warning', TriangleAlert], down: ['critical', X], critical: ['critical', TriangleAlert],
  proposed: ['neutral', CircleDashed], superseded: ['neutral', CircleDashed, 'Replaced'], confirmed: ['good', Check], refuted: ['critical', X, 'Ruled out'],
  pull_request_opened: ['good', Check, 'Pull request open'], patch_ready: ['good', Check, 'Fix approved'], not_reproduced: ['neutral', CircleDashed, 'Not reproduced'],
  needs_information: ['warning', CircleHelp, 'Needs more detail'], test_failed: ['warning', TriangleAlert, 'No working test'], no_fix: ['warning', TriangleAlert, 'Reproduced, no fix'],
  code_not_runnable: ['critical', X, 'Code does not run'], reproduced: ['good', Check], passed: ['good', Check], bad_test: ['neutral', X, 'Test not usable'], no_result: ['warning', CircleHelp],
  success: ['good', Check], failure: ['critical', X], active: ['good', Check], building: ['active', LoaderCircle], retired: ['neutral', Clock],
}

function Tag({ tone, icon: Icon, children }: { tone: Tone; icon?: LucideIcon; children: ReactNode }) {
  return (
    <span className={cn('inline-flex items-center gap-1 justify-self-start rounded-sm px-1.5 py-0.5 text-[0.8125rem] leading-5 font-medium whitespace-nowrap', TONES[tone])}>
      {Icon && <Icon className="size-3.5" aria-hidden />}
      {children}
    </span>
  )
}

export function StatusTag({ status, prefix }: { status: string; prefix?: string }) {
  const [tone, icon, text] = STATUS[status] ?? ['neutral', CircleDashed]
  return <Tag tone={tone} icon={icon}>{prefix ? `${prefix} ` : ''}{prefix ? (text ?? label(status)).toLowerCase() : (text ?? label(status))}</Tag>
}

const SEVERITY: Record<Severity, number> = { critical: 4, high: 3, medium: 2, low: 1 }
/** Bars as on a signal meter, so the level reads without colour. */
export function SeverityTag({ severity }: { severity: Severity | null }) {
  if (!severity) return <span className="text-sm whitespace-nowrap text-muted-foreground">Not assessed</span>
  const level = SEVERITY[severity]
  return (
    <span className="inline-flex items-center gap-1.5 text-sm font-medium whitespace-nowrap">
      <span className="flex h-3.5 items-end gap-0.5" aria-hidden>
        {[1, 2, 3, 4].map((n) => (
          <span key={n} style={{ height: `${25 * n}%` }} className={cn('w-1', n > level ? 'bg-border' : level >= 3 ? 'bg-critical' : level === 2 ? 'bg-warning' : 'bg-muted-foreground')} />
        ))}
      </span>
      {label(severity)}
    </span>
  )
}

const MODES: Record<DataMode, string> = { simulated: 'Simulated', live: 'Live', local: 'Local' }
/** Where a result came from. Simulated data is always marked as such. */
export function ModeTag({ mode }: { mode: DataMode | string }) {
  return (
    <span className={cn('rounded-sm border px-1.5 text-[0.8125rem] leading-5 whitespace-nowrap', mode === 'simulated' ? 'border-dashed border-hypothesis text-hypothesis' : 'text-muted-foreground')}>
      {MODES[mode as DataMode] ?? label(mode)}
    </span>
  )
}
export const MockTag = () => <span className="rounded-sm border border-dashed border-hypothesis px-1.5 text-[0.8125rem] leading-5 whitespace-nowrap text-hypothesis">Mock AI</span>

export function PageHeader({ title, description, children }: { title: string; description?: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <h1 className="text-[1.625rem] leading-tight">{title}</h1>
        {description && <div className="mt-1 max-w-[72ch] text-muted-foreground">{description}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  )
}

export function Panel({ title, description, action, className, children, flush }: {
  title?: string; description?: ReactNode; action?: ReactNode; className?: string; children: ReactNode; flush?: boolean
}) {
  return (
    <section className={cn('min-w-0 border bg-surface', className)} aria-label={title}>
      {title && (
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-4 pt-3.5 pb-2">
          <div>
            <h2 className="text-base">{title}</h2>
            {description && <p className="text-sm text-muted-foreground">{description}</p>}
          </div>
          {action}
        </div>
      )}
      <div className={flush ? '' : 'px-4 pt-1 pb-4'}>{children}</div>
    </section>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="px-4 py-8">
      <p className="font-medium">{title}</p>
      {children && <div className="mt-1 max-w-[60ch] text-sm text-muted-foreground">{children}</div>}
    </div>
  )
}

export function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <div className="grid gap-2 p-4" role="status">
      <span className="sr-only">Loading</span>
      {Array.from({ length: rows }, (_, i) => <div key={i} className="h-5 rounded-sm bg-foreground/7" style={{ width: `${90 - i * 13}%` }} />)}
    </div>
  )
}

export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 bg-critical-soft px-4 py-3 text-sm">
      <CircleAlert className="size-4 shrink-0 text-critical" aria-hidden />
      <p className="min-w-0 flex-1">{errorText(error)}</p>
      {retry && <Button size="sm" variant="outline" onClick={retry}>Try again</Button>}
    </div>
  )
}

/** Shows the loading, failed and loaded states of one request. */
export function Loaded<T>({ query, rows, children }: {
  query: { data: T | undefined; error: unknown; refetch: () => unknown }; rows?: number; children: (data: T) => ReactNode
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>
  if (query.error) return <ErrorNote error={query.error} retry={() => void query.refetch()} />
  return <Loading rows={rows} />
}

export function Pager({ page, onOffset }: { page: Page<unknown>; onOffset: (offset: number) => void }) {
  if (page.total <= page.limit && page.offset === 0) return null
  return (
    <div className="flex items-center justify-between gap-3 px-4 py-3 text-sm">
      <p className="text-muted-foreground">{page.items.length ? `${page.offset + 1} to ${page.offset + page.items.length}` : 'None'} of {page.total}</p>
      <div className="flex gap-2">
        <Button size="sm" variant="outline" disabled={page.offset === 0} onClick={() => onOffset(Math.max(0, page.offset - page.limit))}>Previous</Button>
        <Button size="sm" variant="outline" disabled={page.offset + page.limit >= page.total} onClick={() => onOffset(page.offset + page.limit)}>Next</Button>
      </div>
    </div>
  )
}

export function Facts({ items, className }: { items: [string, ReactNode][]; className?: string }) {
  return (
    <dl className={cn('grid gap-x-6 gap-y-3 text-sm', className)}>
      {items.map(([term, value]) => (
        <div key={term} className="min-w-0">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="font-medium break-words">{value ?? 'Not set'}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Arguments({ value }: { value: Record<string, unknown> }) {
  const change = asChange(value)
  const entries = Object.entries(value).filter(([k, v]) => v != null && !(change && ['edits', 'test', 'body', 'project_id'].includes(k)))
  if (!entries.length) return <p className="text-sm text-muted-foreground">No arguments</p>
  return (
    <div className="grid min-w-0 gap-3">
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{label(k)}</dt>
          <dd className="font-mono text-[0.8125rem] leading-5 break-words">{typeof v === 'object' ? JSON.stringify(v) : String(v)}</dd>
        </div>
      ))}
    </dl>
    {change && <CodeChange {...change} />}
    {change && typeof value.body === 'string' && (
      <details className="text-sm"><summary className="font-medium">Text of the pull request</summary>
        <pre tabIndex={0} className="mt-2 max-h-96 overflow-auto border bg-sunken p-3 font-mono text-[0.8125rem] leading-5 whitespace-pre-wrap [overflow-wrap:anywhere]">{value.body}</pre></details>
    )}
    </div>
  )
}

export function Json({ value }: { value: unknown }) {
  return (
    <pre tabIndex={0} className="max-h-96 overflow-auto rounded-md border bg-sunken p-3 font-mono text-[0.8125rem] leading-5 whitespace-pre-wrap [overflow-wrap:anywhere]">
      {JSON.stringify(value, null, 2)}
    </pre>
  )
}
