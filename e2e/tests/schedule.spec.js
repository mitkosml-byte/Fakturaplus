// The work schedule as an owner fills a week in: a week in the past, one
// person's Monday, the time picked by taps, Monday to Friday at once - and
// the shifts are hers alone, on the week shown; the clock in AM/PM, kept
// with the account; last week copied into an empty one; one day changed,
// one removed. Invented people only.
const fs = require('fs');
const { test, expect } = require('@playwright/test');
const { PASSWORD, answerConnectionChecks, openAccount, pastFirstStart, signIn, businessDay } = require('./helpers');

// The Monday so many weeks before this one, "YYYY-MM-DD" (the business's day).
function mondayBefore(weeks) {
  const today = new Date(`${businessDay(0)}T12:00:00Z`);
  const back = ((today.getUTCDay() + 6) % 7) + weeks * 7;
  return new Date(today.getTime() - back * 86400000).toISOString().slice(0, 10);
}
const plusDays = (day, n) => new Date(new Date(`${day}T12:00:00Z`).getTime() + n * 86400000).toISOString().slice(0, 10);

test('a week of one person filled in, copied, changed and removed', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'grafik');
  // Maria is paid by the hour, 10 € gross; Mila has no pay here.
  for (const data of [{ name: 'Мария Примерова', agreement_type: 'hourly', hourly_rate: 10 }, { name: 'Мила Примерова' }]) {
    expect((await request.post('/api/employees', { headers, data })).ok()).toBeTruthy();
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
  // Each day's pay in its cell, to the cent; the week's by her name.
  await expect(page.getByText(/^80,00$/)).toHaveCount(5);
  await expect(page.getByText(/^40 ч · 400,00\s€$/)).toHaveCount(1);
  const monday = await page.getByLabel(/^Мария Примерова, понеделник/).getAttribute('aria-label');
  expect(monday).toContain('07:30–15:30');

  // The clock in AM/PM, behind ⋯ - kept with the account - and back.
  await page.getByLabel('Още', { exact: true }).click();
  await page.getByRole('tab', { name: '12 ч (AM/PM)' }).click();
  await page.getByLabel('Затвори', { exact: true }).last().click();
  await expect(page.getByText('7:30a', { exact: true })).toHaveCount(5);
  expect((await (await request.get('/api/auth/me', { headers })).json()).time_format).toBe('12h');
  await page.getByLabel('Още', { exact: true }).click();
  await page.getByRole('tab', { name: '24 ч' }).click();
  await page.getByLabel('Затвори', { exact: true }).last().click();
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
  // The week the schedule shows is chosen first: sent as it is.
  await expect(page.getByLabel('Показаната седмица', { exact: true })).toBeVisible();
  await page.getByLabel('Изпрати', { exact: true }).click();
  await expect(page.getByText('Графикът е копиран - поставете го в съобщение', { exact: true })).toBeVisible();
  const message = await page.evaluate(() => navigator.clipboard.readText());
  expect(message).toContain('Работен график - Мария Примерова');
  expect(message).toMatch(/Вт \d+\.\d+ +07:30–18:00/);
  expect(message).toMatch(/Ср \d+\.\d+ +почивен ден/);
  expect(message).toContain('Общо: 34,5 ч, смени: 4');
  // Each day's sum and the period's, gross - with its working out.
  expect(message).toMatch(/Вт \d+\.\d+ +07:30–18:00 +105,00\s€/);
  expect(message).toMatch(/Бруто: 345,00\s€ \(34,5 ч × 10,00\s€\)/);
  expect(message).not.toContain('Мила');

  // A period of one's own: both weeks, from - to.
  await page.getByLabel('Друг период', { exact: true }).click();
  await page.getByLabel(/^От /).click();
  await page.locator('input[type="date"]').fill(mondayBefore(2));
  await page.getByText('Избери', { exact: true }).click();
  await page.getByLabel(/^До /).click();
  await page.locator('input[type="date"]').fill(plusDays(mondayBefore(1), 6));
  await page.getByText('Избери', { exact: true }).click();
  await page.getByLabel('Изпрати', { exact: true }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toContain('Общо: 74,5 ч, смени: 9');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/Бруто: 745,00\s€/);

  // Without the sums, when not wanted.
  await page.getByLabel(/^Със сумите /).click();
  await page.getByLabel('Изпрати', { exact: true }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).not.toContain('Бруто');

  // On the server: hers only, the week shown.
  const shown = await page.getByText(/^\d+ \S+ – \d+ \S+ \d{4}$/).first().innerText();
  expect(shown).toBeTruthy();
  const all = await (await request.get('/api/schedule/shifts?start=2000-01-01&end=2100-01-01', { headers })).json();
  expect(new Set(all.occurrences.map((o) => o.user_id))).toEqual(new Set([maria]));
  expect(all.occurrences).toHaveLength(9);
});

