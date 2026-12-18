// After a shift of someone's is changed or removed: whether its person
// gets a message about it - "sent", or no account in the app to be told
// in. Nothing to say for a note or a rate, or for one's own shift.
import type { ShiftNoticeResult } from '../types';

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
