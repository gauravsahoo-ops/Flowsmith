/// <reference path="./global.d.ts" />
import { test, expect } from '@playwright/test';

// Node-level AI Assist: the three suggestion surfaces must call the real API
// contract, apply/insert only after an explicit click, and never persist the
// workflow on their own. AI responses are intercepted so the test is
// deterministic and does not need an LLM provider.

const MAPPING_RESPONSE = {
  data: {
    ok: true,
    mapping: { url: '{{ $json.target_url }}' },
    explanation: 'Mapped the upstream target URL.',
    issues: [],
    source_fields: [
      { node_id: 'trigger', path: 'target_url', type: 'str', sample: 'https://example.com' },
    ],
  },
};

const EXPRESSION_RESPONSE = {
  data: {
    ok: true,
    expression: '{{ $json.company | upper }}',
    preview_value: 'ACME',
    explanation: 'Upper-cases the company name.',
    issues: [],
  },
};

const CONFIG_RESPONSE = {
  data: {
    ok: true,
    parameters: { method: 'POST', url: 'https://api.example.com/orders' },
    explanation: 'Configured a POST to the orders endpoint.',
    issues: [],
  },
};

async function nodeParameters(page, nodeId: string) {
  return page.evaluate((id) => {
    const row = window.__wfStore?.getState().nodes.find((n) => n.id === id);
    return row?.data?.node?.parameters || null;
  }, nodeId);
}

test('node AI assist applies suggestions only on explicit user action', async ({ page }) => {
  const email = `ai_assist_${Date.now()}@example.com`;
  const password = 'P@ssword1';
  const api = page.request;

  await api.post('/api/auth/register', { data: { email, password } });
  const loginRes = await api.post('/api/auth/login', { data: { email, password } });
  const { data: { token } } = await loginRes.json();
  const h = { Authorization: `Bearer ${token}` };

  const wfId = `wf_e2e_ai_assist_${Date.now()}`;
  const created = await api.post('/api/workflows', {
    headers: h,
    data: {
      id: wfId,
      name: 'E2E AI Assist',
      nodes: [
        { id: 'trigger', type: 'manual_trigger', parameters: {}, position: { x: 0, y: 0 } },
        {
          id: 'http',
          type: 'http_request',
          parameters: { url: 'https://example.com/old', method: 'GET' },
          position: { x: 300, y: 0 },
        },
      ],
      connections: [{ source: 'trigger', target: 'http' }],
      settings: {},
    },
  });
  if (!created.ok()) {
    throw new Error(`create failed ${created.status()} ${JSON.stringify(await created.json())}`);
  }

  await page.route('**/api/ai/suggest-mapping', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MAPPING_RESPONSE) })
  );
  await page.route('**/api/ai/suggest-expression', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(EXPRESSION_RESPONSE) })
  );
  await page.route('**/api/ai/suggest-node-config', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(CONFIG_RESPONSE) })
  );

  await page.goto('/');
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token);
  await page.reload();
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.goto(`/workflows/${wfId}`);
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForFunction(
    () => {
      const s = window.__wfStore?.getState();
      return s && !s.loading && s.workflow;
    },
    { timeout: 15000 }
  );

  await page.evaluate(async (id) => {
    await window.__wfStore.getState().load(id);
  }, wfId);
  await page.evaluate(() => window.__uiStore.getState().openNodeEditor?.('http'));
  await page.waitForSelector('.node-editor-modal, .node-editor-overlay', { timeout: 15000 });

  await page.locator('.naa-header').click();
  await expect(page.locator('.naa-body')).toBeVisible();

  // 1. Field mapping: apply only after review.
  await page.fill('#naa-mapping-intent', 'map the target URL');
  await page.getByRole('button', { name: 'Suggest mapping' }).click();
  await expect(page.locator('.naa-explanation')).toHaveText('Mapped the upstream target URL.');
  await page.getByRole('button', { name: 'Apply mapping' }).click();
  await expect(page.locator('.naa-notice')).toContainText('Mapping applied');
  await expect.poll(async () => (await nodeParameters(page, 'http'))?.url).toBe('{{ $json.target_url }}');

  // 2. Expression: insert into the last focused parameter field.
  const urlInput = page
    .locator('.mapping-field label.text-field')
    .filter({ hasText: /^URL/ })
    .locator('input')
    .first();
  await urlInput.fill('');
  await urlInput.focus();
  await page.getByRole('tab', { name: 'Expression' }).click();
  await page.fill('#naa-expression-description', 'uppercase the company name');
  await page.getByRole('button', { name: 'Suggest expression' }).click();
  await expect(page.locator('.naa-expression-block')).toContainText('{{ $json.company | upper }}');
  await page.getByRole('button', { name: 'Insert expression' }).click();
  await expect.poll(async () => (await nodeParameters(page, 'http'))?.url).toBe('{{ $json.company | upper }}');

  // 3. Node configuration: merge suggested parameters.
  await page.getByRole('tab', { name: 'Configure' }).click();
  await page.fill('#naa-config-intent', 'POST to the orders endpoint');
  await page.getByRole('button', { name: 'Suggest parameters' }).click();
  await expect(page.locator('.naa-parameters')).toContainText('https://api.example.com/orders');
  await page.getByRole('button', { name: 'Apply parameters' }).click();
  await expect.poll(async () => (await nodeParameters(page, 'http'))?.method).toBe('POST');
  await expect.poll(async () => (await nodeParameters(page, 'http'))?.url).toBe('https://api.example.com/orders');

  // Nothing was persisted by the assist surfaces themselves.
  const saved = await api.get(`/api/workflows/${wfId}`, { headers: h });
  const savedJson = await saved.json();
  const savedHttp = savedJson.data.nodes.find((n: { id: string }) => n.id === 'http');
  expect(savedHttp.parameters.url).toBe('https://example.com/old');
  expect(savedHttp.parameters.method).toBe('GET');
});
