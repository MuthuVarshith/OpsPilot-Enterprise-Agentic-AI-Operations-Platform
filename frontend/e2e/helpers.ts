import { expect, type Browser, type Page } from '@playwright/test'

const PASSWORD = process.env.SEED_PASSWORD ?? 'opspilot-demo'

/** Signs in as admin, operator, approver or viewer in a browser context of their own. */
export async function signIn(browser: Browser, person: string): Promise<Page> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto('/')
  await page.getByLabel('Email').fill(`${person}@opspilot.example`)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  return page
}

export async function startScenario(page: Page, title: string) {
  await page.goto('/')
  await page.getByRole('button', { name: `Start scenario: ${title}` }).click()
  await expect(page.getByRole('heading', { name: 'A person has to approve this fix' })).toBeVisible({ timeout: 60_000 })
}
