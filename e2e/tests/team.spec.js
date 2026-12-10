// The owner's control over the team, in a real browser on a phone-sized
// screen: each person's role and rights, and out of the team, right on
// their row - and one taken out cannot switch back in; and what a person of
// the team sees of the company under Акаунт. Invented people only.
const { test, expect } = require('@playwright/test');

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
