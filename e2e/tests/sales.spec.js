// What the business sells, in a real browser on a phone-sized screen: an
// invoice issued to a customer - its details, a line with VAT, its number
// from the first - and the customer owes it until it is paid. Invented
// businesses only.
const { test, expect } = require('@playwright/test');
const { answerConnectionChecks, openAccount, signIn } = require('./helpers');

test.beforeEach(async ({ context }) => {
  await answerConnectionChecks(context);
});

test('an invoice issued to a customer is numbered and owed', async ({ page, request }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const { email, headers } = await openAccount(request, 'prodazhba');
  // The business's own details, which every invoice it issues carries.
  const company = await request.put('/api/company', {
    headers, data: { name: 'Фирма Проба ООД', eik: '200000002', address: 'гр. Проба, ул. Тестова 1' },
  });
  expect(company.ok()).toBeTruthy();
  await signIn(page, email);

  await page.goto('/billing-documents');
  await page.getByLabel('Добави', { exact: true }).click();
  await page.getByText('Фактура', { exact: true }).last().click();
  await page.getByPlaceholder('Име на клиента').fill('Хотел Морско ООД');
  await page.getByLabel('ЕИК на клиента', { exact: true }).fill('121212121');
  await page.getByLabel('Адрес на клиента', { exact: true }).fill('гр. Морско, ул. Плажна 1');
  await page.getByPlaceholder('Име на продукта').fill('Консултация');
  await page.getByLabel('Кол-во', { exact: true }).fill('2');
  await page.getByLabel('Мярка', { exact: true }).fill('час');
  await page.getByLabel('Цена без ДДС', { exact: true }).fill('150');
  // 2 x 150,00 € and the VAT on top.
  await expect(page.getByText(/Основа 300,00\s€ \+ ДДС 60,00\s€/)).toBeVisible();
  await page.getByText('Запази', { exact: true }).last().click();

  // Numbered from the first, to the customer.
  await expect(page.getByText(/№ 0000000001/).first()).toBeVisible();
  await expect(page.getByText('Хотел Морско ООД').first()).toBeVisible();
  await expect(page.getByText(/360,00\s€/).first()).toBeVisible();

  // Paid by bank within its term: the customer owes it.
  await page.goto('/receivables');
  await expect(page.getByText('Хотел Морско ООД').first()).toBeVisible();
  await expect(page.getByText(/360,00\s€/).first()).toBeVisible();
  expect(errors).toEqual([]);
});