// Pulled down at its top, the schedule shows what was added meanwhile - on
// a phone's screen, with a finger.
test.describe('pull down to refresh', () => {
  test.use({ hasTouch: true });

  test('a shift added meanwhile shows after a pull', async ({ page, request, context }) => {
    await answerConnectionChecks(context);
    const { email, headers } = await openAccount(request, 'opresni');
    const person = await (await request.post('/api/employees', { headers, data: { name: 'Мария Примерова' } })).json();
    await signIn(page, email);
    await page.goto('/work-schedule');
    await expect(page.getByLabel(/^Мария Примерова, понеделник/)).toBeVisible();

    // Someone else adds a shift for today while the schedule is open.
    const added = await request.post('/api/schedule/shifts', {
      headers, data: { user_id: `person:${person.id}`, date: businessDay(0), start_time: '09:00', end_time: '17:00' },
    });
    expect(added.ok()).toBeTruthy();
    await expect(page.getByLabel(/^Мария Примерова, .*09:00–17:00$/)).toHaveCount(0);

    // A short pull does nothing; a long one brings it.
    const cdp = await context.newCDPSession(page);
    const pull = async (from, to) => {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: 195, y: from }] });
      for (let i = 1; i <= 12; i += 1) {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: 195, y: from + ((to - from) * i) / 12 }] });
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    };
    await pull(300, 330);
    await page.waitForTimeout(800);
    await expect(page.getByLabel(/^Мария Примерова, .*09:00–17:00$/)).toHaveCount(0);
    await pull(300, 580);
    await expect(page.getByLabel(/^Мария Примерова, .*09:00–17:00$/)).toHaveCount(1);
  });
});

// Money to the cent: 08:50-14:00 is 5 h 10 min, 20,666... € at 4 € an hour.
// Three such days are 15 h 30 min, 62,00 € - so the days read 20,67, 20,66
// and 20,67, in the cells and in the message alike, adding up to the total
// (each rounded on its own, they were 62,01 €).
test('the days of a week add up to its pay, to the cent', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'stotinki');
  const person = await (await request.post('/api/employees', { headers, data: { name: 'Мила Примерова' } })).json();
  for (const n of [0, 1, 2]) {
    const added = await request.post('/api/schedule/shifts', {
      headers,
      data: { user_id: `person:${person.id}`, date: plusDays(mondayBefore(0), n), start_time: '08:50', end_time: '14:00', hourly_rate: 4 },
    });
    expect(added.ok()).toBeTruthy();
  }

  await signIn(page, email);
  await page.goto('/work-schedule');
  for (const [day, amount] of [['понеделник', '20,67'], ['вторник', '20,66'], ['сряда', '20,67']]) {
    await expect(page.getByLabel(new RegExp(`^Мила Примерова, ${day}`))).toContainText(amount);
  }
  await expect(page.getByText(/^15,5 ч · 62,00\s€$/)).toHaveCount(1);

  // Sent from her card: the same days, and the total with its working out.
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.getByLabel('Картата на Мила Примерова', { exact: true }).click();
  await page.getByLabel('Сподели графика', { exact: true }).click();
  await page.getByLabel('Изпрати', { exact: true }).click();
  await expect(page.getByText('Графикът е копиран - поставете го в съобщение', { exact: true })).toBeVisible();
  const message = await page.evaluate(() => navigator.clipboard.readText());
  expect(message).toMatch(/Пн \d+\.\d+ +08:50–14:00 +20,67\s€/);
  expect(message).toMatch(/Вт \d+\.\d+ +08:50–14:00 +20,66\s€/);
  expect(message).toMatch(/Ср \d+\.\d+ +08:50–14:00 +20,67\s€/);
  expect(message).toMatch(/Бруто: 62,00\s€ \(15,5 ч × 4,00\s€\)/);
});

