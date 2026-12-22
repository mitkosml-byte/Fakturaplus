import { useLanguageStore } from '../i18n';

// One way to write money on every screen (Л11): "18 844,00 €" - thousands
// apart, a decimal comma, two decimals, the euro sign after; in English
// "18,844.00 €". For what is shown only: a value typed into a field or sent
// to the server stays a plain number.
//
// Built by hand rather than with Intl: phones do not all carry the
// Bulgarian locale, and the same number must read the same everywhere.
// The spaces are non-breaking, so "18 844,00 €" never splits over lines.
const NBSP = '\u00A0';

// A number to so many decimals, half up - as worked out on paper. toFixed
// and Math.round read the number as binary: (1.005).toFixed(2) is "1.00",
// and hours times a rate that comes to 20,925 € can come out 20,92 €. The
// number is first read to nine decimals - far below a cent, far above the
// binary noise of a sum of products - then rounded once, in decimal: the
// rule the server rounds by too (backend services/money.py).
export function roundTo(value: number, decimals: number): number {
  if (!Number.isFinite(value)) return 0;
  const sign = value < 0 ? -1 : 1;
  const nine = Math.abs(value).toFixed(9);
  return sign * Number(`${Math.round(Number(`${nine}e${decimals}`))}e-${decimals}`);
}

/** An amount to the cent, half a cent up. */
export function roundCents(value: number): number {
  return roundTo(value, 2);
}

// Parts to the cent that add up exactly to their total, rounded once: each
// part is what the running total grows by - the rounded sum so far less the
// rounded sum before it - so none is a cent further from its own exact
// amount than it must be. Rounded each on its own, three shifts of 5 h 10
// min at 4 € were 20,67 € each, 62,01 € added up, against the 62,00 € of
// their 15 h 30 min; now they are 20,67 + 20,66 + 20,67. The server splits
// a payment into days the same way (backend services/money.py).
export function centsThatAddUp(parts: number[]): number[] {
  let sum = 0;
  let before = 0;
  return parts.map((part) => {
    sum += part;
    const upTo = roundCents(sum);
    const share = roundCents(upTo - before);
    before = upTo;
    return share;
  });
}

export function formatAmount(value: number | null | undefined, decimals: 0 | 2 | 3 = 2): string {
  const n = typeof value === 'number' && Number.isFinite(value) ? value : 0;
  const english = useLanguageStore.getState().language === 'en';
  const fixed = roundTo(Math.abs(n), decimals).toFixed(decimals);
  const [whole, fraction] = fixed.split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, english ? ',' : NBSP);
  // No "-0,00": a minus only on what is still below zero once rounded.
  const sign = n < 0 && Number(fixed) !== 0 ? '-' : '';
  return `${sign}${grouped}${fraction !== undefined ? (english ? '.' : ',') + fraction : ''}`;
}

export function formatMoney(value: number | null | undefined, decimals: 0 | 2 = 2): string {
  return `${formatAmount(value, decimals)}${NBSP}€`;
}

// An amount as typed into a field: "1234,56", "1234.56", "1 234,56",
// "1.234,56" or "1,234.56" - a decimal comma or point, spaces and a
// thousands mark allowed. Every field that takes an amount, a quantity, a
// rate or hours reads it here, so "12,50" is never saved as 12.
//
// NaN when nothing in it reads as a number (an empty field), for the forms
// that tell an empty field from a zero; parseAmount gives 0 instead.
export function readAmount(text: string | null | undefined): number {
  let value = String(text ?? '').replace(/[\s\u00A0]/g, '');
  const comma = value.lastIndexOf(',');
  const point = value.lastIndexOf('.');
  if (comma > -1 && point > -1) {
    // Both: the last one marks the decimals, the other groups thousands.
    value = comma > point ? value.replace(/\./g, '').replace(',', '.') : value.replace(/,/g, '');
  } else if (comma > -1) {
    // One comma marks the decimals; several group thousands ("1,234,567").
    value = value.indexOf(',') === comma ? value.replace(',', '.') : value.replace(/,/g, '');
  } else if (point > -1 && value.indexOf('.') !== point) {
    value = value.replace(/\./g, '');
  }
  const amount = parseFloat(value);
  return Number.isFinite(amount) ? amount : NaN;
}

// The same, with 0 for a field that holds no number.
export function parseAmount(text: string | null | undefined): number {
  const amount = readAmount(text);
  return Number.isNaN(amount) ? 0 : amount;
}
