import { expect, test } from '@playwright/test'
import { signIn, startScenario } from './helpers'

const SCENARIOS = [
  { title: 'Orders API returning HTTP 500 errors', action: 'Rollback deployment', cause: /does not return database connections/, service: 'orders-api' },
  { title: 'Users are being logged out and cannot sign back in', action: 'Change service configuration', cause: /signing key/i, service: 'auth-service' },
  { title: 'Catalogue pages are very slow', action: 'Scale service', cause: /traffic|capacity|replicas/i, service: 'catalog-api' },
]

for (const s of SCENARIOS) {
  test(`${s.title}: investigated, approved by a second person, verified`, async ({ browser }) => {
    const operator = await signIn(browser, 'operator')
    await startScenario(operator, s.title)

    // The operator started it, so the operator can look but not approve.
    await expect(operator.getByText('someone else has to decide')).toBeVisible()
    await expect(operator.getByRole('button', { name: 'Approve and run' })).toHaveCount(0)
    await expect(operator.getByRole('region', { name: 'Possible causes' })).toContainText(s.cause)
    await expect(operator.getByRole('region', { name: 'Evidence', exact: true }).getByRole('listitem').first()).toBeVisible()
    await expect(operator.getByText('Simulated', { exact: true }).first()).toBeVisible()

    // A mark on the timeline opens the real result of that call.
    await operator.getByRole('button', { name: /^T\d+, query metrics/i }).first().click()
    await expect(operator.getByRole('article', { name: /^Result T/ })).toContainText('What came back')

    const approver = await signIn(browser, 'approver')
    await approver.getByRole('link', { name: 'Approvals' }).click()
    const request = approver.getByRole('listitem').filter({ hasText: s.title }).first()
    await expect(request).toContainText(s.action)
    await request.getByRole('button', { name: 'Approve and run' }).click()

    // The operator's open page follows over the live connection, without a reload.
    const result = operator.getByRole('region', { name: 'Result of the fix' })
    await expect(result.getByRole('heading', { name: 'The service recovered' })).toBeVisible({ timeout: 90_000 })
    await expect(result).toContainText(s.service)
    await operator.getByRole('button', { name: 'Read the report' }).click()
    await expect(operator.getByRole('dialog')).toContainText('Confirmed')
    await operator.keyboard.press('Escape')

    await operator.goto('/incidents')
    await expect(operator.getByRole('row').filter({ hasText: s.title }).first()).toContainText('Resolved')
  })
}

test('a rejected fix changes nothing', async ({ browser }) => {
  const operator = await signIn(browser, 'operator')
  await startScenario(operator, SCENARIOS[2]!.title)
  const approver = await signIn(browser, 'approver')
  await approver.goto(operator.url())
  await approver.getByRole('button', { name: 'Reject' }).click()
  await expect(approver.getByLabel('Comment')).toHaveAttribute('aria-invalid', 'true')
  await approver.getByLabel('Comment').fill('The campaign ends in ten minutes')
  await approver.getByRole('button', { name: 'Reject' }).click()
  await expect(operator.getByRole('heading', { name: 'A person has to approve this fix' })).toBeHidden()
  await expect(operator.getByRole('button', { name: /scale service, succeeded/i })).toHaveCount(0)
  await expect(operator.getByRole('button', { name: 'Cancel investigation' })).toBeHidden()
  await approver.goto('/approvals')
  await expect(approver.getByRole('row').filter({ hasText: 'The campaign ends in ten minutes' }).first()).toContainText('Rejected')
  await operator.goto('/')
  await operator.getByRole('button', { name: 'Reset the lab' }).click()
  await expect(operator.getByText('Demo lab reset')).toBeVisible()
})

test('an investigation can be cancelled', async ({ browser }) => {
  const page = await signIn(browser, 'operator')
  await startScenario(page, SCENARIOS[0]!.title)
  await page.getByRole('button', { name: 'Cancel investigation' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel investigation' }).click()
  await expect(page.getByRole('button', { name: 'Cancel investigation' })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'A person has to approve this fix' })).toBeHidden()
  await page.goto('/')
  await page.getByRole('button', { name: 'Reset the lab' }).click()
  await expect(page.getByText('Demo lab reset')).toBeVisible()
})
