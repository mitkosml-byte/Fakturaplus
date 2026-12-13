// The work schedule as an owner fills a week in: a week in the past, one
// person's Monday, the time picked by taps, Monday to Friday at once - and
// the shifts are hers alone, on the week shown; the clock in AM/PM, kept
// with the account; last week copied into an empty one; one day changed,
// one removed. Invented people only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn } = require('./helpers');

test('a week of one person filled in, copied, changed and removed', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'grafik');
  for (const name of ['Мария Примерова', 'Мила Примерова']) {
    expect((await request.post('/api/employees', { headers, data: { name } })).ok()).toBeTruthy();
  }
  const team = await (await request.get('/api/employees?active_only=true', { headers })).json();
  const maria = team.find((p) => p.name === 'Мария Примерова').key;

  await signIn(page, email);
  await page.goto('/work-schedule');
  // Every day of the week on a phone's screen, Saturday and Sunday too.
  await expect(page.getByLabel(/^Мария Примерова, неделя/)).toBeVisible();
  const sunday = await page.getByLabel(/^Мария Примерова, неделя/).boundingBox();
  expect(sunday.x + sunday.width).toBeLessThanOrEqual(page.viewportSize().width);

  // Two weeks back - before, nothing older than a week was read at all.
  await page.getByLabel('Предна седмица').click();
  await page.getByLabel('Предна седмица').click();
  await page.getByLabel(/^Мария Примерова, понеделник/).click();

  // The form is hers, by name - not the whole team to pick from.
  await expect(page.getByText('Друг човек', { exact: true })).toBeVisible();
  await page.getByLabel(/^Начало /).click();
  await page.getByLabel('Час 07', { exact: true }).click();
  await page.getByLabel('Минути 30', { exact: true }).click();
  // Another hour starts at :00 - a round hour needs nothing more.
  await page.getByLabel('Час 09', { exact: true }).click();
  await expect(page.getByLabel('Начало 09:00', { exact: true })).toBeVisible();
  await page.getByLabel('Час 07', { exact: true }).click();
  await expect(page.getByLabel('Начало 07:00', { exact: true })).toBeVisible();
  await page.getByLabel('Минути 30', { exact: true }).click();
  await expect(page.getByLabel('Начало 07:30', { exact: true })).toBeVisible();
  await page.getByLabel(/^Край /).click();
  await page.getByLabel('Час 15', { exact: true }).click();
  await page.getByLabel('Минути 30', { exact: true }).click();
  await page.getByText('Пн–Пт', { exact: true }).click();
  await page.getByText('Запази (5)', { exact: true }).click();

  // Five shifts in her row, on the week shown, and none in anyone else's.
  await expect(page.getByLabel(/^Мария Примерова, .*07:30–15:30$/)).toHaveCount(5);
  await expect(page.getByLabel(/^Мила Примерова, .*\d\d:\d\d–/)).toHaveCount(0);
  const monday = await page.getByLabel(/^Мария Примерова, понеделник/).getAttribute('aria-label');
  expect(monday).toContain('07:30–15:30');

  // The clock in AM/PM - kept with the account - and back.
  await page.getByLabel(/^Часовник: /).click();
  await expect(page.getByText('7:30a', { exact: true })).toHaveCount(5);
  expect((await (await request.get('/api/auth/me', { headers })).json()).time_format).toBe('12h');
  await page.getByLabel(/^Часовник: /).click();
  await expect(page.getByText('07:30', { exact: true })).toHaveCount(5);

  // The next week is empty: last week copied in one tap.
  await page.getByLabel('Следваща седмица').click();
  await expect(page.getByText('Тази седмица още няма смени', { exact: true })).toBeVisible();
  await page.getByText('Копирай предната седмица', { exact: true }).last().click();
  await page.getByText('Копирай', { exact: true }).last().click();
  await expect(page.getByLabel(/^Мария Примерова, .*07:30–15:30$/)).toHaveCount(5);

  // Tuesday changed alone.
  await page.getByLabel(/^Мария Примерова, вторник.*07:30–15:30$/).click();
  await page.getByLabel('Промени', { exact: true }).click();
  await page.getByLabel(/^Край /).click();
  await page.getByLabel('Час 18', { exact: true }).click();
  await page.getByLabel('Минути 00', { exact: true }).click();
  await page.getByText('Запази', { exact: true }).last().click();
  await expect(page.getByLabel(/^Мария Примерова, вторник.*07:30–18:00$/)).toHaveCount(1);
  await expect(page.getByLabel(/^Мария Примерова, .*07:30–15:30$/)).toHaveCount(4);

  // Wednesday removed alone.
  await page.getByLabel(/^Мария Примерова, сряда.*07:30–15:30$/).click();
  await page.getByLabel('Изтрий', { exact: true }).click();
  await page.getByText('Изтрий', { exact: true }).last().click();
  await expect(page.getByLabel(/^Мария Примерова, .*07:30–\d\d:\d\d$/)).toHaveCount(4);

  // Her week sent to her from her card: day by day, days off, the hours.
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.getByLabel('Картата на Мария Примерова', { exact: true }).click();
  await page.getByLabel('Сподели графика', { exact: true }).click();
  await page.getByText(/^Седмицата /).click();
  await expect(page.getByText('Графикът е копиран - поставете го в съобщение', { exact: true })).toBeVisible();
  const message = await page.evaluate(() => navigator.clipboard.readText());
  expect(message).toContain('Работен график - Мария Примерова');
  expect(message).toMatch(/Вт \d+\.\d+ +07:30–18:00/);
  expect(message).toMatch(/Ср \d+\.\d+ +почивен ден/);
  expect(message).toContain('Общо: 34,5 ч, смени: 4');
  expect(message).not.toContain('Мила');

  // On the server: hers only, the week shown.
  const shown = await page.getByText(/^\d+ \S+ – \d+ \S+ \d{4}$/).first().innerText();
  expect(shown).toBeTruthy();
  const all = await (await request.get('/api/schedule/shifts?start=2000-01-01&end=2100-01-01', { headers })).json();
  expect(new Set(all.occurrences.map((o) => o.user_id))).toEqual(new Set([maria]));
  expect(all.occurrences).toHaveLength(9);
});
