/// <reference path="./global.d.ts" />
import { test, expect } from '@playwright/test';

const CONNECTORS = [
  // Major Enterprise Connectors
  'gmail', 'google_sheets', 'google_calendar', 'hubspot', 'salesforce',
  'slack', 'github', 'stripe', 'openai', 'postgres', 'jira', 'redis', 'supabase',
  // Core Flow, Logic, and Data Nodes
  'code', 'filter', 'if_condition', 'switch', 'wait', 'loop', 'data_table', 'set_variable', 'http_request',
];

async function setupUser(page: import('@playwright/test').Page) {
  const email = `conn_${Date.now()}_${Math.random().toString(36).slice(2, 6)}@example.com`;
  const password = 'P@ssword1';

  await page.request.post('/api/auth/register', {
    data: { email, password },
  });
  const loginRes = await page.request.post('/api/auth/login', {
    data: { email, password },
  });
  const { data: { token } } = await loginRes.json();

  await page.goto('/');
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token);
  await page.reload();
  await page.waitForLoadState('networkidle').catch(() => { });
  try {
    await page.waitForSelector('.canvas', { state: 'attached', timeout: 5000 });
  } catch {
    const listRes = await page.request.get('/api/workflows', {
      headers: { Authorization: `Bearer ${token}` },
    });
    const listJson = await listRes.json();
    let wfId = listJson.data?.[0]?.id;
    if (!wfId) {
      // New accounts start empty (no auto-created workflow).
      const createRes = await page.request.post('/api/workflows', {
        headers: { Authorization: `Bearer ${token}` },
        data: { name: 'My Workflow', nodes: [{ id: 'manual_1', type: 'manual_trigger', position: { x: 50, y: 100 } }] },
      });
      wfId = (await createRes.json()).data?.id;
    }
    if (wfId) {
      await page.goto(`/workflows/${wfId}`);
      await page.waitForLoadState('networkidle').catch(() => { });
    }
    await page.waitForSelector('.canvas', { state: 'attached', timeout: 30000 });
  }

  await page.waitForFunction(
    () => {
      const s = window.__wfStore?.getState();
      return s && !s.loading && s.workflow;
    },
    { timeout: 15000 },
  );
}

test('connector nodes: add + click + run do not crash', async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      // Filter out browser network status logs (e.g. 422 Unprocessable Entity when running unconfigured draft nodes)
      if (text.includes('Failed to load resource')) return;
      errors.push(`console.error: ${text}`);
    }
  });

  await setupUser(page);

  const nodeIds: string[] = [];
  for (let idx = 0; idx < CONNECTORS.length; idx++) {
    const type = CONNECTORS[idx];
    const nodeId = await page.evaluate(({ t, i }) => {
      const store = window.__wfStore.getState();
      const trigger = store.nodes.find((n) => n.data?.node?.type === 'manual_trigger');
      const baseX = trigger?.position?.x ?? 0;
      const baseY = trigger?.position?.y ?? 0;
      const id = store.addNode(t, { x: baseX + 240 + (i % 4) * 210, y: baseY + Math.floor(i / 4) * 110 });
      return id;
    }, { t: type, i: idx });

    expect(nodeId, `${type} node was added to store`).toBeTruthy();
    nodeIds.push(nodeId!);

    await page.waitForTimeout(100);
    await page.keyboard.press('Control+0');
    await page.waitForTimeout(200);

    const domCount = await page.evaluate(() => document.querySelectorAll('.rf-node').length);
    console.log(`[${type}] storeNodeId=${nodeId} domNodes=${domCount}`);

    await page.locator(`.react-flow__node[data-id="${nodeId}"] .rf-node`).click({ force: true });
    await page.waitForTimeout(150);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(100);
    await page.evaluate(() => window.__uiStore.getState().closeNodeEditor?.());
    await page.waitForTimeout(100);
  }

  await page.waitForTimeout(300);
  await page.evaluate(() => window.__wfStore.getState().save());
  await page.locator('button.primary--run, button[aria-label="Run workflow"]').first().click();
  await page.waitForTimeout(3000);

  await expect(page.locator('.canvas')).toBeAttached();
  expect(errors, `JS errors:\n${errors.join('\n')}`).toEqual([]);
});

const SECONDARY_CONNECTORS = [
  'asana', 'linear', 'notion', 'clickup', 'zendesk', 'sentry', 'resend',
  's3', 'pinecone', 'twilio', 'discord', 'msteams', 'outlook', 'mongodb',
  'mysql', 'airtable', 'shopify', 'trello', 'zoom', 'dynamics_crm',
  'merge', 'split', 'compare_datasets', 'date_time', 'csv_json_transform',
  'html_extract', 'xml_ops', 'markdown_text', 'text_splitter', 'item_lists',
  'token_manager', 'sub_workflow', 'noop',
];

test('productivity, devops, database, and logic nodes: add + click do not crash', async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      if (text.includes('Failed to load resource')) return;
      errors.push(`console.error: ${text}`);
    }
  });

  await setupUser(page);

  for (let idx = 0; idx < SECONDARY_CONNECTORS.length; idx++) {
    const type = SECONDARY_CONNECTORS[idx];
    const nodeId = await page.evaluate(({ t, i }) => {
      const store = window.__wfStore.getState();
      const trigger = store.nodes.find((n) => n.data?.node?.type === 'manual_trigger');
      const baseX = trigger?.position?.x ?? 0;
      const baseY = trigger?.position?.y ?? 0;
      return store.addNode(t, { x: baseX + 240 + (i % 4) * 210, y: baseY + Math.floor(i / 4) * 110 });
    }, { t: type, i: idx });

    expect(nodeId, `${type} node was added to store`).toBeTruthy();
    await page.waitForTimeout(80);
    await page.keyboard.press('Control+0');
    await page.waitForTimeout(180);

    const domCount = await page.evaluate(() => document.querySelectorAll('.rf-node').length);
    console.log(`[${type}] storeNodeId=${nodeId} domNodes=${domCount}`);

    await page.locator(`.react-flow__node[data-id="${nodeId}"] .rf-node`).click({ force: true });
    await page.waitForTimeout(100);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(50);
    await page.evaluate(() => window.__uiStore.getState().closeNodeEditor?.());
    await page.waitForTimeout(50);
  }

  await expect(page.locator('.canvas')).toBeAttached();
  expect(errors, `JS errors:\n${errors.join('\n')}`).toEqual([]);
});

