import { expect, test, type Browser, type Page } from '@playwright/test'
import { signIn } from './helpers'

async function report(browser: Browser, example: string): Promise<Page> {
  const page = await signIn(browser, 'tester')
  await page.getByRole('link', { name: 'Bug tickets' }).click()
  await page.getByRole('button', { name: 'Report a bug' }).click()
  await page.getByLabel('Fill in an example').selectOption({ label: example })
  await page.getByRole('button', { name: 'Send report' }).click()
  await expect(page.getByRole('heading', { name: example, level: 1 })).toBeVisible()
  return page
}
const title = (page: Page, name: string) => page.getByRole('heading', { name, exact: true })

// These run code in real containers. The first run also downloads the test dependencies.
test('a bug is reproduced, fixed, tested again and approved by a second person', async ({ browser }) => {
  const tester = await report(browser, 'No discount on an order of exactly 100.00')
  await expect(title(tester, 'A person has to approve this fix')).toBeVisible({ timeout: 110_000 })
  const table = tester.getByRole('region', { name: 'Before and after' })
  await expect(table.getByRole('row').nth(1)).toContainText(/Fails.*Passes/)
  await expect(table.getByRole('row').nth(2)).toContainText(/10 pass, 0 fail.*10 pass, 0 fail/)
  await expect(tester.getByRole('region', { name: 'Cause' })).toContainText('tidyshop/pricing.py')
  await expect(tester.getByRole('button', { name: 'Approve this fix' })).toHaveCount(0)

  const approver = await signIn(browser, 'approver')
  await approver.goto('/approvals')
  const request = approver.getByRole('listitem').filter({ hasText: 'No discount on an order' }).first()
  await expect(request).toContainText('+     if amount >= BULK_DISCOUNT_FROM:')
  await request.getByRole('button', { name: 'Approve this fix' }).click()

  await expect(tester.getByText('The bug was reproduced and a tested fix is approved.').first()).toBeVisible({ timeout: 30_000 })
  const [file] = await Promise.all([tester.waitForEvent('download'), tester.getByRole('button', { name: 'Download the patch' }).click()])
  expect(file.suggestedFilename()).toMatch(/^BUG-\d+\.patch$/)
})

test('a wrong report is not called a bug', async ({ browser }) => {
  const page = await report(browser, 'Express parcels are promised for Saturday')
  await expect(title(page, 'Not reproduced')).toBeVisible({ timeout: 110_000 })
  await expect(page.getByText('The bug could not be reproduced.').first()).toBeVisible({ timeout: 60_000 })
  await expect(title(page, 'A person has to approve this fix')).toHaveCount(0)
})
