import { useState } from 'react'
import { Arguments, StatusTag } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Field, Textarea } from '@/components/ui/form'
import { useAuth } from '@/hooks/use-auth'
import { useAction } from '@/hooks/queries'
import { ago, formatDate, label, withoutMockPrefix } from '@/lib/utils'
import { api } from '@/services/api'
import type { Approval } from '@/types/api'

const REFRESH = [['approvals'], ['workflow'], ['workflows'], ['incidents']]

/** The exact call a person is asked to allow, and the decision. */
export function ApprovalDecision({ approval }: { approval: Approval }) {
  const { can } = useAuth()
  const [comment, setComment] = useState('')
  const [asked, setAsked] = useState(false)
  const trimmed = comment.trim()
  const approve = useAction(() => api.post(`/approvals/${approval.id}/approve`, { comment: trimmed || null }), { done: approval.tool_name === 'open_pull_request' ? 'Approved. Nothing is merged by itself.' : 'Approved. The fix runs now.', refresh: REFRESH })
  const reject = useAction(() => api.post(`/approvals/${approval.id}/reject`, { comment: trimmed }), { done: 'Rejected. Nothing was changed.', refresh: REFRESH })
  const isCode = approval.tool_name === 'open_pull_request'
  const missing = asked && trimmed.length < 3

  return (
    <div className="grid gap-4">
      <div>
        <h3 className="flex flex-wrap items-center gap-2">{label(approval.tool_name)} <StatusTag status={approval.status} /></h3>
        <p className="mt-1 text-sm">{withoutMockPrefix(approval.rationale)}</p>
      </div>
      <Arguments value={approval.arguments} />
      {approval.status === 'pending' ? (
        <>
          <p className="text-sm text-muted-foreground">
            Asked for by {approval.requested_by}, {ago(approval.created_at)}. Expires {ago(approval.expires_at)}. The approval covers exactly these values and works once.
          </p>
          {approval.obstacle || !can('approvals:decide') ? (
            <p className="bg-sunken px-3 py-2 text-sm">{approval.obstacle ?? 'Your role cannot decide on approvals. Ask an operator or an administrator.'}</p>
          ) : (
            <div className="grid gap-3">
              <Field label="Comment" hint="Required if you reject" error={missing ? 'Say why you reject it, in at least three characters' : undefined}>
                {(p) => <Textarea {...p} value={comment} maxLength={1000} className="min-h-16" onChange={(e) => setComment(e.target.value)} />}
              </Field>
              <div className="flex flex-wrap gap-2">
                <Button pending={approve.isPending} disabled={reject.isPending} onClick={() => approve.mutate(undefined)}>{isCode ? 'Approve this fix' : 'Approve and run'}</Button>
                <Button variant="destructive" pending={reject.isPending} disabled={approve.isPending}
                  onClick={() => { setAsked(true); if (trimmed.length >= 3) reject.mutate(undefined) }}>Reject</Button>
              </div>
            </div>
          )}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {approval.decided_by ? `${label(approval.status === 'consumed' ? 'approved' : approval.status)} by ${approval.decided_by}` : label(approval.status)}
          {approval.decided_at && `, ${formatDate(approval.decided_at)}`}{approval.comment && `. “${approval.comment}”`}
        </p>
      )}
    </div>
  )
}
