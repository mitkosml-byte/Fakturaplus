// What the browser checks share: an account opened through the server, a
// sign-in through the app's own screen, the first start passed, and the
// business's own day (Europe/Sofia) for dates. Invented people only.
const { expect } = require('@playwright/test');

const PASSWORD = 'Passw0rd1';

// The app checks the connection against an outside address: answered here.
async function answerConnectionChecks(context) {
  await context.route(/generate_204|connectivitycheck|captive/, (route) => route.fulfill({ status: 204, body: '' }));
}

// An owner's account and company, made through the server; its session
// for the requests that set the scene.
async function openAccount(request, prefix, name = 'Собственик Проба') {
  const email = `${prefix}.${Date.now()}@example.com`;
  const reply = await request.post('/api/auth/register', { data: { email, password: PASSWORD, name } });
  expect(reply.ok()).toBeTruthy();
  const owner = await reply.json();
  return { email, owner, headers: { Authorization: `Bearer ${owner.session_token}` } };
}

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

async function signIn(page, email) {
  await page.goto('/login');
  await page.getByPlaceholder('Имейл', { exact: true }).fill(email);
  await page.getByPlaceholder('Парола', { exact: true }).fill(PASSWORD);
  await page.getByText('Вход', { exact: true }).last().click();
  await expect(page.getByText('Главна', { exact: true }).first()).toBeVisible();
  await pastFirstStart(page);
}

// A day of the business's own calendar, "YYYY-MM-DD" - today, or n days from it.
function businessDay(n = 0) {
  const format = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Sofia', year: 'numeric', month: '2-digit', day: '2-digit' });
  return format.format(new Date(Date.now() + n * 86400000));
}

module.exports = { PASSWORD, answerConnectionChecks, openAccount, pastFirstStart, signIn, businessDay };
