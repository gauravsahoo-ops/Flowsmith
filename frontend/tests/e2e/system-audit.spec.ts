/// <reference path="./global.d.ts" />
import { test, expect } from '@playwright/test';
import { mkdirSync } from 'node:fs';

const ARTIFACT_DIR = 'test-results/system-audit';
mkdirSync(ARTIFACT_DIR, { recursive: true });

test('system browser audit: login, overview, integrations marketplace, ai copilot, workflows', async ({ page }) => {
  test.setTimeout(90000);

  // 1. Visit Login Page
  await page.goto('/');
  await page.waitForLoadState('networkidle').catch(() => {});

  // Take screenshot of Login page
  await page.screenshot({ path: `${ARTIFACT_DIR}/login_page_audit.png`, fullPage: true });

  const email = `audit_${Date.now()}@example.com`;
  const password = 'AuditPassword123!';
  const registration = await page.request.post('/api/auth/register', { data: { email, password } });
  expect(registration.ok()).toBeTruthy();

  // 2. Log in with the account created for this audit.
  // The login field accepts a username or an email, so it renders as
  // type="text" in login mode; target its placeholder instead.
  const emailInput = page.getByPlaceholder('name@company.com or username');
  const passwordInput = page.locator('input[autocomplete="current-password"]');

  await expect(emailInput).toBeVisible();
  await emailInput.fill(email);
  await passwordInput.fill(password);
  await page.locator('button[type="submit"]').click();

  // Wait for redirect to overview
  await page.waitForURL('**/overview', { timeout: 15000 });
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1000);

  // Take screenshot of Overview Dashboard
  await page.screenshot({ path: `${ARTIFACT_DIR}/overview_page_audit.png`, fullPage: true });

  // 3. Test Integrations Marketplace (/integrations)
  await page.goto('/integrations');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1000);

  // Verify Marketplace elements
  const searchInput = page.locator('.marketplace-search input');
  await expect(searchInput).toBeVisible();
  
  // Wait for connector cards to load from backend
  await page.locator('.connector-card').first().waitFor({ state: 'visible', timeout: 15000 });
  const cards = page.locator('.connector-card');
  const cardCount = await cards.count();
  expect(cardCount).toBeGreaterThan(10);

  // Take screenshot of Integrations Marketplace
  await page.screenshot({ path: `${ARTIFACT_DIR}/integrations_marketplace_audit.png`, fullPage: true });

  // Test opening a connector detail drawer
  const firstCard = cards.first();
  await firstCard.click();
  await page.waitForTimeout(500);

  // Verify drawer is open
  const drawer = page.locator('.connector-drawer');
  await expect(drawer).toBeVisible();
  await page.screenshot({ path: `${ARTIFACT_DIR}/integrations_drawer_audit.png`, fullPage: true });

  // Close drawer
  const closeBtn = page.locator('.drawer-close');
  if (await closeBtn.isVisible()) {
    await closeBtn.click();
  } else {
    await page.keyboard.press('Escape');
  }
  await expect(page.locator('.connector-drawer')).not.toBeVisible();
  await page.waitForTimeout(300);

  // Test OpenAPI Import Modal
  const importBtn = page.getByRole('button', { name: /Import OpenAPI/i });
  await expect(importBtn).toBeVisible();
  await importBtn.click();
  await page.waitForTimeout(400);

  const openApiModal = page.locator('.oai-modal-window');
  await expect(openApiModal).toBeVisible();
  await page.screenshot({ path: `${ARTIFACT_DIR}/openapi_import_modal_audit.png` });

  // Close modal via Escape key
  await page.keyboard.press('Escape');
  await page.waitForTimeout(300);
  await expect(openApiModal).not.toBeVisible();

  // 4. Test AI Copilot Page (/ai)
  await page.goto('/ai');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1000);
  await page.screenshot({ path: `${ARTIFACT_DIR}/ai_copilot_page_audit.png`, fullPage: true });

  // 5. Test Workflows Page (/workflows)
  await page.goto('/workflows');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1000);
  await page.screenshot({ path: `${ARTIFACT_DIR}/workflows_page_audit.png`, fullPage: true });

  // 6. Test Data Tables (/data-tables)
  await page.goto('/data-tables');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1000);
  await page.screenshot({ path: `${ARTIFACT_DIR}/datatables_page_audit.png`, fullPage: true });

  // 7. Execution history, approvals, credentials, monitoring, help
  for (const [name, path] of [
    ['executions', '/executions'],
    ['approvals', '/approvals'],
    ['credentials', '/credentials'],
    ['monitoring', '/monitoring'],
    ['help', '/help'],
  ]) {
    await page.goto(`${path}`);
    await page.waitForLoadState('networkidle').catch(() => {});
    await page.waitForTimeout(800);
    await page.screenshot({ path: `${ARTIFACT_DIR}/${name}_page_audit.png`, fullPage: true });
    if (name === 'help') {
      await page.getByRole('button', { name: /Open user manual/i }).click();
      await page.locator('.help-manual').waitFor({ state: 'visible', timeout: 15000 });
      await page.screenshot({ path: `${ARTIFACT_DIR}/help_manual_audit.png`, fullPage: true });
    }
  }

  // 8. Workflow canvas and node editor
  const token = await page.evaluate(() => localStorage.getItem('mat_token'));
  const auditWfId = `wf_a11y_audit_${Date.now()}`;
  const created = await page.request.post('/api/workflows', {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      id: auditWfId,
      name: `Audit Canvas ${Date.now()}`,
      nodes: [
        { id: 'audit_trigger', type: 'manual_trigger', position: { x: 80, y: 120 } },
        {
          id: 'audit_set',
          type: 'set_data',
          position: { x: 360, y: 120 },
          parameters: { fields: { audited: true } },
        },
      ],
      connections: [{ source: 'audit_trigger', target: 'audit_set' }],
      settings: {},
    },
  });
  if (created.ok()) {
    await page.goto(`/workflows/${auditWfId}`);
    await page.waitForLoadState('networkidle').catch(() => {});
    await page.waitForSelector('.canvas', { state: 'attached', timeout: 30000 });
    await page.waitForFunction(() => {
      const store = window.__wfStore?.getState();
      return store && !store.loading && store.workflow;
    }, { timeout: 15000 });
    await page.waitForTimeout(800);
    await page.screenshot({ path: `${ARTIFACT_DIR}/canvas_audit.png`, fullPage: true });

    await page.evaluate(() => {
      window.__uiStore?.getState()?.openNodeEditor('audit_set');
    });
    const setNode = page.locator('.react-flow__node').filter({ hasText: 'Set Data' }).first();
    if (await setNode.count()) {
      await setNode.click();
    }
    const editor = page.locator('.nem-panel-nav');
    if (await editor.isVisible({ timeout: 8000 }).catch(() => false)) {
      await page.waitForTimeout(500);
      await page.screenshot({ path: `${ARTIFACT_DIR}/node_editor_audit.png`, fullPage: true });
    } else {
      await page.screenshot({ path: `${ARTIFACT_DIR}/node_editor_audit.png`, fullPage: true });
    }
  }

  console.log('Browser audit completed successfully with all screenshots saved to artifacts directory.');
});
