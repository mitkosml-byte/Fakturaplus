// Clock times as the person reads them: 24 hours (13:30) or 12 with AM/PM
// (1:30 PM). A time is always kept as "HH:MM" in 24 hours - only how it is
// shown and picked changes. The browser's own time field followed the
// phone's settings, so a time was picked in AM/PM and shown in 24 hours;
// every time in the schedule now goes through these, the same everywhere.
import type { ClockFormat } from '../types';
import { readAmount } from './money';

export const DEFAULT_CLOCK: ClockFormat = '24h';

export function clockOf(value: string | null | undefined): ClockFormat {
  return value === '12h' ? '12h' : DEFAULT_CLOCK;
}

/** "HH:MM" -> [hour 0-23, minute]; null when it is not a time. */
export function parseClock(hhmm: string): [number, number] | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec((hhmm || '').trim());
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour > 23 || minute > 59) return null;
  return [hour, minute];
}

export function toClock(hour: number, minute: number): string {
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

/** 12-hour parts: the hour 1-12 and whether it is after noon. */
export function twelveHour(hour: number): { hour12: number; pm: boolean } {
  return { hour12: hour % 12 === 0 ? 12 : hour % 12, pm: hour >= 12 };
}

export function fromTwelveHour(hour12: number, pm: boolean): number {
  const base = hour12 % 12;
  return pm ? base + 12 : base;
}

/** "13:30" or "1:30 PM". */
export function clockText(hhmm: string, format: ClockFormat): string {
  const parsed = parseClock(hhmm);
  if (!parsed) return hhmm;
  const [hour, minute] = parsed;
  if (format === '24h') return toClock(hour, minute);
  const { hour12, pm } = twelveHour(hour);
  return `${hour12}:${String(minute).padStart(2, '0')} ${pm ? 'PM' : 'AM'}`;
}

/** Short, for a narrow cell: "08:00" in 24 hours; "8a" or "8:30p" in 12. */
export function clockShort(hhmm: string, format: ClockFormat): string {
  const parsed = parseClock(hhmm);
  if (!parsed) return hhmm;
  const [hour, minute] = parsed;
  if (format === '24h') return toClock(hour, minute);
  const { hour12, pm } = twelveHour(hour);
  return `${hour12}${minute ? `:${String(minute).padStart(2, '0')}` : ''}${pm ? 'p' : 'a'}`;
}

/** "08:00–16:00" or "8:00 AM–4:00 PM". */
export function rangeText(start: string, end: string, format: ClockFormat): string {
  return `${clockText(start, format)}–${clockText(end, format)}`;
}

/** The length of a shift in hours; an end before the start is over
 * midnight. Not rounded: 08:50-14:00 is 5 h 10 min, 5,1666... h - the pay
 * from it is rounded once, to the cent (utils/money). */
export function shiftLength(start: string, end: string): number {
  const a = parseClock(start);
  const b = parseClock(end);
  if (!a || !b) return 0;
  let minutes = (b[0] * 60 + b[1]) - (a[0] * 60 + a[1]);
  if (minutes <= 0) minutes += 24 * 60;
  return minutes / 60;
}

const whole = (value: number) => Math.abs(value - Math.round(value)) < 1e-6;

/** Hours as written in Bulgarian, exactly: "8", "7,5", "7,25" - or "5:10"
 * when the minutes make no exact decimal. 5 h 10 min is 5,1666... h: shown
 * as 5,17 it multiplied to a cent more than the pay worked out from it. */
export function hoursNumber(hours: number): string {
  if (!Number.isFinite(hours)) return '0';
  if (!whole(hours * 100) && whole(hours * 60)) {
    const minutes = Math.round(Math.abs(hours) * 60);
    return `${hours < 0 ? '-' : ''}${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}`;
  }
  return String(Math.round(hours * 100) / 100).replace('.', ',');
}

/** Hours as typed: "7,5", "7.5" or "7:30" (hours and minutes); NaN when
 * nothing in it reads as hours. */
export function readHours(text: string): number {
  const clock = /^\s*(\d{1,3}):([0-5]\d)\s*$/.exec(text || '');
  if (clock) return Number(clock[1]) + Number(clock[2]) / 60;
  return readAmount(text);
}