// For a picture of the week to send: the eye hides every hour and sum -
// the shifts' times stay - and stays so on this device.
test('hours and sums hidden for a clean picture of the week', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'snimka');
  const person = await (await request.post('/api/employees', { headers, data: { name: 'Мила Примерова' } })).json();
  const added = await request.post('/api/schedule/shifts', {
    headers,
    data: { user_id: `person:${person.id}`, date: mondayBefore(0), start_time: '08:00', end_time: '16:00', hourly_rate: 5 },
  });
  expect(added.ok()).toBeTruthy();

  await signIn(page, email);
  await page.goto('/work-schedule');
  const monday = () => page.getByLabel(/^Мила Примерова, понеделник/);
  await expect(monday()).toContainText('40,00');
  await expect(page.getByText(/^8 ч · 40,00\s€$/)).toHaveCount(1);

  const figures = () => page.getByRole('switch', { name: 'Часове и суми' });
  await expect(figures()).toHaveAttribute('aria-checked', 'true');
  await figures().click();
  await expect(figures()).toHaveAttribute('aria-checked', 'false');
  await expect(monday()).toContainText('08:00');
  await expect(monday()).toContainText('16:00');
  await expect(monday()).not.toContainText('40,00');
  await expect(page.getByText(/^8 ч · 40,00\s€$/)).toHaveCount(0);
  await expect(page.getByText(/общо 8 ч за седмицата/)).toHaveCount(0);

  // Kept after a reload; ticked again, all back.
  await page.reload();
  await expect(figures()).toHaveAttribute('aria-checked', 'false');
  await expect(monday()).not.toContainText('40,00');
  await figures().click();
  await expect(monday()).toContainText('40,00');
  await expect(page.getByText(/^8 ч · 40,00\s€$/)).toHaveCount(1);
});

// The week as a picture for the team - the names and the shifts' times -
// drawn in the browser; where files cannot be shared (a computer, as here)
// it is saved: a sharp PNG named after its week.
test('the week shared as a picture', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'kartina');
  const person = await (await request.post('/api/employees', { headers, data: { name: 'Мила Примерова' } })).json();
  const added = await request.post('/api/schedule/shifts', {
    headers,
    data: { user_id: `person:${person.id}`, date: mondayBefore(0), start_time: '08:00', end_time: '16:00' },
  });
  expect(added.ok()).toBeTruthy();

  await signIn(page, email);
  await page.goto('/work-schedule');
  await expect(page.getByLabel(/^Мила Примерова, понеделник/)).toContainText('08:00');
  await page.getByRole('button', { name: 'Сподели седмицата' }).click();
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Като снимка' }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(`grafik_${mondayBefore(0)}.png`);
  const png = fs.readFileSync(await download.path());
  expect(png.subarray(1, 4).toString()).toBe('PNG');
  expect(png.readUInt32BE(16)).toBe(1260);
  await expect(page.getByText('Снимката на графика е запазена', { exact: true })).toBeVisible();
});

// „Към тази седмица“ is one tap; so is the way back to the week left.
test('back to the week left after jumping to this week', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email } = await openAccount(request, 'obratno');
  await signIn(page, email);
  await page.goto('/work-schedule');
  const week = page.getByText(/^\d+ \S+ – \d+ \S+ \d{4}$/).first();
  const thisWeek = await week.textContent();
  await page.getByLabel('Следваща седмица', { exact: true }).click();
  await page.getByLabel('Следваща седмица', { exact: true }).click();
  await expect(week).not.toHaveText(thisWeek);
  const planned = await week.textContent();

  await page.getByText('Към тази седмица', { exact: true }).click();
  await expect(week).toHaveText(thisWeek);
  await page.getByText(/^Обратно към /).click();
  await expect(week).toHaveText(planned);
  // Moved on with the arrows, there is nothing to go back to.
  await page.getByText('Към тази седмица', { exact: true }).click();
  await page.getByLabel('Предна седмица', { exact: true }).click();
  await page.getByLabel('Следваща седмица', { exact: true }).click();
  await expect(week).toHaveText(thisWeek);
  await expect(page.getByText(/^Обратно към /)).toHaveCount(0);
});

