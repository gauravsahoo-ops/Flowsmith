import { test, expect } from '@playwright/test';
import { createTestToken } from './auth';


test('AI Builder 3-column UI audit and visual verification', async ({ page }) => {
  const token = await createTestToken(page.request);

  // 2. Set token and navigate to AI Builder tab
  await page.goto('/');
  await page.evaluate((t) => localStorage.setItem('mat_token', t), token);

  await page.goto('/ai?tab=builder');
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(1500);

  // 3. Verify AI Builder Console elements
  await expect(page.locator('text=Natural Language Requirements')).toBeVisible({ timeout: 10000 });
  await expect(page.locator('text=6-Stage Validation Pipeline')).toBeVisible();
  await expect(page.locator('text=Simulation Runner')).toBeVisible();

  // 4. Take full-page screenshot of the 3-column AI Builder Console
  await page.screenshot({ path: test.info().outputPath('ai_builder_3_column_console.png'), fullPage: true });

  // 5. Verify Mode Switching
  await page.locator('button', { hasText: /^Modify$/i }).click();
  await page.waitForTimeout(500);

  await page.locator('button', { hasText: /^Repair$/i }).click();
  await page.waitForTimeout(500);

  // Return to build mode
  await page.locator('button', { hasText: /^Build$/i }).click();
  await page.waitForTimeout(500);

  // Take screenshot of interactive modes
  await page.screenshot({ path: test.info().outputPath('ai_builder_modes_verified.png'), fullPage: true });
});
