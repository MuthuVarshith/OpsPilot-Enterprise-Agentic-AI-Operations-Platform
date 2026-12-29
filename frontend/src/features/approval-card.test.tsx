import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { ApprovalDecision } from './approval-card'
import { api } from '@/services/api'
import type { Approval } from '@/types/api'

let permissions: string[]
vi.mock('@/hooks/use-auth', () => ({ useAuth: () => ({ can: (p: string) => permissions.includes(p) }) }))
beforeEach(() => { permissions = ['approvals:decide'] })

const approval: Approval = {
  id: 'a1', workflow_id: 'w', incident_id: 'i', incident_reference: 'INC-1', incident_title: 'Orders', tool_name: 'rollback_deployment', arguments: { service: 'orders-api', target_version: '2.13.1' },
  risk: 'sensitive', rationale: '[mock] The previous release did not have this problem.', requested_by: 'Omar Operator', status: 'pending', created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 3_600_000).toISOString(), decided_at: null, decided_by: null, comment: null, obstacle: null,
}
const show = (changes: Partial<Approval> = {}) => render(<QueryClientProvider client={new QueryClient()}><ApprovalDecision approval={{ ...approval, ...changes }} /></QueryClientProvider>)

it('shows the exact values that will be used', () => {
  show()
  expect(screen.getByText('orders-api')).toBeInTheDocument()
  expect(screen.getByText('2.13.1')).toBeInTheDocument()
})

it('sends the approval once', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({})
  show()
  await userEvent.click(screen.getByRole('button', { name: 'Approve and run' }))
  await waitFor(() => expect(post).toHaveBeenCalledExactlyOnceWith('/approvals/a1/approve', { comment: null }))
})

it('does not reject without a reason', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({})
  show()
  await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
  expect(post).not.toHaveBeenCalled()
  expect(screen.getByLabelText('Comment')).toBeInvalid()
  await userEvent.type(screen.getByLabelText('Comment'), 'Wrong version')
  await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/approvals/a1/reject', { comment: 'Wrong version' }))
})

it('explains why the requester cannot decide', () => {
  show({ obstacle: 'You started this investigation, so someone else has to decide' })
  expect(screen.queryByRole('button', { name: 'Approve and run' })).not.toBeInTheDocument()
  expect(screen.getByText(/someone else has to decide/)).toBeInTheDocument()
})

it('gives viewers no buttons', () => {
  permissions = []
  show()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})

it('shows a code fix as the lines that change', () => {
  show({ tool_name: 'open_pull_request', arguments: { title: 'Fix BUG-1', body: 'The text', edits: [{ path: 'shop/price.py', old: 'if a > 100:', new: 'if a >= 100:' }], test: { path: 'tests/test_bug_1.py', content: 'def test_it(): ...\n' } } })
  expect(screen.getByText('- if a > 100:')).toBeInTheDocument()
  expect(screen.getByText('+ if a >= 100:')).toBeInTheDocument()
  expect(screen.getByText('tests/test_bug_1.py, new file')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Approve this fix' })).toBeInTheDocument()
})
