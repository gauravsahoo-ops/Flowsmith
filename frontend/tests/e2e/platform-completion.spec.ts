import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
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

  await page.goto('/trigger-center')
  await expect(page.getByRole('heading', { name: 'Trigger Center' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('No triggers are armed')).toBeVisible()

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

test('connector tools, source control, secret vaults and trigger subscriptions work end to end', async ({ page }) => {
  const token = await createTestToken(page.request)
  const auth = { Authorization: `Bearer ${token}` }

  const workspacesRes = await page.request.get('/api/workspaces?pageSize=100', { headers: auth })
  expect(workspacesRes.ok()).toBeTruthy()
  const workspace = (await workspacesRes.json()).data[0]
  expect(workspace).toBeTruthy()

  const workflowRes = await page.request.post('/api/workflows', {
    headers: auth,
    data: {
      name: 'Source UI workflow',
      workspace_id: workspace.id,
      nodes: [{ id: 'manual_1', type: 'manual_trigger', position: { x: 50, y: 100 } }],
      connections: [],
      settings: {},
    },
  })
  expect(workflowRes.ok()).toBeTruthy()
  const workflow = (await workflowRes.json()).data

  for (const credential of [
    { name: 'E2E HTTP', type: 'http', data: { api_key: 'e2e-http-token' } },
    {
      name: 'E2E Drive',
      type: 'google_drive',
      data: { refresh_token: 'e2e-refresh-token', user: 'e2e@example.com' },
    },
  ]) {
    const credentialRes = await page.request.post('/api/credentials', { headers: auth, data: credential })
    expect(credentialRes.ok()).toBeTruthy()
  }

  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)

  // Connector Tools: execute a real read through the UI and enforce the write gate.
  await page.goto('/connector-tools')
  await expect(page.getByRole('heading', { name: 'Connector Tools' })).toBeVisible({ timeout: 15000 })
  const toolSearch = page.getByLabel('Search connector tools')
  await toolSearch.fill('Universal HTTP Connector: Get')
  await expect(page.locator('.ui-result-count')).toHaveText('1 of 1727', { timeout: 15000 })
  await page.getByRole('button', { name: 'Run', exact: true }).click()
  await page.getByLabel('Params (JSON)').fill('{"url":"http://127.0.0.1:18181/health"}')
  await page.getByRole('button', { name: 'Run get' }).click()
  await expect(page.getByText('Result', { exact: true })).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.modal pre')).toContainText('"status_code": 200', { timeout: 15000 })
  await page.getByLabel('Close connector tool').click()

  await toolSearch.fill('Universal HTTP Connector: Create')
  await expect(page.locator('.ui-result-count')).toHaveText('1 of 1727', { timeout: 15000 })
  await page.getByRole('button', { name: 'Run', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Run create' })).toBeDisabled()
  await page.getByLabel('I confirm this operation may change remote data.').check()
  await expect(page.getByRole('button', { name: 'Run create' })).toBeEnabled()
  await page.getByLabel('Close connector tool').click()

  // Secret Vaults: save and remove a workspace vault through the UI.
  await page.goto('/secret-vaults')
  await expect(page.getByRole('heading', { name: 'Secret Vaults' })).toBeVisible({ timeout: 15000 })
  const vaultWorkspace = page.getByLabel('Workspace')
  await expect(vaultWorkspace.locator(`option[value="${workspace.id}"]`)).toHaveCount(1, { timeout: 15000 })
  await vaultWorkspace.selectOption(workspace.id)
  await page.getByLabel('Configuration (JSON, encrypted at rest)').fill(
    JSON.stringify({ addr: 'https://vault.example.com', token: 'e2e-vault-token', mount: 'secret' }),
  )
  await page.getByRole('button', { name: 'Save vault configuration' }).click()
  await expect(page.locator('.banner-inline.ok')).toContainText('Secret vault saved.')
  await expect(page.locator('.badge').filter({ hasText: 'vault configured' })).toBeVisible()
  await page.locator('.badge').filter({ hasText: 'vault configured' }).getByRole('button', { name: 'Remove' }).click()
  await expect(page.locator('.banner-inline.ok')).toContainText('Secret vault removed.')
  await expect(page.locator('.badge').filter({ hasText: 'vault configured' })).toHaveCount(0)

  // Source Control: configure a local bare repo, export a sanitized workflow, import it back.
  const tmp = mkdtempSync(join(tmpdir(), 'flowsmith-sc-e2e-'))
  try {
    const work = join(tmp, 'work')
    const bare = join(tmp, 'remote.git')
    mkdirSync(work)
    writeFileSync(join(work, '.keep'), 'seed\n')
    execFileSync('git', ['init', '-q', work])
    execFileSync('git', ['-C', work, 'checkout', '-q', '-B', 'main'])
    execFileSync('git', ['-C', work, 'add', '.keep'])
    execFileSync('git', ['-C', work, '-c', 'user.email=e2e@example.com', '-c', 'user.name=E2E', 'commit', '-qm', 'seed'])
    execFileSync('git', ['clone', '-q', '--bare', work, bare])

    await page.goto('/source-control')
    await expect(page.getByRole('heading', { name: 'Source Control' })).toBeVisible({ timeout: 15000 })
    const scWorkspace = page.getByLabel('Workspace')
    await expect(scWorkspace.locator(`option[value="${workspace.id}"]`)).toHaveCount(1, { timeout: 15000 })
    await scWorkspace.selectOption(workspace.id)
    await page.getByPlaceholder('https://github.com/org/repo.git').fill(bare)
    await page.getByRole('button', { name: 'Save configuration' }).click()
    await expect(page.locator('.banner-inline.ok')).toContainText('Source control configuration saved.')
    await page.getByRole('button', { name: 'Export to Git' }).click()
    await expect(page.locator('.banner-inline.ok')).toContainText('Exported 1 workflows and committed.', { timeout: 30000 })
    const exportedFiles = execFileSync('git', ['--git-dir', bare, 'ls-tree', '-r', '--name-only', 'main'], { encoding: 'utf8' })
    expect(exportedFiles).toContain(`flowsmith/workflows/${workflow.id}.json`)
    await page.getByRole('button', { name: 'Import from Git' }).click()
    await expect(page.locator('.banner-inline.ok')).toContainText('Imported 1 workflows as inactive drafts.', { timeout: 30000 })
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }

  // Trigger Subscriptions: lists workflows/credentials and filters credentials by provider.
  await page.goto('/trigger-subscriptions')
  await expect(page.getByRole('heading', { name: 'Trigger Subscriptions' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('No trigger subscriptions registered.')).toBeVisible()
  await expect(page.getByLabel('Provider')).toBeVisible()
  await expect(page.getByRole('option', { name: 'E2E Drive' })).toHaveCount(1)
  await page.getByLabel('Provider').selectOption('microsoft_graph')
  await expect(page.getByText('Connect a matching credential first.')).toBeVisible()
  await page.getByLabel('Provider').selectOption('google_drive')
  await page.getByLabel('Resource').fill('e2e-file-id')
  await expect(page.getByRole('button', { name: 'Create subscription' })).toBeEnabled()
})

test('mobile login and platform pages stay inside the viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/login')
  await expect(page.getByRole('button', { name: /Sign In to Workspace/i })).toBeVisible({ timeout: 15000 })
  const loginOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(loginOverflow).toBeLessThanOrEqual(0)

  const token = await createTestToken(page.request)
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)

  for (const route of ['/connector-tools', '/trigger-center', '/trigger-subscriptions', '/secret-vaults', '/source-control', '/credentials', '/workflows']) {
    await page.goto(route)
    await page.waitForLoadState('networkidle')
    const layout = await page.evaluate(() => {
      const bad = []
      for (const el of document.querySelectorAll('.page button, .page input, .page select, .page textarea, .tool-card, .surface-card, .subscription-row, .tenants-table tbody tr')) {
        const rect = el.getBoundingClientRect()
        if (rect.width > 0 && (rect.right > window.innerWidth + 1 || rect.left < -1)) {
          bad.push(`${el.tagName}.${String(el.className).slice(0, 30)}`)
        }
      }
      return { overflow: document.documentElement.scrollWidth - window.innerWidth, bad }
    })
    expect(layout.overflow, `${route} horizontal overflow`).toBeLessThanOrEqual(0)
    expect(layout.bad, `${route} clipped controls`).toEqual([])
  }
})
