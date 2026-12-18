// An employee's way in, in a real browser on a phone-sized screen: the
// owner invites a person of the team and sends the link; the person opens
// it, sees whose invitation it is with their email already in, chooses a
// password and is in the team. An email that already has an account (a
// code that once did not work made it one) signs in instead and joins -
// and its unused company does not stay behind. Invented people only.
const { test, expect } = require('@playwright/test');

const PASSWORD = 'Passw0rd1';

test.beforeEach(async ({ context }) => {
  // The app checks the connection against an outside address: answered here.
  await context.route(/generate_204|connectivitycheck|captive/, (route) => route.fulfill({ status: 204, body: '' }));
});

// Asked from inside the page, with its own sign-in - as the app asks.
async function fromPage(page, path) {
  return page.evaluate(async (url) => (await fetch(url, { credentials: 'include' })).json(), path);
}

async function ownerWithInvitation(request, stamp, invitedEmail) {
  const owner = await (await request.post('/api/auth/register', {
    data: { email: `pokana.${stamp}@example.com`, password: PASSWORD, name: 'Собственик Проба' },
  })).json();
  const headers = { Authorization: `Bearer ${owner.session_token}` };
  expect((await request.put('/api/company', { headers, data: { name: 'Проба Екип ООД' } })).ok()).toBeTruthy();
  const person = await (await request.post('/api/employees', { headers, data: { name: 'Служител Проба' } })).json();
  const made = await request.post('/api/invitations', { headers, data: { email: invitedEmail, role: 'staff', employee_id: person.id } });
  expect(made.ok()).toBeTruthy();
  const link = new URL((await made.json()).invitation.link);
  // The link opens the sign-up with the code in it.
  expect(link.pathname).toBe('/login');
  return { companyId: owner.user.company_id, code: link.searchParams.get('code') };
}

test('a new employee gets in with the link and a password', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const email = `slujitel.${stamp}@example.com`;
  const { companyId, code } = await ownerWithInvitation(request, stamp, email);

  await page.goto(`/login?code=${code}`);
  await expect(page.getByText('Покана от Проба Екип ООД', { exact: true })).toBeVisible();
  await expect(page.getByPlaceholder('Имейл', { exact: true })).toHaveValue(email);
  await expect(page.getByPlaceholder('Име', { exact: true })).toHaveValue('Служител Проба');
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Регистрация', { exact: true }).last().click();
  await expect(page.getByText('Акаунт', { exact: true }).first()).toBeVisible();

  const me = await fromPage(page, '/api/auth/me');
  expect(me.company_id).toBe(companyId);
  expect(me.role).toBe('staff');
  expect(errors).toEqual([]);
});

test('an email with an account signs in from the link and joins', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const email = `veche.ima.${stamp}@example.com`;
  // An account made before, in a company of its own.
  const before = await request.post('/api/auth/register', { data: { email, password: PASSWORD, name: 'Петър Проба' } });
  expect(before.ok()).toBeTruthy();
  const { companyId, code } = await ownerWithInvitation(request, stamp, email);

  await page.goto(`/login?code=${code}`);
  await expect(page.getByText(/Вече имате профил/)).toBeVisible();
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Акаунт', { exact: true }).first()).toBeVisible();

  const me = await fromPage(page, '/api/auth/me');
  expect(me.company_id).toBe(companyId);
  expect(me.role).toBe('staff');
  const memberships = await fromPage(page, '/api/companies/memberships');
  expect(memberships.map((m) => m.company_id)).toEqual([companyId]);
  expect(errors).toEqual([]);
});
