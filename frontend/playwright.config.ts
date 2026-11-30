import { defineConfig, devices } from '@playwright/test';
import { existsSync } from 'node:fs';
import { join } from 'node:path';

const uiURL = 'http://127.0.0.1:15173';
const apiURL = 'http://127.0.0.1:18000';
const root = join(import.meta.dirname, '..');
const venvPython = join(root, '.venv', 'Scripts', 'python.exe');
const backendPython = existsSync(venvPython) ? venvPython : 'python';

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/*.spec.ts',
  testIgnore: ['**/node_modules/**', '**/src/**', '**/*.test.js', '**/*.test.ts', '**/workflowStore.test.js', '**/src/stores/**'],
  timeout: 60000,
  retries: 2,
  use: {
    baseURL: uiURL,
    trace: 'on-first-retry',
  },
  webServer: [
    {
      command: `"${backendPython}" ../frontend/tests/e2e/serve_backend.py`,
      cwd: join(root, 'backend'),
      url: `${apiURL}/api/health`,
      reuseExistingServer: false,
      env: {
        SAFE_HTTP_ALLOWED_HOSTS: '127.0.0.1',
        SAFE_HTTP_ALLOWED_PORTS: '18181,18182',
        PUBLIC_URL: uiURL,
        CORS_ORIGINS: uiURL,
        RATE_LIMIT_ENABLED: 'false',
        QUEUE_BACKEND: 'db',
        QUEUE_EMBEDDED_CONSUMER: 'true',
      },
      timeout: 120000,
    },
    {
      command: 'node node_modules/vite/bin/vite.js --port 15173 --strictPort',
      env: { FLOWSMITH_DEV_API_URL: apiURL },
      url: uiURL,
      reuseExistingServer: false,
      timeout: 120000,
    },
    {
      command: 'node tests/e2e/stub-server.mjs',
      url: 'http://127.0.0.1:18181/health',
      reuseExistingServer: false,
      timeout: 30000,
    },
    {
      command: 'node tests/e2e/enterprise-stub-server.mjs',
      url: 'http://127.0.0.1:18182/api/health',
      reuseExistingServer: false,
      timeout: 30000,
    },
  ],
  reporter: [['html', { open: 'never' }], ['list']],
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],
});