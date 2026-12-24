import { expect, test } from '@playwright/test'
import { signIn } from './helpers'

test('a wrong password is refused, and a session survives a reload', async ({ page, browser }) => {
  await page.goto('/')
  await page.getByLabel('Email').fill('operator@opspilot.example')
  await page.getByLabel('Password').fill('not the password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  const signedIn = await signIn(browser, 'operator')
  await signedIn.reload()
  await expect(signedIn.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  await signedIn.getByRole('button', { name: 'Sign out' }).click()
  await expect(signedIn.getByRole('button', { name: 'Sign in' })).toBeVisible()
})

test('a person reports an incident and comments on it', async ({ browser }) => {
  const page = await signIn(browser, 'operator')
  const title = `Search results look old ${Date.now()}`
  await page.goto('/incidents')
  await page.getByRole('button', { name: 'Report an incident' }).click()
  await page.getByLabel('Title').fill(title)
  await page.getByLabel('Description').fill('New products do not show up in search since this morning.')
  await page.getByLabel('Start the investigation right away').uncheck()
  await page.getByRole('button', { name: 'Report incident', exact: true }).click()
  await expect(page.getByRole('heading', { name: title })).toBeVisible()
  await page.getByLabel('Add a comment').fill('Support has two tickets.')
  await page.getByRole('button', { name: 'Add comment' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: 'Support has two tickets.' })).toBeVisible()
  await page.getByLabel('Change status').selectOption('closed')
  await expect(page.getByText('Incident updated')).toBeVisible()
})

test('a document can be added, found, read and deleted', async ({ browser }) => {
  const page = await signIn(browser, 'admin')
  const word = `zorptangle${Date.now()}`
  await page.goto('/knowledge')
  await page.getByRole('button', { name: 'Add a document' }).click()
  await page.getByLabel('File').setInputFiles({ name: `${word}.txt`, mimeType: 'text/plain', buffer: Buffer.from(`Fixing the ${word} queue\n\nWhen the ${word} queue is stuck, restart the consumer and check its lag.`) })
  await page.getByRole('button', { name: 'Add document', exact: true }).click()
  await expect(page.getByText('Document added')).toBeVisible()
  await page.getByLabel('Search the knowledge base').fill(word)
  await page.getByRole('region', { name: 'Best matching passages' }).getByRole('button').first().click()
  await expect(page.getByRole('dialog')).toContainText('restart the consumer')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden() // An open dialog keeps the keyboard focus.
  await page.getByLabel('Search the knowledge base').fill('')
  await page.getByRole('row').filter({ hasText: word }).getByRole('button', { name: /^Delete/ }).click()
  await page.getByRole('button', { name: 'Delete document' }).click()
  await expect(page.getByRole('row').filter({ hasText: word })).toHaveCount(0)
})

test('an administrator tests a connection, checks the model and reads the audit log', async ({ browser }) => {
  const page = await signIn(browser, 'admin')
  await page.goto('/integrations')
  const row = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Logs' }) })
  await row.getByRole('button', { name: 'Test connection' }).click()
  await expect(row.getByText('Success')).toBeVisible()
  await page.goto('/settings')
  await page.getByRole('button', { name: 'Check the connection' }).click()
  await expect(page.getByRole('region', { name: 'Language model' }).locator('pre')).toBeVisible()
  await page.goto('/audit')
  await page.getByLabel('Action').fill('auth.login')
  await expect(page.getByRole('row').nth(1)).toContainText('auth.login')
  await page.getByRole('button', { name: 'Details' }).first().click()
  await expect(page.locator('pre')).toContainText('correlation_id')
})

test('a viewer can read but not act', async ({ browser }) => {
  const page = await signIn(browser, 'viewer')
  await expect(page.getByRole('button', { name: /Start scenario/ })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Audit log' })).toHaveCount(0)
  await page.goto('/incidents')
  await expect(page.getByRole('heading', { name: 'Incidents' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Report an incident' })).toHaveCount(0)
  await page.goto('/knowledge')
  await expect(page.getByRole('row').nth(1)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add a document' })).toHaveCount(0)
})
