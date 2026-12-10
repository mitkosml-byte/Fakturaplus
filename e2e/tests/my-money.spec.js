// „Моите пари“ in a real browser on a phone-sized screen: a person of the
// team opens their own space, gives their income, records a spending in two
// taps and sees what is free until the pay - and the owner does not see it.
// Invented people only.
const { test, expect } = require('@playwright/test');

const PASSWORD = 'Passw0rd1';

test.beforeEach(async ({ context }) => {
  // The app checks the connection against an outside address: answered here.
  await context.route(/generate_204|connectivitycheck|captive/, (route) => route.fulfill({ status: 204, body: '' }));
});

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

test('a person keeps their own money, and only they see it', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const stamp = Date.now();
  const owner = await (await request.post('/api/auth/register', {
    data: { email: `pari.${stamp}@example.com`, password: PASSWORD, name: 'Собственик Проба' },
  })).json();
  const headers = { Authorization: `Bearer ${owner.session_token}` };
  const email = `vesi.${stamp}@example.com`;
  const invited = await (await request.post('/api/invitations', { headers, data: { email, role: 'staff' } })).json();
  await request.post('/api/auth/register', {
    data: { email, password: PASSWORD, name: 'Веси Проба', invitation_code: invited.invitation.code },
  });

  await page.goto('/login');
  await page.getByPlaceholder('Имейл', { exact: true }).fill(email);
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Акаунт', { exact: true }).first()).toBeVisible();
  await pastFirstStart(page);
  await page.goto('/profile');
  await page.getByText('Моите пари', { exact: true }).first().click();

  await expect(page.getByText('Колко получавате на месец?', { exact: true })).toBeVisible();
  await page.getByLabel('Сума на месец, €').fill('1000');
  await page.getByText('Запази', { exact: true }).click();
  const left = page.getByTestId('my-money-left');
  await expect(left).toHaveText(/1\s000,00\s€/);

  // Two taps: the amount, then the envelope.
  await page.getByLabel('Разход').click();
  await page.getByLabel('Сума, €').fill('12,50');
  await page.getByText('Храна', { exact: true }).last().click();
  await expect(left).toHaveText(/987,50\s€/);

  // The owner has their own space - never this person's.
  const theirs = await (await request.get('/api/my-money', { headers })).json();
  expect(theirs.started).toBe(false);
  expect(theirs.entries).toEqual([]);
  expect(errors).toEqual([]);
});
