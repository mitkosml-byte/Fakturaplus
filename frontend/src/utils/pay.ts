// How a person of the team is paid, read the same way on every screen
// (server: services/people.has_pay and paid_by_the_hour).
import type { Employee } from '../types';
import { formatMoney } from './money';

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
