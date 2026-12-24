import { defineConfig } from '@playwright/test'

// Needs a running OpsPilot with the demo users. E2E_URL can point to the Docker Compose address.
export default defineConfig({
  testDir: './e2e',
  workers: 1, // The scenarios share one demo lab.
  timeout: 120_000,
  expect: { timeout: 20_000 },
  reporter: [['list']],
  use: {
    baseURL: process.env.E2E_URL ?? 'http://localhost:5173',
    trace: 'retain-on-failure',
    launchOptions: process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {},
  },
  webServer: process.env.E2E_URL ? undefined : { command: 'npm run dev', url: 'http://localhost:5173', reuseExistingServer: true },
})
