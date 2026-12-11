// Pay, in a real browser on a phone-sized screen: a person added to the
// team with a monthly pay, the month worked out on the payroll - gross, what
// is held back, net, the employer's part - and kept as the month's staff
// cost; and one paid by the hour, their month from the hours in the
// schedule. The amounts follow the year's rates, so they are read, not
// fixed here. Invented people only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn, businessDay } = require('./helpers');

test.beforeEach(async ({ context }) => {
  await answerConnectionChecks(context);
});

// "1 783,80 €" -> 1783.8 (money is written with a no-break space).
const amountAfter = (text, label) => {
  const found = text.match(new RegExp(`${label}\\s*[-+]?\\s*([\\d\\s\\u00a0]+,\\d{2})\\s*€`));
  return found ? Number(found[1].replace(/[\s ]/g, '').replace(',', '.')) : null;
};

test("a person with a monthly pay is on the month's payroll", async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email } = await openAccount(request, 'zaplata');
  await signIn(page, email);

  await page.goto('/users-management?add=1');
  await page.getByPlaceholder('Име на служителя').fill('Иван Пробов');
  await page.getByText('Със заплата', { exact: true }).click();
  await page.getByPlaceholder('Брутна заплата').fill('1500');
  await page.getByText('Добави в екипа', { exact: true }).click();
  await expect(page.getByText('Иван Пробов е в екипа')).toBeVisible();

  await page.goto('/payroll');
  await expect(page.getByText('Иван Пробов', { exact: true }).first()).toBeVisible();
  await page.getByText('Начисли за месеца', { exact: true }).first().click();
  await expect(page.getByText('Нетно за получаване', { exact: true })).toBeVisible();
  const sheet = await page.locator('body').innerText();
  const gross = amountAfter(sheet, 'Брутно възнаграждение');
  const net = amountAfter(sheet, 'Нетно за получаване');
  const cost = amountAfter(sheet, 'Общ разход за работодателя');
  expect(gross).toBe(1500);
  expect(net).toBeGreaterThan(0);
  expect(net).toBeLessThan(gross);
  expect(cost).toBeGreaterThan(gross);

  // Kept: the month's staff cost is the employer's whole cost.
  await page.getByText('Запази', { exact: true }).last().click();
  await expect.poll(async () => amountAfter(await page.locator('body').innerText(), 'Общ разход за персонал този месец')).toBe(cost);
  expect(errors).toEqual([]);
});

test('a person paid by the hour: the month from the hours in the schedule', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email, headers } = await openAccount(request, 'nachas');
  await signIn(page, email);

  // Added by the hour, at 10,00 € gross.
  await page.goto('/users-management?add=1');
  await page.getByPlaceholder('Име на служителя').fill('Петя Почасова');
  await page.getByText('Със заплата', { exact: true }).click();
  await page.getByText('На час', { exact: true }).click();
  await page.getByLabel('Ставка на час', { exact: true }).fill('10');
  await page.getByText('Добави в екипа', { exact: true }).click();
  await expect(page.getByText('Петя Почасова е в екипа')).toBeVisible();
  await expect(page.getByText(/10,00\s€\/ч · бруто/).first()).toBeVisible();

  // A shift of 8 hours today, with no rate of its own: it takes the card's.
  const team = await (await request.get('/api/employees', { headers })).json();
  const petya = team.find((p) => p.name === 'Петя Почасова');
  const shift = await request.post('/api/schedule/shifts', {
    headers, data: { user_id: petya.key, date: businessDay(0), start_time: '09:00', end_time: '17:00' },
  });
  expect(shift.ok()).toBeTruthy();

  // The month: 8 hours from the schedule, 80,00 € gross, then kept.
  await page.goto('/payroll');
  await expect(page.getByText(/10,00\s€\/ч · бруто/).first()).toBeVisible();
  await page.getByText('Начисли за месеца', { exact: true }).first().click();
  await expect(page.getByLabel('Изработени часове', { exact: true })).toHaveValue('8');
  await expect.poll(async () => amountAfter(await page.locator('body').innerText(), 'Брутно възнаграждение')).toBe(80);
  const cost = amountAfter(await page.locator('body').innerText(), 'Общ разход за работодателя');
  expect(cost).toBeGreaterThan(80);
  await page.getByText('Запази', { exact: true }).last().click();
  await expect.poll(async () => amountAfter(await page.locator('body').innerText(), 'Общ разход за персонал този месец')).toBe(cost);

  // Paid through the payroll: the pay run has no schedule payment for her.
  await page.goto('/pay-run');
  await expect(page.getByText('Петя Почасова', { exact: true })).toHaveCount(0);
  expect(errors).toEqual([]);
});
