/// <reference path="./global.d.ts" />
import { test, expect } from '@playwright/test';

test('delete workflow: confirm dialog, disappears from list, leaves empty state', async ({ page }) => {
  // 1. Register a new user via API
  const email = `del_${Date.now()}@example.com`;
  const password = 'P@ssword1';

  await page.request.post('/api/auth/register', {
    data: { email, password },
  });

  const loginRes = await page.request.post('/api/auth/login', {
    data: { email, password },
  });
  const { data: { token } } = await loginRes.json();
  const auth = { Authorization: `Bearer ${token}` };

  // 2. A new account starts empty; create the workflow this test will delete.
  const created = await page.request.post('/api/workflows', {
    headers: auth,
    data: {
      name: 'My Workflow',
      nodes: [{ id: 'manual_1', type: 'manual_trigger', position: { x: 50, y: 100 } }],
      connections: [],
      settings: {},
    },
  });
  const initial = (await created.json()).data;

  // 3. Open the list with the session token
  await page.goto('/');
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token);
  await page.goto('/workflows');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForSelector('button[aria-label="More actions"]', { timeout: 15000 });

  // Dismissing the confirmation keeps the workflow
  await page.locator('button[aria-label="More actions"]').first().click();
  await page.locator('button:has-text("Delete")').click();
  await page.locator('button:has-text("Cancel")').click();
  await page.waitForTimeout(300);

  // 4. Confirming deletes it
  await page.locator('button[aria-label="More actions"]').first().click();
  await page.locator('button:has-text("Delete")').click();
  await page.locator('.confirm-dialog-actions button:has-text("Delete"), .modal-actions button:has-text("Delete"), button:has-text("Delete")').last().click();

  await page.waitForFunction(() => {
    const s = window.__wfStore?.getState();
    return s && !s.loading && !s.workflow;
  }, { timeout: 15000 });

  // 5. The list shows the empty state; deleting the last workflow must not
  //    silently create a replacement.
  await expect(page.locator('.empty-title')).toHaveText('Create your first automated workflow', { timeout: 15000 });

  const deleted = await page.request.get(`/api/workflows/${initial.id}`, { headers: auth });
  expect(deleted.status()).toBe(404);
  const list = await page.request.get('/api/workflows', { headers: auth });
  expect((await list.json()).data).toEqual([]);

  // 6. Refresh: the empty state persists and nothing is auto-created.
  await page.reload();
  await page.waitForLoadState('networkidle').catch(() => {});
  await expect(page.locator('.empty-title')).toHaveText('Create your first automated workflow', { timeout: 15000 });
  const afterRefresh = await page.request.get('/api/workflows', { headers: auth });
  expect((await afterRefresh.json()).data).toEqual([]);
});
