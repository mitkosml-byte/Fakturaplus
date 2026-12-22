// One person's schedule for a period as a message to them: their shifts day
// by day (up to two weeks with the days off too, longer only the days worked
// and away), the hours, and - when wanted - each day's sum and the period's,
// worked out. The same words from the person's card and from „Часове и
// заплащане“. Null when the period has no shift of theirs.
import type { Locale } from 'date-fns';
import { format } from 'date-fns/format';
import { addDays } from 'date-fns/addDays';
import { startOfMonth } from 'date-fns/startOfMonth';
import { endOfMonth } from 'date-fns/endOfMonth';
import { differenceInCalendarDays } from 'date-fns/differenceInCalendarDays';
import type { ClockFormat, ScheduleLeaveEntry, ShiftOccurrence } from '../types';
import { hoursNumber, rangeText } from './clock';
import { formatMoney } from './money';
import { shiftPayKey, shiftPayShares } from './pay';

const isoDay = (d: Date) => format(d, 'yyyy-MM-dd');
const firstUpper = (text: string) => text.replace(/^./, (c) => c.toUpperCase());

export function periodMessage(args: {
  name: string;
  start: Date;
  end: Date;
  // The person's shifts in the period, and their leave.
  occurrences: ShiftOccurrence[];
  leave: ScheduleLeaveEntry[];
  includePay: boolean;
  // "бруто" or "на ръка" - how the sums are named.
  payName: string;
  clock: ClockFormat;
  locale: Locale;
  t: (key: string) => string;
}): string | null {
  const { name, start, end, occurrences, leave, includePay, payName, clock, locale, t } = args;
  const everyDay = differenceInCalendarDays(end, start) + 1 <= 14;
  const wholeMonth = isoDay(start) === isoDay(startOfMonth(start)) && isoDay(end) === isoDay(endOfMonth(start));
  const lines = [
    t('teamProfile.shareHeading').replace('{name}', name),
    wholeMonth
      ? firstUpper(format(start, 'LLLL yyyy', { locale }))
      : start.getFullYear() === end.getFullYear()
        ? `${format(start, 'd MMM', { locale })} – ${format(end, 'd MMM yyyy', { locale })}`
        : `${format(start, 'd MMM yyyy', { locale })} – ${format(end, 'd MMM yyyy', { locale })}`,
    '',
  ];
  let hours = 0;
  let shifts = 0;
  let pay = 0;
  // A total only when every shift's sum is known - never a part of it.
  let allPayKnown = true;
  const rates = new Set<number>();
  // Each day's sum split so that the days add up exactly to the total - as
  // the schedule's cells show them (utils/pay shiftPayShares).
  const shares = shiftPayShares(occurrences);
  for (let d = start; d <= end; d = addDays(d, 1)) {
    const key = isoDay(d);
    const label = firstUpper(format(d, 'EEEEEE d.MM', { locale }));
    const dayShifts = occurrences.filter((o) => o.date === key);
    const away = leave.find((entry) => entry.start_date <= key && key <= entry.end_date);
    if (dayShifts.length > 0) {
      let dayPay = 0;
      let dayPayKnown = true;
      dayShifts.forEach((o) => {
        shifts += 1;
        if (o.payable === false) return;
        hours += o.hours;
        if (o.hourly_rate == null) dayPayKnown = false;
        else {
          dayPay += shares.get(shiftPayKey(o)) ?? 0;
          rates.add(o.hourly_rate);
        }
      });
      if (dayPayKnown) pay += dayPay;
      else allPayKnown = false;
      const times = dayShifts.map((o) => rangeText(o.start_time, o.end_time, clock) + (o.note ? ` (${o.note})` : '')).join(', ');
      lines.push(`${label}   ${times}${includePay && dayPayKnown && dayPay > 0 ? `   ${formatMoney(dayPay)}` : ''}`);
    } else if (away) {
      lines.push(`${label}   ${t(`teamProfile.shareLeave_${away.leave_type}`)}`);
    } else if (everyDay) {
      lines.push(`${label}   ${t('teamProfile.shareDayOff')}`);
    }
  }
  if (shifts === 0) return null;
  lines.push('', t('teamProfile.shareTotal').replace('{hours}', hoursNumber(hours)).replace('{count}', String(shifts)));
  if (includePay && allPayKnown && pay > 0) {
    // The sum worked out where anyone can check it - the hours times the one
    // rate, rounded once: "310,00 € (77,5 ч × 4,00 €)".
    const [rate] = Array.from(rates);
    const oneRate = rates.size === 1 && Math.abs(rate * 100 - Math.round(rate * 100)) < 1e-6;
    lines.push(`${firstUpper(payName)}: ${oneRate
      ? t('teamProfile.sharePayMath')
        .replace('{amount}', formatMoney(pay)).replace('{hours}', hoursNumber(hours)).replace('{rate}', formatMoney(rate))
      : formatMoney(pay)}`);
  }
  return lines.join('\n');
}
