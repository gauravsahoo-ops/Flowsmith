import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { createTestToken } from './auth'

function backendPython(): string {
  const root = resolve(import.meta.dirname, '..', '..', '..')
  const candidates = [
    process.env.PLAYWRIGHT_PYTHON,
    join(root, '.venv', 'Scripts', 'python.exe'),
    join(root, '.venv', 'bin', 'python'),
  ].filter(Boolean) as string[]
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate
  }
  return 'python'
}

function seedConnectorRelease(): string {
  const root = resolve(import.meta.dirname, '..', '..', '..')
  const backend = join(root, 'backend')
  const dbUrl = process.env.E2E_DATABASE_URL || process.env.DATABASE_URL || ''
  if (!dbUrl) throw new Error('E2E_DATABASE_URL is required to seed a connector release.')
  const script = `
from app.config import get_settings
get_settings.cache_clear()
from app.connectors import ensure_builtin_connectors, get_registry
from app.db import get_session
from app.models import ConnectorRelease
from app.services.connector_releases import publish_release
ensure_builtin_connectors()
registry = get_registry()
db = get_session()
try:
    rows = db.query(ConnectorRelease).filter_by(connector_key="hubspot").all()
    def vkey(v):
        return tuple(int(p) for p in v.split("."))
    if rows:
        latest = max((row.version for row in rows), key=vkey)
        major, minor, _patch = vkey(latest)
        version = f"{major}.{minor + 1}.0"
    else:
        version = "1.1.0"
    definition = registry.get_definition("hubspot")
    data = definition.model_dump(mode="json")
    data["connector_version"] = version
    for op in (data.get("operations") or {}).values():
        op["connector_version"] = version
    for trigger in (data.get("triggers") or {}).values():
        trigger["connector_version"] = version
    publish_release(
        db,
        connector_key="hubspot",
        version=version,
        definition_json=data,
        metadata={
            "summary": "E2E connector update",
            "changelog": "Adds a simulated compatible connector improvement for browser testing.",
            "features": ["Changelog modal support", "Safe opt-in upgrade"],
            "bug_fixes": ["Fixed pagination edge case"],
            "security_fixes": [],
            "breaking_changes": [],
            "compatibility": {"backward_compatible": True, "minimum_platform_version": "1.6.0"},
            "migrations": [],
        },
    )
    print("E2E_VERSION=" + version)
finally:
    db.close()
`
  const output = execFileSync(backendPython(), ['-c', script], {
    cwd: backend,
    env: {
      ...process.env,
      DATABASE_URL: dbUrl,
      PYTHONPATH: backend,
      APP_ENV: process.env.APP_ENV || 'development',
      REDIS_URL: '',
      QUEUE_BACKEND: 'db',
    },
    encoding: 'utf-8',
    timeout: 120000,
  })
  const match = /E2E_VERSION=([0-9.]+)/.exec(output || '')
  if (!match) throw new Error(`Could not determine seeded connector version from: ${output}`)
  return match[1]
}

test('connector version management: opt-in upgrade, release notes, progress and rollback', async ({ page }) => {
  const token = await createTestToken(page.request)
  const headers = { Authorization: `Bearer ${token}` }
  const suffix = `${Date.now()}_${Math.floor(Math.random() * 10000)}`
  const workflowId = `wf_ver_e2e_${suffix}`
  const version = seedConnectorRelease()

  const createWorkflow = await page.request.post('/api/workflows', {
    headers,
    data: {
      id: workflowId,
      name: 'Connector Version E2E',
      nodes: [
        { id: 'trigger', type: 'manual_trigger', parameters: {} },
        {
          id: 'hubspot_node',
          type: 'hubspot',
          connector_version: '1.0.0',
          parameters: { operation: 'list', object_type: 'contacts', limit: 5 },
          credentials: {},
        },
      ],
      connections: [{ source: 'trigger', target: 'hubspot_node' }],
      settings: {},
    },
  })
  expect(createWorkflow.status()).toBe(201)

  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)
  await page.goto('/integrations?tab=versions')

  await expect(page.getByRole('heading', { name: 'Installed connectors' })).toBeVisible({ timeout: 20000 })
  await expect(page.getByText('Update available').first()).toBeVisible({ timeout: 20000 })
  await expect(page.getByText('Installed v1.0.0')).toBeVisible()
  await expect(page.getByText(`Latest v${version}`)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Update now' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Remain on current version' })).toBeVisible()

  // Release notes modal.
  await page.getByRole('button', { name: 'Release notes' }).first().click()
  const notesDialog = page.getByRole('dialog', { name: new RegExp(`hubspot v${version.replaceAll('.', '\\.')} release notes`, 'i') })
  await expect(notesDialog).toBeVisible()
  await expect(notesDialog).toContainText('E2E connector update')
  await expect(notesDialog).toContainText('Changelog modal support')
  await notesDialog.getByRole('button', { name: 'Close release notes' }).click()
  await expect(notesDialog).toBeHidden()

  // Upgrade confirmation dialog shows version, impact and explicit options.
  await page.getByRole('button', { name: 'Update now' }).click()
  const upgradeDialog = page.getByRole('dialog', { name: new RegExp(`Upgrade hubspot to v${version.replaceAll('.', '\\.')}`, 'i') })
  await expect(upgradeDialog).toBeVisible()
  await expect(upgradeDialog).toContainText('Workflow impact')
  await expect(upgradeDialog).toContainText('Connector Version E2E')
  await expect(upgradeDialog.getByText('Also migrate selected workflows')).toBeVisible()

  await upgradeDialog.getByRole('button', { name: new RegExp(`Confirm upgrade to v${version.replaceAll('.', '\\.')}`) }).click()
  await expect(upgradeDialog).toBeHidden()

  const progress = page.getByRole('region', { name: 'Upgrade progress' })
  await expect(progress).toBeVisible({ timeout: 10000 })
  await expect(progress.getByText('Completed', { exact: false }).first()).toBeVisible({ timeout: 30000 })
  await expect(page.getByText(`Installed v${version}`).first()).toBeVisible({ timeout: 15000 })
  await expect(page.getByRole('button', { name: 'Roll back…' })).toBeVisible()

  // Installation-only upgrade must not rewrite workflow pins.
  const workflowResponse = await page.request.get(`/api/workflows/${workflowId}`, { headers })
  const workflow = (await workflowResponse.json()).data
  const hubspotNode = workflow.nodes.find((node: { type: string }) => node.type === 'hubspot')
  expect(hubspotNode.connector_version).toBe('1.0.0')
  expect(workflow.version).toBe(1)

  // Manual rollback restores the previous compatible version.
  await page.getByRole('button', { name: 'Roll back…' }).click()
  const rollbackDialog = page.getByRole('dialog', { name: /Roll back hubspot/i })
  await expect(rollbackDialog).toBeVisible()
  await rollbackDialog.getByRole('button', { name: 'Confirm rollback' }).click()
  await expect(rollbackDialog).toBeHidden()
  await expect(page.getByText('Installed v1.0.0').first()).toBeVisible({ timeout: 15000 })
  await expect(page.getByText('Rollback v' + version + ' → v1.0.0').first()).toBeVisible({ timeout: 15000 })
})
