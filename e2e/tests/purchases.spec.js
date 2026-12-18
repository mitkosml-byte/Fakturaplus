// What the business buys, in a real browser on a phone-sized screen: a
// supplier invoice from a photo into the invoices and onto its supplier's
// card; and a write-off of something bought, priced from its purchase.
// The photo's reading is answered here - in the browser checks there is no
// AI - the rest is the app and its server. Invented businesses only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn, businessDay } = require('./helpers');

// A photo of a single pixel: what the reading below stands for.
const PHOTO = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=', 'base64');

test.beforeEach(async ({ context }) => {
  await answerConnectionChecks(context);
});

test('a supplier invoice from a photo reaches the invoices and its supplier', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email } = await openAccount(request, 'pokupka');
  await signIn(page, email);

  // What the AI would read off the photo.
  await page.route('**/api/ocr/scan', (route) => route.fulfill({
    json: {
      supplier: 'Мелница Пробна ООД', supplier_eik: '121212121', invoice_number: '0000004711',
      amount_without_vat: 100, vat_amount: 20, total_amount: 120, invoice_date: businessDay(0),
      payment_method: 'cash', items: [{ name: 'Брашно тип 500', quantity: 50, unit: 'кг', unit_price: 2 }],
    },
  }));
  await page.getByText('Сканирай', { exact: true }).last().click();
  const chooser = page.waitForEvent('filechooser');
  await page.getByText('От галерия', { exact: true }).click();
  await (await chooser).setFiles({ name: 'faktura.png', mimeType: 'image/png', buffer: PHOTO });

  // Read and checked: the supplier with its EIK, the number, the sum - then kept.
  await expect(page.getByText('Мелница Пробна ООД · 121212121', { exact: true })).toBeVisible();
  await expect(page.getByText('0000004711', { exact: true })).toBeVisible();
  await expect(page.getByText(/^120,00\s€$/).first()).toBeVisible();
  await page.getByText('Запази фактура', { exact: true }).click();
  await expect(page.getByText('Фактурата е записана')).toBeVisible();

  // In the invoices.
  await page.getByText('Фактури', { exact: true }).last().click();
  await expect(page.getByText('Мелница Пробна ООД', { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/0000004711/).first()).toBeVisible();

  // And on its supplier's card: bought, its price, its invoice.
  await page.goto('/suppliers');
  await page.getByText('Мелница Пробна ООД', { exact: true }).first().click();
  await expect(page.getByText('Цени на купеното', { exact: true })).toBeVisible();
  await expect(page.getByText('Брашно тип 500', { exact: true })).toBeVisible();
  await expect(page.getByText('Последни фактури', { exact: true })).toBeVisible();
  await expect(page.getByText(/0000004711/).last()).toBeVisible();
  expect(errors).toEqual([]);
});

test('a write-off of something bought, priced from its purchase', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email, headers } = await openAccount(request, 'brak');
  const bought = await request.post('/api/invoices', {
    headers,
    data: {
      supplier: 'Склад Пробен ЕООД', invoice_number: '0000000815', date: businessDay(0), payment_method: 'cash',
      amount_without_vat: 30, vat_amount: 6, total_amount: 36,
      items: [{ name: 'Кисело мляко 400 г', quantity: 20, unit: 'бр.', unit_price: 1.5 }],
    },
  });
  expect(bought.ok()).toBeTruthy();
  await signIn(page, email);

  await page.goto('/stock-records');
  await page.getByLabel('Артикул', { exact: true }).fill('Кисело');
  await page.getByText(/Кисело мляко 400 г/).first().click();
  await page.getByLabel('Количество', { exact: true }).fill('4');
  await page.getByLabel('Причина', { exact: true }).fill('изтекъл срок');
  // Its value from the last purchase: 4 x 1,50 €.
  await expect(page.getByLabel('Стойност по доставна цена, без ДДС', { exact: true })).toHaveValue(/^6([,.]00?)?$/);
  await page.getByText('Запиши', { exact: true }).click();

  await expect(page.getByText('Още няма записан брак', { exact: true })).toHaveCount(0);
  await expect(page.getByText(/Кисело мляко 400 г/).last()).toBeVisible();
  await expect(page.getByText(/^6,00\s€$/).first()).toBeVisible();
  expect(errors).toEqual([]);
});
