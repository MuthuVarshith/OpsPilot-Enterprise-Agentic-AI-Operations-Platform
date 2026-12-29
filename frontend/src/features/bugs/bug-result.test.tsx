import { render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { BugView } from './bug-result'
import { splitDiff } from '@/components/code'
import type { BugResult, Workflow } from '@/types/api'

const counts = { status: 'passed', passed: 10, failed: 0, skipped: 0, duration_ms: 5 }
const DIFF = '--- a/shop/price.py\n+++ b/shop/price.py\n@@ -1 +1 @@\n-if a > 100:\n+if a >= 100:\n--- /dev/null\n+++ b/tests/test_bug_1.py\n@@ -0,0 +1 @@\n+def test_it(): ...\n'
const result: BugResult = {
  baseline: { ...counts, failing: [], collection_errors: [], ref: 'T2' },
  reproduction: {
    attempt: 1, verdict: 'reproduced', detail: 'd', ref: 'T3', attempts: [{ attempt: 1, verdict: 'reproduced', detail: 'd', ref: 'T3' }],
    test: { path: 'tests/test_bug_1.py', content: 'def test_it(): ...\n', understanding: 'u', expected_quote: 'pays 90', quote_found: true },
    failure: { id: 't', exception: 'AssertionError', message: 'assert 100 == 90', frames: [] },
  },
  cause: { cause: 'The limit is left out', explanation: 'e', path: 'shop/price.py', quote: 'if a > 100:', found: true, ran: true, start: 1, lines: [{ number: 1, text: 'if a > 100:', blamed: true, ran: true }] },
  fix: { attempt: 1, ok: true, gave_up: false, detail: '', ref: 'T5', risk: 'Low', diff: DIFF, after: counts, attempts: [{ attempt: 1, ok: true, detail: '', ref: 'T5' }] },
}
const show = (bug_result: BugResult | null, active = false) => render(<BugView workflow={{ incident_reference: 'BUG-1', bug: null, bug_result } as Workflow} active={active} onSelect={vi.fn()} />)

it('puts the same tests without and with the fix side by side', () => {
  show(result)
  const [, fresh, own] = screen.getAllByRole('row')
  expect(within(fresh!).getAllByRole('cell').map((c) => c.textContent)).toEqual([expect.any(String), 'Fails T3', 'Passes T5'])
  expect(own).toHaveTextContent('10 pass, 0 fail')
  expect(screen.getByText('assert 100 == 90')).toBeInTheDocument()
  expect(screen.getByRole('region', { name: 'Fix, tested' })).toHaveTextContent('+if a >= 100:')
})

it('does not offer a fix that failed', () => {
  show({ ...result, fix: { ...result.fix!, ok: false, detail: 'It breaks tests', attempts: [{ attempt: 1, ok: false, detail: 'It breaks tests', ref: 'T5' }] } })
  expect(screen.getByRole('region', { name: 'No tested fix' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Download the patch' })).not.toBeInTheDocument()
  expect(screen.queryByText('Passes')).not.toBeInTheDocument()
})

it('says when an explanation or an expectation is not backed up', () => {
  show({ ...result, cause: { ...result.cause!, found: false, lines: [] }, reproduction: { ...result.reproduction!, test: { ...result.reproduction!.test, quote_found: false } } })
  expect(screen.getByText(/is not backed up/)).toBeInTheDocument()
  expect(screen.getByText(/agent's reading/)).toBeInTheDocument()
})

it('only links to a web address', () => {
  show({ ...result, delivery: { kind: 'pull_request', detail: '', url: 'javascript:alert(1)', number: 7 } })
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
})

it('works before the first result', () => {
  show(null, true)
  expect(screen.getByText(/existing tests run first/)).toBeInTheDocument()
})

it('splits a diff into files and keeps removed lines that look like headers', () => {
  expect(splitDiff(DIFF).map((f) => f.path)).toEqual(['shop/price.py', 'tests/test_bug_1.py, new file'])
  expect(splitDiff('--- a/x.py\n+++ b/x.py\n@@ -1,2 +1 @@\n--- old\n kept\n')[0]!.lines).toContain('--- old')
})
