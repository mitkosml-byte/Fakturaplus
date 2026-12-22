// After a shift of someone's is changed or removed: whether its person
// gets a message about it - "sent", or no account in the app to be told
// in. Nothing to say for a note or a rate, or for one's own shift.
import type { ScheduleNotice, ShiftNoticeResult } from '../types';

export function noticeLine(notice: ShiftNoticeResult | undefined, name: string, t: (key: string) => string): string {
  if (notice === 'sent') return t('schedule.noticeSent').replace('{name}', name);
  if (notice === 'no_account') return t('schedule.noticeNoAccount').replace('{name}', name);
  return '';
}

// "Смяната е изтрита" and, when there is one, what its person is told.
export function withNotice(done: string, notice: ShiftNoticeResult | undefined, name: string, t: (key: string) => string): string {
  const line = noticeLine(notice, name, t);
  return line ? `${done}. ${line}` : done;
}

export const aboutPay = (n: ScheduleNotice) => n.kind === 'paid' || n.kind === 'paid_undone';

// The heading over one's unread notes: the schedule changed, one's pay, or both.
export function noticesTitle(notices: ScheduleNotice[], t: (key: string) => string): string {
  if (notices.length > 0 && notices.every(aboutPay)) return t('schedule.noticesTitlePay');
  if (notices.some(aboutPay)) return t('schedule.noticesTitleMixed');
  return t('schedule.noticesTitle');
}

// "И още 2 промени" - or "съобщения", with one's pay among the rest.
export function noticesMore(rest: ScheduleNotice[], t: (key: string) => string): string {
  if (rest.length === 0) return '';
  const pay = rest.some(aboutPay);
  const key = rest.length === 1
    ? (pay ? 'schedule.noticesMoreOneMsg' : 'schedule.noticesMoreOne')
    : (pay ? 'schedule.noticesMoreMsg' : 'schedule.noticesMore');
  return t(key).replace('{count}', String(rest.length));
}
