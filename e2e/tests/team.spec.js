// The owner's control over the team, in a real browser on a phone-sized
// screen: each person's role and rights, and out of the team, right on
// their row - and one taken out cannot switch back in; and what a person of
// the team sees of the company under Акаунт. Invented people only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, businessDay, signIn } = require('./helpers');

const PASSWORD = 'Passw0rd1';

test.beforeEach(async ({ context }) => {
  // The app checks the connection against an outside address: answered here.
  await context.route(/generate_204|connectivitycheck|captive/, (route) => route.fulfill({ status: 204, body: '' }));
});

// The first start: one question, then a short tour - skipped.
async function pastFirstStart(page) {
  for (let i = 0; i < 12; i += 1) {
    let tapped = false;
    for (const label of ['Пропусни', 'Разбрах', 'Напред', 'Готово']) {
      const button = page.getByText(label, { exact: true });
      if (await button.count()) {
        await button.first().click();
        tapped = true;
        await page.waitForTimeout(400);
        break;
      }
    }
    if (!tapped) return;
  }
}

test('the owner changes a role and takes a person out of the team', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const ownerEmail = `ekip.${stamp}@example.com`;
  const owner = await (await request.post('/api/auth/register', {
    data: { email: ownerEmail, password: PASSWORD, name: 'Собственик Проба' },
  })).json();
  const headers = { Authorization: `Bearer ${owner.session_token}` };
  const card = await (await request.post('/api/employees', { headers, data: { name: 'Иван Проба' } })).json();
  const staffEmail = `ivan.${stamp}@example.com`;
  const invited = await (await request.post('/api/invitations', {
    headers, data: { email: staffEmail, role: 'staff', employee_id: card.id },
  })).json();
  const staff = await (await request.post('/api/auth/register', {
    data: { email: staffEmail, password: PASSWORD, name: 'Иван Проба', invitation_code: invited.invitation.code },
  })).json();
  const staffHeaders = { Authorization: `Bearer ${staff.session_token}` };

  await page.goto('/login');
  await page.getByPlaceholder('Имейл', { exact: true }).fill(ownerEmail);
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Главна', { exact: true }).first()).toBeVisible();
  await pastFirstStart(page);
  await page.goto('/users-management');

  // The level, right from the row.
  await page.getByLabel('Роля и права: Иван Проба').click();
  await page.getByText('Мениджър', { exact: true }).last().click();
  await page.getByText('Запази промените', { exact: true }).last().click();
  await expect.poll(async () => (await (await request.get('/api/auth/me', { headers: staffHeaders })).json()).role).toBe('manager');

  // Out of the team in one step, right from the row.
  await page.getByLabel('Премахни от екипа: Иван Проба').click();
  await page.getByText('Премахни от екипа', { exact: true }).last().click();
  await expect(page.getByText('Иван Проба', { exact: true })).toHaveCount(0);
  const me = await (await request.get('/api/auth/me', { headers: staffHeaders })).json();
  expect(me.company_id ?? null).toBeNull();
  // And no way back in through the company switcher.
  const back = await request.post('/api/companies/switch', { headers: staffHeaders, data: { company_id: owner.user.company_id } });
  expect(back.status()).toBe(403);
  expect(errors).toEqual([]);
});

