import { expect, type APIRequestContext } from '@playwright/test';
import { randomUUID } from 'node:crypto';

export async function createTestToken(request: APIRequestContext): Promise<string> {
  const account = { email: `audit_${randomUUID()}@example.com`, password: 'AuditPassword123!' };
  const registration = await request.post('/api/auth/register', { data: account });
  await expect(registration).toBeOK();
  const login = await request.post('/api/auth/login', { data: account });
  await expect(login).toBeOK();
  return (await login.json()).data.token;
}
