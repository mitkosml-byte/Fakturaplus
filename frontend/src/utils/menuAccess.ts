// What a person sees in the menus, from their own rights - one place, so the
// account menu and the screens it opens always agree.

import type { BusinessModule } from '../types';
import type { Permission } from './permissions';

type HasPermission = (permission: Permission) => boolean;
type Uses = (module: BusinessModule) => boolean;

/** The parts of "История и справки" this person may open; none at all,
 * and the menu does not offer an empty page. */
export function historyAccess(hasPermission: HasPermission, uses: Uses) {
  return {
    scanCredits: hasPermission('manage_invoices'),
    offBook: hasPermission('view_off_book_expenses'),
    pocketMoney: uses('till') && hasPermission('view_pocket_money'),
    personal: uses('wallet') && (hasPermission('view_personal_investments') || hasPermission('view_personal_wallet')),
    receivables: uses('billing') && hasPermission('add_revenue'),
    billingDocuments: uses('billing') && (hasPermission('add_revenue') || hasPermission('issue_invoices')),
    protocols: hasPermission('view_statistics'),
    auditLog: hasPermission('view_audit_log'),
  };
}

export function hasAnyHistory(hasPermission: HasPermission, uses: Uses): boolean {
  return Object.values(historyAccess(hasPermission, uses)).some(Boolean);
}

// The calendar shows each person only what their rights let them see
// (backend routers/calendar.py): deadlines to whoever keeps them (Бюджет -
// manage_budget), money and VAT to who handles them. A person with none of
// that sees their own shifts and leave, holidays and birthdays - and is
// told just that. By the ticks alone: the owner holds every one of them.
const MONEY_RIGHTS: Permission[] = [
  'manage_invoices', 'add_revenue', 'issue_invoices', 'manage_budget', 'manage_payroll', 'view_personal_wallet', 'view_statistics',
];

export function calendarSubtitleKey(hasPermission: HasPermission): string {
  const seesMoney = MONEY_RIGHTS.some((p) => hasPermission(p));
  return seesMoney ? 'profile.calendarDesc' : 'profile.calendarDescOwn';
}
