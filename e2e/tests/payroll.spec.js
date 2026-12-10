// Pay, in a real browser on a phone-sized screen: a person added to the
// team with a monthly pay, the month worked out on the payroll - gross, what
// is held back, net, the employer's part - and kept as the month's staff
// cost. The amounts follow the year's rates, so they are read, not fixed
// here. Invented people only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn } = require('./helpers');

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
  await page.getByText('С месечна заплата', { exact: true }).click();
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