test('a person of the team sees what is theirs under Акаунт', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const owner = await (await request.post('/api/auth/register', {
    data: { email: `firma.${stamp}@example.com`, password: PASSWORD, name: 'Собственик Проба' },
  })).json();
  const headers = { Authorization: `Bearer ${owner.session_token}` };
  await request.put('/api/company', { headers, data: { name: 'Фирма Проба ООД' } });
  const staffEmail = `mila.${stamp}@example.com`;
  const invited = await (await request.post('/api/invitations', { headers, data: { email: staffEmail, role: 'staff' } })).json();
  await request.post('/api/auth/register', {
    data: { email: staffEmail, password: PASSWORD, name: 'Мила Проба', invitation_code: invited.invitation.code },
  });

  await page.goto('/login');
  await page.getByPlaceholder('Имейл', { exact: true }).fill(staffEmail);
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Акаунт', { exact: true }).first()).toBeVisible();
  await pastFirstStart(page);
  await page.goto('/profile');

  // The company by name - one company, so nothing to switch to or add.
  await expect(page.getByText('Фирма Проба ООД', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Смяна на фирма')).toHaveCount(0);
  // The calendar as it is for them; no reports with nothing in them, no VAT.
  await expect(page.getByText('Вашите смени и отпуски, празници и рождени дни', { exact: true })).toBeVisible();
  await expect(page.getByText('История и справки', { exact: true })).toHaveCount(0);
  await expect(page.getByText(/ДДС/)).toHaveCount(0);
  expect(errors).toEqual([]);
});

// Locked out of the account - the password forgotten, the email lost: the
// owner gives the person a new account from their card. The new account,
// made before on its own, signs in from the link and is the same person,
// the shifts with them; the team still has one of them.
test('a person locked out of their account gets a new one and keeps their shifts', async ({ page, request, browser }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const ownerEmail = `zakluchen.${stamp}@example.com`;
  const oldEmail = `mila.stara.${stamp}@example.com`;
  const newEmail = `mila.nova.${stamp}@example.com`;
  const owner = await (await request.post('/api/auth/register', {
    data: { email: ownerEmail, password: PASSWORD, name: 'Радка Собственикова' },
  })).json();
  const headers = { Authorization: `Bearer ${owner.session_token}` };
  const invited = await (await request.post('/api/invitations', { headers, data: { email: oldEmail, role: 'staff' } })).json();
  const old = await (await request.post('/api/auth/register', {
    data: { email: oldEmail, password: PASSWORD, name: 'Мила Примерова', invitation_code: invited.invitation.code },
  })).json();
  await request.get('/api/employees?active_only=true', { headers });
  const shift = await request.post('/api/schedule/shifts', {
    headers, data: { user_id: old.user.user_id, date: businessDay(0), start_time: '08:00', end_time: '16:00' },
  });
  expect(shift.ok()).toBeTruthy();
  const fresh = await (await request.post('/api/auth/register', {
    data: { email: newEmail, password: PASSWORD, name: 'Мила Примерова' },
  })).json();

  await signIn(page, ownerEmail);
  await page.goto('/users-management');
  await page.getByText('Мила Примерова', { exact: true }).first().click();
  await page.getByText('Не може да влезе в профила си?', { exact: true }).click();
  await page.getByLabel('Новият имейл', { exact: true }).fill(newEmail);
  await page.getByText('Създай покана', { exact: true }).last().click();
  await expect(page.getByText('Поканата е създадена!', { exact: true })).toBeVisible();
  // The code in the window just made (the waiting invitation in the list behind it shows it too).
  const code = ((await page.getByTestId('invitation-code').textContent()) || '').replace('Код:', '').trim();
  expect(code).toMatch(/^[A-Z0-9]{8}$/);

  // Мила, with her new account, from the link.
  const context = await browser.newContext();
  await answerConnectionChecks(context);
  const mila = await context.newPage();
  mila.on('pageerror', (e) => errors.push(String(e)));
  await mila.goto(`/login?code=${code}`);
  await expect(mila.getByText(/Вече имате профил/)).toBeVisible();
  await mila.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await mila.getByText('Вход', { exact: true }).last().click();
  await expect(mila.getByText('Акаунт', { exact: true }).first()).toBeVisible();
  const me = await mila.evaluate(async () => (await fetch('/api/auth/me', { credentials: 'include' })).json());
  expect(me.company_id).toBe(owner.user.company_id);
  await mila.goto('/work-schedule');
  await expect(mila.getByText('08:00–16:00', { exact: true })).toHaveCount(1);

  // The team: one Мила, signing in with the new account.
  const team = (await (await request.get('/api/employees?active_only=true', { headers })).json())
    .filter((p) => p.name === 'Мила Примерова');
  expect(team.map((p) => p.linked_user_id)).toEqual([fresh.user.user_id]);
  await context.close();
  expect(errors).toEqual([]);
});
