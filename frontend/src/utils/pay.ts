// How a person of the team is paid, read the same way on every screen
// (server: services/people.has_pay and paid_by_the_hour).
import type { Employee, ShiftOccurrence } from '../types';
import { centsThatAddUp, formatMoney } from './money';

type Pay = Pick<Employee, 'base_salary' | 'agreement_type' | 'hourly_rate' | 'hourly_basis'>;

/** On the payroll by the hour: the hours in the schedule at their card's rate. */
export function paidByTheHour(person: Pay): boolean {
  return person.agreement_type === 'hourly' && (person.hourly_rate || 0) > 0;
}

/** On the payroll at all: a monthly salary, or a rate per hour. */
export function hasPay(person: Pay): boolean {
  return person.agreement_type === 'hourly' ? paidByTheHour(person) : (person.base_salary || 0) > 0;
}

/** "1 500,00 € · бруто" or "10,00 €/ч · на ръка". */
export function payLine(person: Pay, t: (key: string) => string): string {
  if (person.agreement_type === 'hourly') {
    const basis = person.hourly_basis === 'net' ? t('payroll.inHandShort') : t('payroll.grossShort');
    return `${t('payroll.perHour').replace('{amount}', formatMoney(person.hourly_rate || 0))} ${basis}`;
  }
  return `${formatMoney(person.base_salary)} ${person.agreement_type === 'net' ? t('payroll.netShort') : t('payroll.grossShort')}`;
}

/** The key of one day of a shift in shiftPayShares. */
export const shiftPayKey = (o: Pick<ShiftOccurrence, 'shift_id' | 'date'>) => `${o.shift_id}|${o.date}`;

/** Each shift's pay to the cent, so that a person's shifts - and so their
 * days - add up exactly to the pay of the whole period, its hours at their
 * rates rounded once: shift by shift in time order (centsThatAddUp). The
 * schedule's cells and the message sent from a person's card split it the
 * same way, so a day reads the same in both. A shift not paid (a day of
 * leave) or without a rate has none. */
export function shiftPayShares(occurrences: ShiftOccurrence[]): Map<string, number> {
  const byPerson = new Map<string, ShiftOccurrence[]>();
  occurrences.forEach((o) => {
    if (o.payable === false || o.hourly_rate == null) return;
    byPerson.set(o.user_id, [...(byPerson.get(o.user_id) || []), o]);
  });
  const out = new Map<string, number>();
  byPerson.forEach((shifts) => {
    const ordered = [...shifts].sort((a, b) =>
      a.date.localeCompare(b.date) || a.start_time.localeCompare(b.start_time) || a.shift_id.localeCompare(b.shift_id));
    const shares = centsThatAddUp(ordered.map((o) => o.hours * (o.hourly_rate as number)));
    ordered.forEach((o, i) => out.set(shiftPayKey(o), shares[i]));
  });
  return out;
}
