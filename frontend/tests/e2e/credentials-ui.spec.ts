import { test, expect } from '@playwright/test'
import { createTestToken } from './auth'

async function selectCredentialType(page, search, optionText) {
  await page.locator('#credential-type-select-wrap button[aria-haspopup="listbox"]').click()
  const searchInput = page.locator('#credential-type-select-wrap input').first()
  await searchInput.fill(search)
  await page.locator('[role="option"]').filter({ hasText: optionText }).first().click()
}

test('credential UI is consistent, guided, and validates required fields', async ({ page }) => {
  const token = await createTestToken(page.request)

  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)
  await page.goto('/credentials')
  await expect(page.locator('#new-credential-section')).toBeVisible({ timeout: 15000 })
  await expect(page.getByRole('button', { name: 'Test all' })).toBeVisible()
  await expect(page.getByLabel('Owner')).toBeVisible()

  // Meta Lead Ads: token flow, setup guide, checkbox + epoch widget, required validation.
  await selectCredentialType(page, 'Meta Lead Ads', 'Meta Lead Ads')
  const metaSection = page.locator('#new-credential-section')
  await expect(metaSection.getByLabel('Name')).toHaveValue('Meta Lead Ads Connection')
  await expect(metaSection).toContainText('Setup guide: Meta Lead Ads Credentials')
  await expect(metaSection).toContainText('Page access token')
  await expect(metaSection).toContainText('static_token=true')
  await expect(metaSection).toContainText('Required scopes')
  await expect(metaSection.locator('label', { hasText: 'Static Token' }).locator('input[type="checkbox"]')).toBeVisible()
  await expect(metaSection.locator('label', { hasText: 'Expires At' }).locator('input[type="number"]')).toBeVisible()

  await metaSection.locator('button[type="submit"]').click()
  await expect(page.locator('.banner-inline.err')).toContainText('Missing required credential field')

  await metaSection.locator('label', { hasText: 'Access Token' }).locator('input').first().fill('test-page-token')
  await metaSection.locator('button[type="submit"]').click()
  await expect(page.locator('.banner-inline.ok')).toContainText('Credential created')
  await expect(page.locator('table')).toContainText('Meta Lead Ads Connection')
  await expect(page.locator('th', { hasText: 'Health' })).toBeVisible()
  await expect(page.locator('th', { hasText: 'Last used' })).toBeVisible()
  await expect(page.locator('th', { hasText: 'Owner' })).toBeVisible()
  await page.locator('tr', { hasText: 'Meta Lead Ads Connection' }).locator('button[aria-label="Credential actions"]').click()
  await page.getByRole('menuitem', { name: /Share Credential/i }).click()
  await expect(page.getByRole('heading', { name: 'Share credential' })).toBeVisible()
  await page.getByRole('button', { name: 'Close share dialog' }).click()
  await page.screenshot({ path: test.info().outputPath('credentials-meta.png'), fullPage: true })

  // WordPress: application password guide, no Connected App modal.
  await selectCredentialType(page, 'WordPress', 'WordPress')
  await expect(metaSection).toContainText('Setup guide: WordPress Credentials')
  await expect(metaSection).toContainText('Application Password')
  await expect(metaSection.locator('label', { hasText: 'Username' })).toBeVisible()
  await expect(metaSection.locator('label', { hasText: 'Password' })).toBeVisible()

  // LinkedIn Ads: partner-gated token flow with scopes.
  await selectCredentialType(page, 'LinkedIn Ads', 'LinkedIn Ads')
  await expect(metaSection).toContainText('Setup guide: LinkedIn Ads Credentials')
  await expect(metaSection).toContainText('Marketing Developer Platform')
  await expect(metaSection).toContainText('r_marketing_leadgen_automation')

  // Google Sheets: managed Google Cloud app modal.
  await selectCredentialType(page, 'Google Sheets', 'Google Sheets')
  await expect(metaSection).toContainText('Google Cloud Platform OAuth 2.0')
  await page.getByRole('button', { name: /Configure Google App \/ Connect/i }).click()
  await expect(page.getByText('Google Cloud App (Google Sheets)')).toBeVisible()
  await expect(page.getByRole('button', { name: /OAuth Client Credentials/i })).toBeVisible()
  await expect(page.getByRole('button', { name: /Google Cloud Guide/i })).toBeVisible()
  await page.getByRole('button', { name: /^Cancel$/i }).click()

  // HubSpot: Connected App modal with OAuth/private-token paths.
  await selectCredentialType(page, 'HubSpot', 'HubSpot')
  await page.getByRole('button', { name: /Configure HubSpot App \/ Connect/i }).click()
  await expect(page.getByText('HubSpot App & Authentication')).toBeVisible()
  await expect(page.getByRole('button', { name: /OAuth App Credentials/i })).toBeVisible()
  await expect(page.getByRole('button', { name: /Service Key/i })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Setup Guide', exact: true })).toBeVisible()
  await page.getByRole('button', { name: /^Cancel$/i }).click()

  // Salesforce and Dynamics keep their connected-app cards.
  await selectCredentialType(page, 'Salesforce', 'Salesforce')
  await expect(metaSection).toContainText('Connected App')
  await expect(page.getByRole('button', { name: /Configure Connected App/i })).toBeVisible()

  await selectCredentialType(page, 'Dynamics', 'Microsoft Dynamics 365')
  await expect(metaSection).toContainText('Microsoft Dynamics 365 (Dataverse)')
  await expect(page.getByRole('button', { name: /Configure Dynamics 365/i })).toBeVisible()

  // Mailchimp: API-key flow with masked secret and required validation.
  await selectCredentialType(page, 'Mailchimp', 'Mailchimp')
  await expect(metaSection).toContainText('Setup guide: Mailchimp')
  await expect(metaSection).toContainText('Create A Key')
  await expect(metaSection.locator('label', { hasText: 'API Key' }).locator('input').first()).toHaveAttribute('type', 'password')
  await metaSection.locator('button[type="submit"]').click()
  await expect(page.locator('.banner-inline.err')).toContainText('api_key')

  // Google Ads: developer token plus OAuth fields, scopes, and masked secrets.
  await selectCredentialType(page, 'Google Ads', 'Google Ads Credentials')
  await expect(metaSection).toContainText('Setup guide: Google Ads Credentials')
  await expect(metaSection).toContainText('developer token')
  await expect(metaSection).toContainText('adwords')
  for (const label of ['Client Secret', 'Refresh Token', 'Developer Token']) {
    await expect(metaSection.locator('label', { hasText: label }).locator('input').first()).toHaveAttribute('type', 'password')
  }
  await metaSection.locator('button[type="submit"]').click()
  await expect(page.locator('.banner-inline.err')).toContainText('required credential field')

  // GA4: read-only analytics scope, refresh-token flow, and fresh auto-name.
  await selectCredentialType(page, 'Google Analytics', 'Google Analytics Credentials')
  await expect(metaSection.getByLabel('Name')).toHaveValue('Google Analytics Connection')
  await expect(metaSection).toContainText('Setup guide: Google Analytics Credentials')
  await expect(metaSection).toContainText('analytics.readonly')
  await expect(metaSection).toContainText('property ID')

  await page.screenshot({ path: test.info().outputPath('credentials-final.png'), fullPage: true })
})
