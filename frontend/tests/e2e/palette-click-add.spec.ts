/// <reference path="./global.d.ts" />
import { expect, test } from '@playwright/test'

/**
 * Regression: palette rows must be clickable to add nodes, not only draggable.
 */
test('clicking a node in the palette adds it to the canvas', async ({ page }) => {
  const email = `palette_click_${Date.now()}@example.com`
  const password = 'P@ssword1'

  await page.request.post('/api/auth/register', { data: { email, password } })
  const loginRes = await page.request.post('/api/auth/login', { data: { email, password } })
  const { data: { token } } = await loginRes.json()

  const created = await page.request.post('/api/workflows', {
    headers: { Authorization: `Bearer ${token}` },
    data: { name: `Palette Click ${Date.now()}`, nodes: [], connections: [], settings: {} },
  })
  const workflowId = (await created.json()).data.id

  await page.goto('/')
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token)
  await page.goto(`/workflows/${workflowId}`)
  await page.waitForSelector('.canvas', { state: 'attached', timeout: 30000 })

  await page.getByRole('button', { name: 'Open nodes palette' }).click()
  await page.getByPlaceholder('Search nodes...').fill('Set / Edit Data')
  await page.locator('.node-palette').filter({ hasText: 'Set / Edit Data' }).first().click()

  await page.waitForFunction(() => {
    const s = window.__wfStore?.getState()
    return s && s.nodes.length === 1
  }, { timeout: 10000 })

  const state = await page.evaluate(() => {
    const s = window.__wfStore.getState()
    return {
      count: s.nodes.length,
      type: s.nodes[0]?.data?.node?.type,
      id: s.nodes[0]?.id,
      selected: window.__uiStore?.getState()?.selectedNodeId,
    }
  })
  expect(state.count).toBe(1)
  expect(state.type).toBe('set_data')
  expect(state.selected).toBe(state.id)
})