// Hours and pay for any period: last week's hours and sums for the team, a
// person's days, the rest marked paid - an expense - and undone.
test('hours and pay for a period, marked paid and undone', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { email, headers } = await openAccount(request, 'chasove');
  const person = await (await request.post('/api/employees', { headers, data: { name: 'Мила Примерова' } })).json();
  for (const n of [0, 1, 2]) {
    const added = await request.post('/api/schedule/shifts', {
      headers,
      data: { user_id: `person:${person.id}`, date: plusDays(mondayBefore(1), n), start_time: '08:00', end_time: '16:00', hourly_rate: 5 },
    });
    expect(added.ok()).toBeTruthy();
  }

  await signIn(page, email);
  await page.goto('/work-schedule');
  await page.getByRole('tab', { name: 'Часове и заплащане' }).click();
  await page.getByRole('tab', { name: 'Седмица' }).click();
  await page.getByLabel('Предходен период', { exact: true }).click();
  const totals = page.getByTestId('hours-totals');
  await expect(totals).toContainText('24 ч');
  await expect(totals).toContainText(/За плащане 120,00\s€/);

  await page.getByRole('button', { name: /^Мила Примерова, 24 ч, 120,00/ }).click();
  await page.getByText('Маркирай като платено', { exact: true }).last().click();
  await expect(page.getByText(/^Мила Примерова: 120,00\s€ за .+ се записва като платено/)).toBeVisible();
  await page.getByText('Маркирай като платено', { exact: true }).last().click();
  await expect(totals).toContainText(/Платено 120,00\s€/);
  // She has no account in the app to be told in - and the owner hears so.
  await expect(page.getByText(/Мила няма профил в приложението/)).toBeVisible();
  const { payments } = await (await request.get(`/api/schedule/payments?start=${mondayBefore(1)}&end=${plusDays(mondayBefore(1), 6)}`, { headers })).json();
  expect(payments.map((p) => p.amount)).toEqual([120]);

  await page.getByText('Отмени', { exact: true }).last().click();
  await page.getByText('Отмени', { exact: true }).last().click();
  await expect(totals).toContainText(/За плащане 120,00\s€/);
});

// A person of the team is told their pay is marked as paid - the amount in
// the app - and sees their own hours and pay: no one else's, nothing to mark.
test('a person of the team sees their own hours and pay only', async ({ page, request, context }) => {
  await answerConnectionChecks(context);
  const { headers } = await openAccount(request, 'svoi');
  const mila = await (await request.post('/api/employees', { headers, data: { name: 'Мила Примерова' } })).json();
  const petya = await (await request.post('/api/employees', { headers, data: { name: 'Петя Почасова' } })).json();
  const milaEmail = `mila.${Date.now()}@example.com`;
  const invited = await (await request.post('/api/invitations', { headers, data: { email: milaEmail, role: 'staff', employee_id: mila.id } })).json();
  const joined = await request.post('/api/auth/register', {
    data: { email: milaEmail, password: PASSWORD, name: 'Мила Примерова', invitation_code: invited.invitation.code },
  });
  expect(joined.ok()).toBeTruthy();
  const milaId = (await joined.json()).user.user_id;
  for (const [who, n] of [[milaId, 0], [milaId, 1], [`person:${petya.id}`, 2]]) {
    const added = await request.post('/api/schedule/shifts', {
      headers, data: { user_id: who, date: plusDays(mondayBefore(1), n), start_time: '08:00', end_time: '16:00', hourly_rate: 5 },
    });
    expect(added.ok()).toBeTruthy();
  }
  const paid = await request.post('/api/schedule/payments', {
    headers, data: { user_id: milaId, period_start: mondayBefore(1), period_end: plusDays(mondayBefore(1), 6) },
  });
  expect((await paid.json()).notice).toBe('sent');

  await page.goto('/login');
  await page.getByPlaceholder('Имейл', { exact: true }).fill(milaEmail);
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Акаунт', { exact: true }).first()).toBeVisible();
  await pastFirstStart(page);
  await page.goto('/work-schedule');
  const note = page.getByTestId('schedule-notices');
  await expect(note).toContainText('Заплащане');
  await expect(note).toContainText(/е отбелязано като платено: 80,00\s€\./);
  // The note opens her hours and pay.
  await note.getByText(/е отбелязано като платено/).click();
  await expect(page.getByRole('tab', { name: 'Часове и заплащане' })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('tab', { name: 'Седмица' }).click();
  await page.getByLabel('Предходен период', { exact: true }).click();
  const totals = page.getByTestId('hours-totals');
  await expect(totals).toContainText('16 ч');
  await expect(totals).toContainText(/Платено 80,00\s€/);
  await expect(page.getByText('Петя Почасова', { exact: true })).toHaveCount(0);
  await expect(page.getByText('Маркирай като платено', { exact: true })).toHaveCount(0);
});
