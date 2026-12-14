import { test, expect } from '@playwright/test'
import { createTestToken } from './auth'

test('platform completion pages and end-user template form render', async ({ page }) => {
  const token = await createTestToken(page.request)
  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)

  await page.goto('/connector-tools')
  await expect(page.getByRole('heading', { name: 'Connector Tools' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByLabel('Search connector tools')).toBeVisible()

  await page.goto('/source-control')
  await expect(page.getByRole('heading', { name: 'Source Control' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByPlaceholder('https://github.com/org/repo.git')).toBeVisible()

  await page.goto('/secret-vaults')
  await expect(page.getByRole('heading', { name: 'Secret Vaults' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('Configuration (JSON, encrypted at rest)')).toBeVisible()

  await page.goto('/trigger-subscriptions')
  await expect(page.getByRole('heading', { name: 'Trigger Subscriptions' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('Workflow (must have an active webhook trigger)')).toBeVisible()

  await page.goto('/credentials')
  await expect(page.locator('#new-credential-section')).toBeVisible({ timeout: 15000 })
  await page.locator('#credential-type-select-wrap button[aria-haspopup="listbox"]').click()
  await page.locator('#credential-type-select-wrap input').first().fill('Google Sheets')
  await page.locator('[role="option"]').filter({ hasText: 'Google Sheets' }).first().click()
  await page.getByRole('checkbox', { name: /End-user credential template/ }).check()
  await expect(page.getByText('Store app configuration only.')).toBeVisible()
  await page.locator('label', { hasText: 'Client ID' }).locator('input').first().fill('template-client-id')
  await page.locator('label', { hasText: 'Client Secret' }).locator('input').first().fill('template-client-secret')
  await page.getByRole('button', { name: 'Save credential' }).click()
  await expect(page.locator('.banner-inline.ok')).toContainText('Credential created')
  await expect(page.getByText('End-user template', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Connect my account' })).toBeVisible()
})
