import { Check, X } from 'lucide-react'
import type { ReactNode } from 'react'
import { Diff, DiffLines } from '@/components/code'
import { Facts, Panel, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Table, Td, Th } from '@/components/ui/table'
import { Ref } from '@/features/investigation/sections'
import { cn, withoutMockPrefix } from '@/lib/utils'
import type { BugFacts, BugResult, Workflow } from '@/types/api'

export function BugFactsView({ facts }: { facts: BugFacts }) {
  return (
    <dl className="grid gap-4 text-sm">
      {([['Steps to reproduce', facts.steps], ['Expected', facts.expected], ['What happened instead', facts.actual]] as const).map(([term, text]) => (
        <div key={term}><dt className="font-medium">{term}</dt><dd className="max-w-[78ch] [overflow-wrap:anywhere] whitespace-pre-wrap">{text ?? 'Not given'}</dd></div>
      ))}
    </dl>
  )
}

const Outcome = ({ ok, children }: { ok: boolean; children: ReactNode }) => (
  <span className={cn('inline-flex items-center gap-1 font-medium', ok ? 'text-good' : 'text-critical')}>{ok ? <Check className="size-4" aria-hidden /> : <X className="size-4" aria-hidden />}{children}</span>
)

/** The same tests, without and with the fix. The numbers come from the sandbox, never from the model. */
function BeforeAfter({ result: r, onSelect }: { result: BugResult; onSelect: (ref: string) => void }) {
  const { baseline, reproduction, fix } = r
  if (!baseline) return null
  const after = fix?.after
  const reproduced = reproduction?.verdict === 'reproduced'
  const own = (t: { passed: number; failed: number }) => <span className="tabular-nums">{t.passed} pass, {t.failed} fail</span>
  return (
    <Table>
      <thead><tr><Th className="pl-0">Tests</Th><Th>Without the fix</Th><Th>With the fix</Th></tr></thead>
      <tbody>
        <tr><Td className="pl-0">The new test, written from the ticket</Td>
          <Td>{reproduced ? <Outcome ok={false}>Fails</Outcome> : reproduction?.verdict === 'not_reproduced' ? <Outcome ok>Passes</Outcome> : 'No result yet'} {reproduction?.ref && <Ref id={reproduction.ref} onSelect={onSelect} />}</Td>
          <Td>{fix?.ok ? <Outcome ok>Passes</Outcome> : after ? 'See the attempts below' : 'Not run'} {fix?.ref && <Ref id={fix.ref} onSelect={onSelect} />}</Td></tr>
        <tr><Td className="pl-0">The tests the project already had</Td><Td>{own(baseline)} <Ref id={baseline.ref} onSelect={onSelect} /></Td><Td>{after ? own(after) : 'Not run'}</Td></tr>
      </tbody>
    </Table>
  )
}

function download(name: string, text: string) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/x-diff' }))
  link.download = name
  link.click()
  URL.revokeObjectURL(link.href)
}

