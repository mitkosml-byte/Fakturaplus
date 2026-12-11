// The business's dates, in a real browser on a phone-sized screen: a
// deadline added from the calendar, among those coming up, on its day in the
// calendar, and marked done. Invented data only; the day is today, so the
// test holds on any date.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn } = require('./helpers');

test.beforeEach(async ({ context }) => {
  await answerConnectionChecks(context);
});

test('a deadline added from the calendar is reminded and marked done', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email } = await openAccount(request, 'srok');
  await signIn(page, email);

  await page.goto('/calendar');
  await page.getByLabel('Добави', { exact: true }).click();
  await page.getByText('Срок', { exact: true }).last().click();
  await page.getByPlaceholder('напр. Застраховка на обекта').fill('Технически преглед на буса');
  await page.getByText('Запази', { exact: true }).last().click();

  // Today's: among those coming up.
  await expect(page.getByText('Наближават', { exact: true })).toBeVisible();
  await expect(page.getByText('Технически преглед на буса').first()).toBeVisible();

  // On its day in the calendar.
  await page.goto('/calendar');
  await expect(page.getByText('Технически преглед на буса').first()).toBeVisible();

  // Done: among the finished.
  await page.goto('/deadlines');
  await page.getByText('Готово', { exact: true }).first().click();
  await expect(page.getByText('Отбелязано като приключено.')).toBeVisible();
  await expect(page.getByText('Приключени', { exact: true }).first()).toBeVisible();
  await expect(page.getByText('Наближават', { exact: true })).toHaveCount(0);
  expect(errors).toEqual([]);
});