export function BugView({ workflow: w, active, mock, onSelect }: { workflow: Workflow; active: boolean; mock?: ReactNode; onSelect: (ref: string) => void }) {
  const r = w.bug_result ?? {}
  const { reproduction, cause, fix, delivery, limits } = r
  const reproduced = reproduction?.verdict === 'reproduced'
  const waiting = (text: string, done: string) => <p className="text-sm text-muted-foreground">{active ? text : done}</p>
  const turnedDown = fix?.attempts.filter((a) => !a.ok) ?? []
  const url = delivery?.url && /^https:\/\//.test(delivery.url) ? delivery.url : null
  return (
    <div className="grid min-w-0 gap-5">
      <Panel title="Before and after">
        <div className="grid gap-4">
          {r.summary && <div className="edge-outcome pl-3.5"><p className="font-medium">{r.summary}</p>{r.detail && r.detail !== reproduction?.detail && <p className="mt-1 max-w-[78ch] text-sm [overflow-wrap:anywhere] whitespace-pre-wrap">{withoutMockPrefix(r.detail)}</p>}</div>}
          {(delivery || (fix?.ok && fix.diff)) && (
            <div className="flex flex-wrap gap-2">
              {url && <Button asChild><a href={url} target="_blank" rel="noreferrer">Open pull request {delivery?.number}</a></Button>}
              {fix?.diff && <Button variant="outline" onClick={() => download(`${w.incident_reference}.patch`, fix.diff)}>Download the patch</Button>}
            </div>
          )}
          {r.baseline ? <BeforeAfter result={r} onSelect={onSelect} /> : waiting('The existing tests run first, so there is something to compare with.', 'No test was run.')}
          {!!r.warnings?.length && <div className="bg-warning-soft px-3 py-2 text-sm"><h3 className="text-warning">Look at this before you decide</h3><ul className="list-disc pl-4">{r.warnings.map((x) => <li key={x}>{x}</li>)}</ul></div>}
          {!!r.baseline?.failing.length && <details className="text-sm"><summary className="font-medium">Tests that already failed</summary><ul className="mt-1 list-disc pl-4 font-mono text-[0.8125rem]">{r.baseline.failing.map((x) => <li key={x} className="break-all">{x}</li>)}</ul></details>}
        </div>
      </Panel>

      <Panel title={reproduced ? 'Reproduced' : reproduction?.verdict === 'not_reproduced' ? 'Not reproduced' : 'Reproduction'} action={reproduction && mock}>
        {reproduction ? (
          <div className="grid gap-4">
            <p className="max-w-[78ch] text-sm">{withoutMockPrefix(reproduction.test.understanding)}</p>
            {reproduction.failure ? (
              <div className="edge-fact grid gap-1 pl-3.5 text-sm">
                <p className="font-medium">{reproduction.failure.exception}</p>
                <pre className="font-mono text-[0.8125rem] leading-5 whitespace-pre-wrap [overflow-wrap:anywhere]">{reproduction.failure.message}</pre>
                {reproduction.failure.frames.map((f, i) => <p key={i} className="font-mono text-[0.8125rem] leading-5 break-all text-muted-foreground">{f.path}:{f.line} in {f.function}{f.code && `: ${f.code}`}</p>)}
                <p className="text-[0.8125rem] text-muted-foreground">It failed the same way twice.</p>
              </div>
            ) : <p className="max-w-[78ch] text-sm [overflow-wrap:anywhere] whitespace-pre-wrap">{reproduction.detail}</p>}
            {reproduction.test.quote_found ? <p className="text-sm">What the ticket expects: <q>{reproduction.test.expected_quote}</q></p>
              : <p className="text-sm text-warning">The expected result is the agent's reading. The ticket does not say it in these words.</p>}
            <DiffLines title={reproduction.test.path} items={reproduction.test.content.replace(/\n$/, '').split('\n')} />
            {reproduction.attempts.length > 1 && <Attempts items={reproduction.attempts.map((a) => ({ ...a, status: a.verdict }))} onSelect={onSelect} />}
          </div>
        ) : waiting('A test is written from the ticket once the existing tests have run.', 'No test was written.')}
      </Panel>

      {(reproduced || cause) && (
        <Panel title="Cause" action={cause && mock}>
          {cause ? (
            <div className="grid gap-3">
              <p className="max-w-[78ch] font-medium">{withoutMockPrefix(cause.cause)}</p>
              {cause.found ? (
                <figure className="min-w-0 border">
                  <figcaption className="border-b bg-sunken px-3 py-1.5 font-mono text-[0.8125rem] leading-5 break-all">{cause.path}, line {cause.start}</figcaption>
                  <pre tabIndex={0} className="overflow-x-auto py-1.5 font-mono text-[0.8125rem] leading-5"><code className="grid w-max min-w-full">{cause.lines.map((l) => (
                    <span key={l.number} className={cn('border-l-4 border-transparent pr-3', l.blamed && 'border-critical bg-critical-soft')}>
                      <span className="inline-block w-10 pr-3 text-right text-muted-foreground select-none">{l.number}</span>
                      <span className="inline-block w-4 text-primary select-none" title={l.ran ? 'The failing test ran this line' : undefined}>{l.ran ? '•' : ''}</span>{l.text}
                    </span>
                  ))}</code></pre>
                  <figcaption className="border-t px-3 py-1.5 text-[0.8125rem] text-muted-foreground"><span className="text-primary">•</span> Run by the failing test.{!cause.ran && ' The marked lines were not, so check this explanation.'}</figcaption>
                </figure>
              ) : <p className="text-sm text-warning">{!cause.quote ? 'The agent did not point at any code.' : <>The code the agent quoted was not found in {cause.path}, so this explanation is not backed up.</>}</p>}
              <p className="max-w-[78ch] text-sm">{withoutMockPrefix(cause.explanation)}</p>
            </div>
          ) : waiting('The agent is reading the lines that the failing test ran.', 'No cause was found.')}
        </Panel>
      )}

      {fix && (
        <Panel title={fix.ok ? 'Fix, tested' : 'No tested fix'} action={mock}>
          <div className="grid gap-4">
            {fix.ok ? <><Diff text={fix.diff} /><p className="max-w-[78ch] text-sm"><span className="font-medium">Risk.</span> {withoutMockPrefix(fix.risk)}</p></> : <p className="max-w-[78ch] text-sm [overflow-wrap:anywhere] whitespace-pre-wrap">{withoutMockPrefix(fix.detail)}</p>}
            {!fix.ok && fix.diff && <details className="text-sm"><summary className="font-medium">The last change that was tried</summary><div className="mt-2"><Diff text={fix.diff} /></div></details>}
            {turnedDown.length > 0 && !fix.gave_up && <Attempts items={turnedDown.map((a) => ({ ...a, status: 'rejected' }))} onSelect={onSelect} title="Changes that were turned down" />}
          </div>
        </Panel>
      )}

      {w.bug && <Panel title="The ticket"><BugFactsView facts={w.bug} /></Panel>}
      {r.commit && (
        <Panel title="Where it ran" description="A throwaway container without network access, deleted after each run">
          <Facts className="grid-cols-2 md:grid-cols-4" items={[
            ['Project', r.project?.name], ['Commit', <span key="c" className="font-mono text-[0.8125rem]">{r.commit.slice(0, 12)}</span>],
            ...(limits ? [['Image', String(limits.image ?? 'Unknown')], ['Limits', `${String(limits.memory_mb)} MB, ${String(limits.cpus)} CPU, ${String(limits.timeout_seconds)} s`]] as [string, ReactNode][] : []),
          ]} />
        </Panel>
      )}
    </div>
  )
}

function Attempts({ items, title = 'Attempts', onSelect }: { items: { attempt: number; detail: string; ref: string | null; status: string }[]; title?: string; onSelect: (ref: string) => void }) {
  return (
    <details className="text-sm"><summary className="font-medium">{title} ({items.length})</summary>
      <ol className="mt-2 grid gap-2">{items.map((a) => (
        <li key={a.attempt} className="grid gap-1"><p className="flex flex-wrap items-center gap-2">Attempt {a.attempt} <StatusTag status={a.status} />{a.ref && <Ref id={a.ref} onSelect={onSelect} />}</p>
          <p className="max-w-[78ch] [overflow-wrap:anywhere] whitespace-pre-wrap text-muted-foreground">{a.detail}</p></li>
      ))}</ol>
    </details>
  )
}
