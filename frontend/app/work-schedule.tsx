// Работен график: the team's week, every day on the screen. Tap a person's
// day: a shift for them - on one day or several at once - at a time picked
// by taps, in 24 hours or AM/PM as the person reads the clock. Last week
// again in one tap; the week shared with the team as a message.
//
// Before: only a window from a week ago to two months ahead was read, so
// any other week looked empty even after a shift was saved; the browser's
// own time field asked in AM/PM on many phones while the schedule showed
// 24 hours; the shift form listed the whole team, which read as if the
// shift were for all of them; on a phone Saturday and Sunday were off the
// screen and the names cut short.
import React, { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  TextInput,
  ActivityIndicator,
  ImageBackground,
  Platform,
  useWindowDimensions,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { usePullRefresh } from '../src/hooks/usePullRefresh';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter, useFocusEffect, useLocalSearchParams } from 'expo-router';
import DateTimePickerModal from '../src/components/AppDateTimePicker';
import { format } from 'date-fns/format';
import { startOfWeek } from 'date-fns/startOfWeek';
import { addDays } from 'date-fns/addDays';
import { addWeeks } from 'date-fns/addWeeks';
import { subWeeks } from 'date-fns/subWeeks';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { shareOrCopy } from '../src/utils/share';
import { api } from '../src/services/api';
import {
  ClockFormat, ShiftOccurrence, ScheduleSummary, SchedulePayment, ScheduleLeaveEntry, LeaveType, PublicHoliday, ScheduleNotice,
} from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, BottomSheet, Avatar, TeamMemberProfileSheet } from '../src/components';
import { ChipTabs } from '../src/components/ChipTabs';
import { ShiftEditor, EditableShift, SchedulePerson } from '../src/components/schedule/ShiftEditor';
import { ShiftDaySheet } from '../src/components/schedule/ShiftDaySheet';
import { sheetStyles as s } from '../src/components/schedule/sheetStyles';
import { COLORS, CHART_PALETTE, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, readAmount, roundCents } from '../src/utils/money';
import { paidByTheHour, shiftPayKey, shiftPayShares } from '../src/utils/pay';
import { clockOf, clockShort, clockText, hoursNumber, rangeText, readHours } from '../src/utils/clock';
import { readRecentTimes } from '../src/utils/recentShiftTimes';
import { withNotice } from '../src/utils/shiftNotice';
import { readShowFigures, rememberShowFigures } from '../src/utils/scheduleFigures';
import { drawSchedulePicture, shareSchedulePicture, PictureCell } from '../src/utils/schedulePicture';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

// Offered in a new shift until the business has times of its own.
const DEFAULT_TIMES: [string, string][] = [['08:00', '16:00'], ['09:00', '17:00'], ['10:00', '18:00'], ['16:00', '00:00']];

function toDateStr(d: Date): string {
  return format(d, 'yyyy-MM-dd');
}
function dayDate(day: string): Date {
  return new Date(`${day}T00:00:00`);
}
function mondayOf(d: Date): Date {
  return startOfWeek(d, { weekStartsOn: 1 });
}
// The same colour for the same person on every cell - a paper schedule's
// highlighter: by their place in the team, so the first ten all differ
// (from their key alone, five of seven people could get one colour).
function keyColor(key: string): string {
  let hash = 0;
  for (let i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  return CHART_PALETTE[hash % CHART_PALETTE.length];
}
function expandDateRange(startStr: string, endStr: string): string[] {
  const out: string[] = [];
  let d = dayDate(startStr);
  const endD = dayDate(endStr);
  let guard = 0;
  while (d <= endD && guard < 400) {
    out.push(toDateStr(d));
    d = addDays(d, 1);
    guard++;
  }
  return out;
}

// A day's cell this wide shows two shifts in full ("8:45–12", "14–18:30");
// narrower (a 360 px phone), the day's start, end and how many shifts.
const TWO_SHIFTS_MIN_CELL = 48;

const LEAVE_TYPES: LeaveType[] = ['paid', 'unpaid', 'sick'];
const LEAVE_COLORS: Record<LeaveType, string> = {
  paid: COLORS.info,
  unpaid: COLORS.textMuted,
  sick: COLORS.warning,
};

export default function WorkScheduleScreen() {
  const router = useRouter();
  const { t, dateLocale } = useTranslation();
  const { user, hasPermission, setUser } = useAuth();
  const canManage = hasPermission('manage_budget');
  // Paying hours is payroll - its own right.
  const canPay = hasPermission('manage_payroll');
  const { width: windowWidth } = useWindowDimensions();
  const clockFormat = clockOf(user?.time_format);

  // The week shown (its Monday) - from the calendar, the week of the day opened.
  const { date: openedDay } = useLocalSearchParams<{ date?: string }>();
  const [weekStart, setWeekStart] = useState<Date>(mondayOf(
    openedDay && /^\d{4}-\d{2}-\d{2}$/.test(openedDay) ? dayDate(openedDay) : new Date(),
  ));
  // The week left by „Към тази седмица“ - one tap back to it, until the
  // arrows take the schedule elsewhere.
  const [returnWeek, setReturnWeek] = useState<Date | null>(null);
  const goToWeek = (monday: Date) => {
    setReturnWeek(null);
    setWeekStart(monday);
  };
  const jumpToThisWeek = () => {
    setReturnWeek(weekStart);
    setWeekStart(mondayOf(new Date()));
  };
  const weekDays = useMemo(() => Array.from({ length: 7 }, (_, i) => toDateStr(addDays(weekStart, i))), [weekStart]);
  const today = toDateStr(new Date());
  const thisWeek = toDateStr(mondayOf(new Date())) === weekDays[0];
  // The month of the week (the one its Thursday is in) - for the summary
  // and for marking it paid.
  const monthAnchor = addDays(weekStart, 3);
  const monthStart = toDateStr(new Date(monthAnchor.getFullYear(), monthAnchor.getMonth(), 1));
  const monthEnd = toDateStr(new Date(monthAnchor.getFullYear(), monthAnchor.getMonth() + 1, 0));

  const [loading, setLoading] = useState(true);
  const [occurrences, setOccurrences] = useState<ShiftOccurrence[]>([]);
  const [summary, setSummary] = useState<ScheduleSummary | null>(null);
  const [people, setPeople] = useState<SchedulePerson[]>([]);
  // null = whole team (a person of the team without the right always sees
  // only their own - the server keeps to that).
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [schedulePayment, setSchedulePayment] = useState<SchedulePayment | null>(null);
  const [payingBusy, setPayingBusy] = useState(false);
  const [leaveEntries, setLeaveEntries] = useState<ScheduleLeaveEntry[]>([]);
  const [employeeIdByKey, setEmployeeIdByKey] = useState<Record<string, string>>({});
  const [cardRateByKey, setCardRateByKey] = useState<Record<string, number>>({});
  // Whether a person's rate on their card is gross or in hand.
  const [basisByKey, setBasisByKey] = useState<Record<string, 'gross' | 'net'>>({});
  const [holidaysByYear, setHolidaysByYear] = useState<Record<number, PublicHoliday[]>>({});
  const [recentTimes, setRecentTimes] = useState<[string, string][]>([]);
  const [busy, setBusy] = useState(false);
  // An answer that comes back after the week or the person changed again
  // is not shown over the newer one.
  const loadSeq = useRef(0);

  // A shift made or changed.
  const [editorVisible, setEditorVisible] = useState(false);
  const [editorPerson, setEditorPerson] = useState<string | null>(null);
  const [editorDay, setEditorDay] = useState<string | null>(null);
  const [editorShift, setEditorShift] = useState<EditableShift | null>(null);
  // A person's day tapped.
  const [daySheet, setDaySheet] = useState<{ person: string; day: string } | null>(null);
  // The hours actually worked on one day.
  const [adjustingOcc, setAdjustingOcc] = useState<ShiftOccurrence | null>(null);
  const [adjustHours, setAdjustHours] = useState('');
  const [adjustRate, setAdjustRate] = useState('');
  const [adjustReason, setAdjustReason] = useState('');
  const [adjustSaving, setAdjustSaving] = useState(false);
  // A shift copied to other days.
  const [copySource, setCopySource] = useState<ShiftOccurrence | null>(null);
  const [copyTargetDates, setCopyTargetDates] = useState<string[]>([]);
  const [copyApplying, setCopyApplying] = useState(false);
  // Leave from the schedule.
  const [leaveVisible, setLeaveVisible] = useState(false);
  const [leaveFormUserId, setLeaveFormUserId] = useState('');
  const [leaveType, setLeaveType] = useState<LeaveType>('paid');
  const [leaveStartDate, setLeaveStartDate] = useState(new Date());
  const [leaveEndDate, setLeaveEndDate] = useState(new Date());
  const [leaveNoteText, setLeaveNoteText] = useState('');
  const [leaveStartPickerVisible, setLeaveStartPickerVisible] = useState(false);
  const [leaveEndPickerVisible, setLeaveEndPickerVisible] = useState(false);
  const [leaveSaving, setLeaveSaving] = useState(false);
  // A person's card (the name tapped).
  const [profileUserId, setProfileUserId] = useState<string | null>(null);
  // The changes to one's own shifts not seen yet.
  const [notices, setNotices] = useState<ScheduleNotice[]>([]);
  // The few things of the top, each behind one button: share the week, the
  // rest (copy last week, how it looks, the clock), and whose week is shown.
  const [shareSheet, setShareSheet] = useState(false);
  const [moreSheet, setMoreSheet] = useState(false);
  const [teamSheet, setTeamSheet] = useState(false);
  // Hours and sums on the schedule - off for a clean picture of the week
  // (a screenshot to send the team); the shifts' times stay. Kept on this device.
  const [showFigures, setShowFigures] = useState(true);
  useEffect(() => { readShowFigures().then(setShowFigures); }, []);
  const toggleFigures = () => {
    const next = !showFigures;
    setShowFigures(next);
    rememberShowFigures(next);
  };

  const loadData = useCallback(async () => {
    const seq = ++loadSeq.current;
    const start = weekDays[0];
    const end = weekDays[6];
    const filterUserId = canManage ? (selectedUserId || undefined) : undefined;
    try {
      const [occData, leaveData, employees] = await Promise.all([
        api.getShiftOccurrences(start, end, filterUserId),
        canManage ? api.getScheduleLeave(start, end) : Promise.resolve({ leave: [] as ScheduleLeaveEntry[] }),
        canManage ? api.getEmployees(true) : Promise.resolve([]),
      ]);
      if (seq !== loadSeq.current) return;
      setOccurrences(occData.occurrences);
      setLeaveEntries(leaveData.leave);
      // The people of the schedule are the team (server: services/people),
      // each by their key - which shifts, payments and leave all use.
      const keyOf = (e: { key?: string; linked_user_id?: string | null; id: string }) => e.key || e.linked_user_id || `person:${e.id}`;
      setPeople(employees.map((e) => ({ user_id: keyOf(e), name: e.name, picture: e.picture || null })));
      setCardRateByKey(Object.fromEntries(employees.filter((e) => paidByTheHour(e)).map((e) => [keyOf(e), e.hourly_rate as number])));
      setBasisByKey(Object.fromEntries(employees.filter((e) => paidByTheHour(e)).map((e) => [keyOf(e), e.hourly_basis === 'net' ? 'net' : 'gross'])));
      setEmployeeIdByKey(Object.fromEntries(employees.map((e) => [keyOf(e), e.id])));

      // A month's summary only for one person - never everyone's added up.
      if (!canManage || selectedUserId) {
        const [monthSummary, payments] = await Promise.all([
          api.getScheduleSummary(monthStart, monthEnd, filterUserId),
          canManage && selectedUserId ? api.getSchedulePayments(monthStart, monthEnd, selectedUserId) : Promise.resolve({ payments: [] as SchedulePayment[] }),
        ]);
        if (seq !== loadSeq.current) return;
        setSummary(monthSummary);
        setSchedulePayment(payments.payments[0] || null);
      } else {
        setSummary(null);
        setSchedulePayment(null);
      }
    } catch (error: any) {
      if (seq === loadSeq.current) Alert.alert(t('common.error'), error.message);
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canManage, selectedUserId, weekDays, monthStart, monthEnd]);
  // The changes to one's own shifts not seen yet - anyone's, with or
  // without the right to plan the schedule.
  const loadNotices = useCallback(async () => {
    try {
      setNotices((await api.getScheduleNotices()).notices);
    } catch {
      // The schedule still shows; the note comes with the next load.
    }
  }, []);
  // Pulled down: the week again, and any change since.
  const loadAll = useCallback(() => Promise.all([loadData(), loadNotices()]), [loadData, loadNotices]);
  const pull = usePullRefresh(loadAll);

  useFocusEffect(useCallback(() => {
    loadData();
    loadNotices();
    readRecentTimes().then(setRecentTimes);
  }, [loadData, loadNotices]));

  // Read: those shown go - one that came after them stays.
  const noticesSeen = async () => {
    const ids = notices.map((n) => n.id);
    setNotices([]);
    try {
      await api.markScheduleNoticesSeen(ids);
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
      loadNotices();
    }
  };
  // Who changed it, and when - on one's own clock.
  const noticeMeta = (n: ScheduleNotice) => {
    const when = new Date(n.created_at);
    if (Number.isNaN(when.getTime())) return n.by_name;
    const moment = `${format(when, 'd MMM', { locale: dateLocale })}, ${clockText(format(when, 'HH:mm'), clockFormat)}`;
    return n.by_name ? `${n.by_name} · ${moment}` : moment;
  };

  // A year's public holidays, the first time the week touches it.
  useEffect(() => {
    const years = Array.from(new Set(weekDays.map((d) => Number(d.slice(0, 4)))));
    years.forEach((year) => {
      if (holidaysByYear[year]) return;
      api.getPublicHolidays(year)
        .then((list) => setHolidaysByYear((prev) => ({ ...prev, [year]: list })))
        .catch(() => {});
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [weekDays]);

  const setClockFormat = async (next: ClockFormat) => {
    if (!user || next === clockFormat) return;
    const previous = user.time_format ?? null;
    setUser({ ...user, time_format: next });
    try {
      await api.setMyTimeFormat(next);
    } catch (error: any) {
      setUser({ ...user, time_format: previous });
      Alert.alert(t('common.error'), error.message);
    }
  };

  // ---- what the week holds -------------------------------------------
  const byPersonDay = useMemo(() => {
    const map: Record<string, Record<string, ShiftOccurrence[]>> = {};
    occurrences.forEach((o) => {
      ((map[o.user_id] = map[o.user_id] || {})[o.date] = map[o.user_id][o.date] || []).push(o);
    });
    return map;
  }, [occurrences]);
  const leaveByPersonDay = useMemo(() => {
    const map: Record<string, Record<string, ScheduleLeaveEntry>> = {};
    leaveEntries.forEach((entry) => {
      expandDateRange(entry.start_date, entry.end_date).forEach((d) => {
        (map[entry.user_id] = map[entry.user_id] || {})[d] = entry;
      });
    });
    return map;
  }, [leaveEntries]);
  const holidays = useMemo(() => {
    const out: Record<string, string> = {};
    weekDays.forEach((d) => {
      const match = (holidaysByYear[Number(d.slice(0, 4))] || []).find((h) => h.date === d);
      if (match) out[d] = match.name;
    });
    return out;
  }, [weekDays, holidaysByYear]);
  const hoursByPerson = useMemo(() => {
    const out: Record<string, number> = {};
    occurrences.filter((o) => o.payable !== false).forEach((o) => { out[o.user_id] = (out[o.user_id] || 0) + o.hours; });
    return out;
  }, [occurrences]);
  const weekHours = Object.values(hoursByPerson).reduce((a, b) => a + b, 0);
  // Pay: each day's hours at their rate - for whoever keeps the payroll, or
  // a person looking at their own schedule (at the rates they are shown).
  const showMoney = canPay || !canManage;
  // Each shift's pay to the cent, split so that a person's days add up
  // exactly to their week - its hours at their rates, rounded once - and the
  // team's week is the sum of everyone's (utils/pay shiftPayShares; the
  // message from a person's card splits it the same way).
  const payShares = useMemo(() => shiftPayShares(occurrences), [occurrences]);
  const payOf = (o: ShiftOccurrence) => payShares.get(shiftPayKey(o)) ?? null;
  const payByPersonDay = useMemo(() => {
    const out: Record<string, Record<string, number>> = {};
    occurrences.forEach((o) => {
      const share = payShares.get(shiftPayKey(o));
      if (share == null) return;
      const days = (out[o.user_id] = out[o.user_id] || {});
      days[o.date] = roundCents((days[o.date] || 0) + share);
    });
    return out;
  }, [occurrences, payShares]);
  const payByPerson = useMemo(() => Object.fromEntries(
    Object.entries(payByPersonDay).map(([key, days]) => [key, roundCents(Object.values(days).reduce((a, b) => a + b, 0))]),
  ) as Record<string, number>, [payByPersonDay]);
  const weekPay = roundCents(Object.values(payByPerson).reduce((a, b) => a + b, 0));
  // Gross, unless the person's card rate is agreed in hand.
  const basisLabel = (key: string | null | undefined) => t(key && basisByKey[key] === 'net' ? 'schedule.inHand' : 'schedule.gross');
  // To the cent in a day's cell too - "55,54", never a rounded "56 €" - and
  // without the € sign, which the row's total above it carries: with it,
  // "130,79 €" did not fit a day's cell on a 360 px phone and was cut short.
  const cellMoney = (n: number) => formatAmount(n);
  // The times used most this week, then on this device, then the usual.
  const presets = useMemo(() => {
    const counts = new Map<string, number>();
    occurrences.forEach((o) => counts.set(`${o.start_time}|${o.end_time}`, (counts.get(`${o.start_time}|${o.end_time}`) || 0) + 1));
    const fromWeek = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([k]) => k.split('|') as [string, string]);
    const seen = new Set<string>();
    return [...fromWeek, ...recentTimes, ...DEFAULT_TIMES].filter(([a, b]) => {
      const k = `${a}|${b}`;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    }).slice(0, 6);
  }, [occurrences, recentTimes]);

  const rows = selectedUserId ? people.filter((p) => p.user_id === selectedUserId) : people;
  const personColor = (key: string) => {
    const place = people.findIndex((p) => p.user_id === key);
    return place >= 0 ? CHART_PALETTE[place % CHART_PALETTE.length] : keyColor(key);
  };
  const nameOf = (key: string) => people.find((p) => p.user_id === key)?.name
    || occurrences.find((o) => o.user_id === key)?.user_name || '';
  const dayTitle = (d: string) => format(dayDate(d), 'EEEEEE d.MM', { locale: dateLocale });

  // ---- a shift made, changed, copied, removed --------------------------
  const openNewShift = (personKey: string | null, day: string | null) => {
    setEditorShift(null);
    setEditorPerson(personKey);
    setEditorDay(day);
    setEditorVisible(true);
  };

  const editableOf = (occ: ShiftOccurrence, shiftId?: string, date?: string): EditableShift => ({
    id: shiftId || occ.shift_id,
    user_id: occ.user_id,
    date: date || occ.date,
    start_time: occ.start_time,
    end_time: occ.end_time,
    repeat_pattern: shiftId ? 'none' : occ.repeat_pattern,
    repeat_until: shiftId ? null : occ.repeat_until,
    hourly_rate: occ.rate_from_card ? null : occ.hourly_rate ?? null,
    note: occ.note ?? null,
  });

  const openEdit = (occ: ShiftOccurrence) => {
    setDaySheet(null);
    const open = (shift: EditableShift) => {
      setEditorShift(shift);
      setEditorPerson(shift.user_id);
      setEditorDay(occ.date);
      setEditorVisible(true);
    };
    if (occ.repeat_pattern === 'none') {
      open(editableOf(occ));
      return;
    }
    // A repeating shift: that day alone, or every day of it.
    Alert.alert(t('schedule.repeatingTitle'), t('schedule.repeatingEditText'), [
      {
        text: t('schedule.onlyThisDay'),
        onPress: async () => {
          try {
            const single = await api.detachShiftOccurrence(occ.shift_id, occ.date);
            await loadData();
            open(editableOf(occ, single.id, single.date));
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
      { text: t('schedule.wholeSeries'), onPress: () => open(editableOf(occ)) },
      { text: t('common.cancel'), style: 'cancel' },
    ]);
  };

  const removeShift = (occ: ShiftOccurrence) => {
    const remove = async (onlyThisDay: boolean) => {
      try {
        let removed;
        if (onlyThisDay) {
          const single = await api.detachShiftOccurrence(occ.shift_id, occ.date);
          removed = await api.deleteShift(single.id);
        } else {
          removed = await api.deleteShift(occ.shift_id);
        }
        setDaySheet(null);
        Haptics.success();
        // And whether its person gets a message about it.
        Toast.success(withNotice(t('schedule.removed'), removed.notice, nameOf(occ.user_id), t));
        await loadData();
      } catch (error: any) {
        Alert.alert(t('common.error'), error.message);
      }
    };
    if (occ.repeat_pattern === 'none') {
      Alert.alert(t('schedule.deleteTitle'), `${nameOf(occ.user_id)} · ${dayTitle(occ.date)} · ${rangeText(occ.start_time, occ.end_time, clockFormat)}`, [
        { text: t('common.cancel'), style: 'cancel' },
        { text: t('common.delete'), style: 'destructive', onPress: () => remove(false) },
      ]);
      return;
    }
    Alert.alert(t('schedule.repeatingTitle'), t('schedule.repeatingDeleteText'), [
      { text: t('schedule.onlyThisDay'), style: 'destructive', onPress: () => remove(true) },
      { text: t('schedule.wholeSeries'), style: 'destructive', onPress: () => remove(false) },
      { text: t('common.cancel'), style: 'cancel' },
    ]);
  };

  const openAdjust = (occ: ShiftOccurrence) => {
    setDaySheet(null);
    setAdjustingOcc(occ);
    // Exactly: "5:10" for 5 h 10 min, not 5,17 - saved back unchanged.
    setAdjustHours(hoursNumber(occ.hours));
    setAdjustRate(occ.hourly_rate != null && !occ.rate_from_card ? String(occ.hourly_rate) : '');
    setAdjustReason('');
  };

  const saveAdjustment = async () => {
    if (!adjustingOcc) return;
    const hours = readHours(adjustHours);
    if (!hours || hours <= 0) {
      Alert.alert(t('common.error'), t('schedule.adjustHoursError'));
      return;
    }
    if (!adjustReason.trim()) {
      Alert.alert(t('common.error'), t('schedule.adjustReasonError'));
      return;
    }
    setAdjustSaving(true);
    try {
      await api.adjustShiftOccurrence(adjustingOcc.shift_id, adjustingOcc.date, {
        actual_hours: hours,
        actual_hourly_rate: adjustRate.trim() ? readAmount(adjustRate) : undefined,
        reason: adjustReason.trim(),
      });
      setAdjustingOcc(null);
      Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.adjustSaveError'));
    } finally {
      setAdjustSaving(false);
    }
  };

  const revertAdjustment = (occ: ShiftOccurrence) => {
    Alert.alert(t('schedule.revertTitle'), t('schedule.revertConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('schedule.revert'),
        style: 'destructive',
        onPress: async () => {
          try {
            await api.removeShiftAdjustment(occ.shift_id, occ.date);
            await loadData();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  const openCopy = (occ: ShiftOccurrence) => {
    setDaySheet(null);
    setCopySource(occ);
    setCopyTargetDates([]);
  };

  const applyCopy = async () => {
    if (!copySource) return;
    if (copyTargetDates.length === 0) {
      Alert.alert(t('common.error'), t('schedule.copyShiftNoneSelected'));
      return;
    }
    setCopyApplying(true);
    try {
      const result = await api.createShiftsBulk({
        user_ids: [copySource.user_id],
        dates: copyTargetDates,
        start_time: copySource.start_time,
        end_time: copySource.end_time,
        hourly_rate: copySource.rate_from_card ? null : copySource.hourly_rate ?? null,
        note: copySource.note ?? null,
      });
      setCopySource(null);
      Haptics.success();
      Toast.success(t('schedule.savedMany').replace('{count}', String(result.created.length)).replace('{name}', nameOf(copySource.user_id)));
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setCopyApplying(false);
    }
  };

  // ---- the week as a whole ---------------------------------------------
  const copyLastWeek = () => {
    const from = toDateStr(subWeeks(weekStart, 1));
    const fromLabel = `${format(dayDate(from), 'd MMM', { locale: dateLocale })} – ${format(addDays(dayDate(from), 6), 'd MMM', { locale: dateLocale })}`;
    const who = selectedUserId ? nameOf(selectedUserId) : t('schedule.wholeTeam').toLowerCase();
    Alert.alert(
      t('schedule.copyWeekTitle'),
      t('schedule.copyWeekText').replace('{from}', fromLabel).replace('{who}', who),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('schedule.copyWeekDo'),
          onPress: async () => {
            setBusy(true);
            try {
              const result = await api.copyScheduleWeek(from, weekDays[0], selectedUserId ? [selectedUserId] : undefined);
              Haptics.success();
              if (result.created === 0 && result.skipped_busy === 0 && result.skipped_leave === 0) {
                Toast.info(t('schedule.copyWeekNothing'));
              } else {
                const skipped = result.skipped_busy + result.skipped_leave;
                Toast.success(t('schedule.copyWeekDone').replace('{count}', String(result.created))
                  + (skipped ? ` ${t('schedule.copyWeekSkipped').replace('{count}', String(skipped))}` : ''));
              }
              await loadData();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            } finally {
              setBusy(false);
            }
          },
        },
      ],
    );
  };

  const shareWeek = async () => {
    const lines = [`${t('schedule.title')} ${format(weekStart, 'd.MM', { locale: dateLocale })} – ${format(addDays(weekStart, 6), 'd.MM', { locale: dateLocale })}`];
    weekDays.forEach((d) => {
      const dayOccs = occurrences.filter((o) => o.date === d);
      if (dayOccs.length === 0) return;
      lines.push('', format(dayDate(d), 'EEEE d.MM', { locale: dateLocale }).replace(/^./, (c) => c.toUpperCase()));
      dayOccs.forEach((o) => lines.push(`  ${nameOf(o.user_id)} ${rangeText(o.start_time, o.end_time, clockFormat)}`));
    });
    if (lines.length === 1) {
      Toast.info(t('schedule.shareEmpty'));
      return;
    }
    const how = await shareOrCopy(lines.join('\n'));
    if (how === 'copied') Toast.success(t('schedule.shareCopied'));
  };

  // The week as a picture for the team: the names and the shifts' times,
  // never hours or pay - everyone with a shift or leave that week (or the
  // one person picked), not only those that fit on the screen.
  const shareWeekPicture = async () => {
    const keys = canManage
      ? rows.map((p) => p.user_id).filter((key) => key === selectedUserId
        || weekDays.some((d) => (byPersonDay[key]?.[d]?.length ?? 0) > 0 || !!leaveByPersonDay[key]?.[d]))
      : Array.from(new Set(occurrences.map((o) => o.user_id)));
    if (keys.length === 0) {
      Toast.info(t('schedule.shareEmpty'));
      return;
    }
    const end = addDays(weekStart, 6);
    const at = (d: Date, pattern: string) => format(d, pattern, { locale: dateLocale });
    const period = weekStart.getFullYear() !== end.getFullYear()
      ? `${at(weekStart, 'd MMMM yyyy')} – ${at(end, 'd MMMM yyyy')}`
      : weekStart.getMonth() !== end.getMonth()
        ? `${at(weekStart, 'd MMMM')} – ${at(end, 'd MMMM yyyy')}`
        : `${at(weekStart, 'd')} – ${at(end, 'd MMMM yyyy')}`;
    const short = (hhmm: string) => clockShort(hhmm, clockFormat).replace(':00', '');
    const cellOf = (key: string, d: string): PictureCell => {
      const dayOccs = byPersonDay[key]?.[d] || [];
      if (dayOccs.length === 1) {
        return { kind: 'shift', lines: [clockShort(dayOccs[0].start_time, clockFormat), clockShort(dayOccs[0].end_time, clockFormat)] };
      }
      if (dayOccs.length > 1) {
        return {
          kind: 'shift',
          lines: [
            ...dayOccs.slice(0, 2).map((o) => `${short(o.start_time)}–${short(o.end_time)}`),
            ...(dayOccs.length > 2 ? [`+${dayOccs.length - 2}`] : []),
          ],
        };
      }
      const leave = leaveByPersonDay[key]?.[d];
      return leave ? { kind: 'leave', label: t(`schedule.leaveShort_${leave.leave_type}`), color: LEAVE_COLORS[leave.leave_type] } : null;
    };
    try {
      const picture = drawSchedulePicture({
        title: t('schedule.title'),
        period,
        days: weekDays.map((d) => ({
          name: at(dayDate(d), 'EEEEEE').replace(/^./, (c) => c.toUpperCase()),
          date: at(dayDate(d), 'd.MM'),
          holiday: !!holidays[d],
        })),
        rows: keys.map((key) => ({ name: nameOf(key) || user?.name || '', color: personColor(key), cells: weekDays.map((d) => cellOf(key, d)) })),
      });
      const how = await shareSchedulePicture(picture, `grafik_${weekDays[0]}.png`, `${t('schedule.title')} ${period}`);
      if (how === 'saved') Toast.success(t('schedule.pictureSaved'));
    } catch {
      Alert.alert(t('common.error'), t('schedule.pictureError'));
    }
  };

  // ---- leave from the schedule -----------------------------------------
  const openLeave = (personKey: string, day: string) => {
    if (!employeeIdByKey[personKey]) return;
    setEditorVisible(false);
    setLeaveFormUserId(personKey);
    setLeaveStartDate(dayDate(day));
    setLeaveEndDate(dayDate(day));
    setLeaveType('paid');
    setLeaveNoteText('');
    setLeaveVisible(true);
  };

  const saveLeave = async () => {
    const employeeId = employeeIdByKey[leaveFormUserId];
    if (!employeeId) return;
    if (toDateStr(leaveEndDate) < toDateStr(leaveStartDate)) {
      Alert.alert(t('common.error'), t('schedule.repeatUntilError'));
      return;
    }
    setLeaveSaving(true);
    try {
      await api.createLeaveEntry({
        employee_id: employeeId,
        leave_type: leaveType,
        start_date: toDateStr(leaveStartDate),
        end_date: toDateStr(leaveEndDate),
        note: leaveNoteText.trim() || undefined,
      });
      setLeaveVisible(false);
      Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.leaveSaveError'));
    } finally {
      setLeaveSaving(false);
    }
  };

  const deleteLeave = (leave: ScheduleLeaveEntry) => {
    Alert.alert(t('schedule.deleteLeaveTitle'), t('schedule.deleteLeaveConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            await api.deleteLeaveEntry(leave.id);
            await loadData();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  // ---- a day of a person tapped ----------------------------------------
  const onCellPress = (personKey: string, day: string) => {
    if (!canManage) return;
    const dayOccs = byPersonDay[personKey]?.[day] || [];
    const leave = leaveByPersonDay[personKey]?.[day];
    if (dayOccs.length > 0) {
      setDaySheet({ person: personKey, day });
      return;
    }
    if (leave) {
      const range = `${format(dayDate(leave.start_date), 'd MMM', { locale: dateLocale })} – ${format(dayDate(leave.end_date), 'd MMM yyyy', { locale: dateLocale })}`;
      Alert.alert(`${leave.employee_name} · ${t(`schedule.leaveType_${leave.leave_type}`)}`, leave.note ? `${range}\n${leave.note}` : range, [
        { text: t('schedule.addShiftAnyway'), onPress: () => openNewShift(personKey, day) },
        { text: t('schedule.deleteLeave'), style: 'destructive', onPress: () => deleteLeave(leave) },
        { text: t('common.cancel'), style: 'cancel' },
      ]);
      return;
    }
    openNewShift(personKey, day);
  };

  // ---- paid through the schedule (one without payroll) -----------------
  const markPaid = () => {
    if (!selectedUserId || !summary) return;
    Alert.alert(t('schedule.markPaidTitle'), t('schedule.markPaidConfirm').replace('{amount}', formatAmount(summary.estimated_pay)), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('schedule.markPaid'),
        onPress: async () => {
          const pay = async (confirmDoublePay: boolean) => {
            setPayingBusy(true);
            try {
              const payment = await api.createSchedulePayment({
                user_id: selectedUserId, period_start: monthStart, period_end: monthEnd,
                confirm_double_pay: confirmDoublePay,
              });
              setSchedulePayment(payment);
              Haptics.success();
            } catch (error: any) {
              if (error.status === 428 && !confirmDoublePay) {
                Alert.alert(t('payRun.doublePayTitle'), error.message, [
                  { text: t('common.cancel'), style: 'cancel' },
                  { text: t('payRun.payAnyway'), style: 'destructive', onPress: () => { pay(true); } },
                ]);
              } else {
                Alert.alert(t('common.error'), error.message || t('schedule.markPaidError'));
              }
            } finally {
              setPayingBusy(false);
            }
          };
          await pay(false);
        },
      },
    ]);
  };

  const undoPayment = () => {
    if (!schedulePayment) return;
    Alert.alert(t('schedule.undoPaidTitle'), t('schedule.undoPaidConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          setPayingBusy(true);
          try {
            await api.deleteSchedulePayment(schedulePayment.id);
            setSchedulePayment(null);
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          } finally {
            setPayingBusy(false);
          }
        },
      },
    ]);
  };

  if (!user) return <AccessDenied />;

  // Seven days across the screen, whatever its width.
  const contentWidth = Math.min(windowWidth, 1100) - 32;
  const cellGap = 3;
  const cellWidth = Math.floor((contentWidth - cellGap * 6) / 7);
  const showGrid = canManage && viewMode === 'grid';
  // What the switch hides: hours, and sums where they are shown at all.
  const figuresLabel = t(showMoney ? 'schedule.figuresHoursMoney' : 'schedule.figuresHours');
  const weekLabel = `${format(weekStart, 'd MMM', { locale: dateLocale })} – ${format(addDays(weekStart, 6), 'd MMM yyyy', { locale: dateLocale })}`;
  const monthLabel = format(dayDate(monthStart), 'LLLL yyyy', { locale: dateLocale });
  const weekShort = weekStart.getMonth() === addDays(weekStart, 6).getMonth()
    ? `${format(weekStart, 'd', { locale: dateLocale })}–${format(addDays(weekStart, 6), 'd MMM', { locale: dateLocale })}`
    : `${format(weekStart, 'd MMM', { locale: dateLocale })} – ${format(addDays(weekStart, 6), 'd MMM', { locale: dateLocale })}`;
  const weekShiftCount = occurrences.filter((o) => o.payable !== false).length;
  // One rate the whole week: said once.
  const weekRates = Array.from(new Set(occurrences.filter((o) => o.hourly_rate != null).map((o) => o.hourly_rate as number)));
  const weekRate = weekRates.length === 1 ? weekRates[0] : null;
  const daySheetOccs = daySheet ? (byPersonDay[daySheet.person]?.[daySheet.day] || []) : [];

  // A time as short as it reads: "8:45", "14" - two shifts in a day's cell.
  const compactClock = (hhmm: string) => clockShort(hhmm, clockFormat).replace(':00', '').replace(/^0(?=\d)/, '');
  // A day of several shifts: its first start and its last end.
  const firstStart = (occs: ShiftOccurrence[]) => occs.reduce((a, o) => (o.start_time < a ? o.start_time : a), occs[0].start_time);
  const lastEnd = (occs: ShiftOccurrence[]) => [...occs].sort((a, b) => a.start_time.localeCompare(b.start_time))[occs.length - 1].end_time;

  const renderCell = (personKey: string, day: string, color: string) => {
    const dayOccs = byPersonDay[personKey]?.[day] || [];
    const leave = dayOccs.length === 0 ? leaveByPersonDay[personKey]?.[day] : undefined;
    const leaveColor = leave ? LEAVE_COLORS[leave.leave_type] : undefined;
    const dayPay = showMoney && showFigures ? payByPersonDay[personKey]?.[day] || 0 : 0;
    // The worked hours corrected - a mark of the hours, gone with them.
    const adjustedMark = showFigures && !!dayOccs[0]?.adjusted;
    const label = `${nameOf(personKey)}, ${format(dayDate(day), 'EEEE d MMMM', { locale: dateLocale })}`
      + (dayOccs.length ? `, ${dayOccs.map((o) => rangeText(o.start_time, o.end_time, clockFormat)).join(', ')}` : '');
    return (
      <TouchableOpacity
        key={day}
        style={[
          styles.cell,
          { width: cellWidth },
          day === today && styles.cellToday,
          !!holidays[day] && styles.cellHoliday,
        ]}
        onPress={() => onCellPress(personKey, day)}
        onLongPress={() => {
          if (canManage && dayOccs.length === 0 && !leave) openLeave(personKey, day);
        }}
        disabled={!canManage}
        accessibilityRole="button"
        accessibilityLabel={label}
      >
        {dayOccs.length === 1 ? (
          <View style={[styles.shiftChip, { backgroundColor: withAlpha(color, 0.22), borderColor: color }]}>
            <Text style={styles.shiftChipTime} numberOfLines={1}>{clockShort(dayOccs[0].start_time, clockFormat)}</Text>
            <Text style={styles.shiftChipTime} numberOfLines={1}>{clockShort(dayOccs[0].end_time, clockFormat)}</Text>
            {dayPay > 0 && <Text style={styles.shiftChipPay} numberOfLines={1}>{cellMoney(dayPay)}</Text>}
            {(adjustedMark || dayOccs[0].leave_conflict || dayOccs[0].repeat_pattern !== 'none') && (
              <View style={styles.chipMarks}>
                {dayOccs[0].repeat_pattern !== 'none' && <Ionicons name="repeat" size={9} color={COLORS.textSecondary} />}
                {adjustedMark && <Ionicons name="calculator" size={9} color={COLORS.warning} />}
                {dayOccs[0].leave_conflict && <View style={styles.conflictDot} />}
              </View>
            )}
          </View>
        ) : dayOccs.length > 1 ? (
          <View style={[styles.shiftChip, { backgroundColor: withAlpha(color, 0.22), borderColor: color }]}>
            {cellWidth >= TWO_SHIFTS_MIN_CELL ? (
              <>
                {dayOccs.slice(0, 2).map((o) => (
                  <Text key={`${o.shift_id}-${o.start_time}`} style={styles.shiftChipSmall} numberOfLines={1}>
                    {compactClock(o.start_time)}–{compactClock(o.end_time)}
                  </Text>
                ))}
                {dayOccs.length > 2 && <Text style={styles.shiftChipSmall}>+{dayOccs.length - 2}</Text>}
              </>
            ) : (
              // Too narrow for both: when the day starts and ends, and how
              // many shifts - a tap shows each.
              <>
                <Text style={styles.shiftChipTime} numberOfLines={1}>{clockShort(firstStart(dayOccs), clockFormat)}</Text>
                <Text style={styles.shiftChipTime} numberOfLines={1}>{clockShort(lastEnd(dayOccs), clockFormat)}</Text>
                <Text style={styles.shiftChipSmall} numberOfLines={1}>{t('schedule.shiftsTimes').replace('{count}', String(dayOccs.length))}</Text>
              </>
            )}
            {dayPay > 0 && <Text style={styles.shiftChipPay} numberOfLines={1}>{cellMoney(dayPay)}</Text>}
          </View>
        ) : leave ? (
          <View style={[styles.leaveBlock, { borderColor: leaveColor, backgroundColor: withAlpha(leaveColor || COLORS.info, 0.15) }]}>
            <Ionicons name="moon" size={11} color={leaveColor} />
            <Text style={[styles.leaveText, { color: leaveColor }]} numberOfLines={1}>{t(`schedule.leaveShort_${leave.leave_type}`)}</Text>
          </View>
        ) : canManage ? (
          <Ionicons name="add" size={16} color={withAlpha(COLORS.textMuted, 0.8)} />
        ) : null}
      </TouchableOpacity>
    );
  };

  const dayHeader = (
    <View style={styles.dayHeaderRow}>
      {weekDays.map((d) => {
        const holiday = holidays[d];
        return (
          <TouchableOpacity
            key={d}
            style={[styles.dayHeaderCell, { width: cellWidth }, d === today && styles.dayHeaderToday]}
            onPress={() => holiday && Alert.alert(holiday)}
            disabled={!holiday}
          >
            <Text style={[styles.dayHeaderName, !!holiday && { color: COLORS.warning }]}>
              {format(dayDate(d), 'EEEEEE', { locale: dateLocale })}
            </Text>
            <Text style={[styles.dayHeaderDate, d === today && styles.dayHeaderDateToday]}>{format(dayDate(d), 'd.MM')}</Text>
            {holiday && <Ionicons name="star" size={8} color={COLORS.warning} />}
          </TouchableOpacity>
        );
      })}
    </View>
  );

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.iconButton} accessibilityLabel={t('common.back')}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title} numberOfLines={1}>{t('schedule.title')}</Text>
            <View style={styles.headerActions}>
              <TouchableOpacity
                onPress={() => setShareSheet(true)}
                style={styles.iconButton}
                accessibilityRole="button"
                accessibilityLabel={t('schedule.shareWeek')}
              >
                <Ionicons name="share-social-outline" size={21} color="white" />
              </TouchableOpacity>
              {canManage && (
                <TouchableOpacity
                  onPress={() => openNewShift(selectedUserId, weekDays.includes(today) ? today : weekDays[0])}
                  style={styles.iconButton}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.newShift')}
                >
                  <Ionicons name="add" size={24} color="white" />
                </TouchableOpacity>
              )}
            </View>
          </View>

          {loading ? (
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color={COLORS.primary} />
            </View>
          ) : (
            <ScrollView style={styles.content} contentContainerStyle={{ paddingBottom: 40 }} refreshControl={<RefreshControl refreshing={pull.refreshing} onRefresh={pull.onRefresh} />}>
              {/* What changed in one's own shifts, until read - a tap opens its week. */}
              {notices.length > 0 && (
                <View style={styles.noticeCard} testID="schedule-notices">
                  <View style={styles.noticeHead}>
                    <Ionicons name="notifications" size={18} color={COLORS.warning} />
                    <Text style={styles.noticeTitle} accessibilityRole="header">{t('schedule.noticesTitle')}</Text>
                  </View>
                  {notices.map((n) => (
                    <TouchableOpacity
                      key={n.id}
                      style={styles.noticeRow}
                      onPress={() => goToWeek(mondayOf(dayDate(n.date)))}
                      accessibilityRole="button"
                      accessibilityHint={t('schedule.noticeOpenWeek')}
                    >
                      <Text style={styles.noticeText}>{n.text}</Text>
                      <Text style={styles.noticeMeta}>{noticeMeta(n)}</Text>
                    </TouchableOpacity>
                  ))}
                  <TouchableOpacity style={styles.noticeButton} onPress={noticesSeen} accessibilityRole="button">
                    <Text style={styles.noticeButtonText}>{t('schedule.noticesSeen')}</Text>
                  </TouchableOpacity>
                </View>
              )}

              {/* The week: back, forward, to this one - and back to the week left. */}
              <View style={styles.weekBar}>
                <TouchableOpacity
                  onPress={() => goToWeek(subWeeks(weekStart, 1))}
                  style={styles.weekArrow}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.prevWeek')}
                >
                  <Ionicons name="chevron-back" size={22} color={COLORS.primaryLight} />
                </TouchableOpacity>
                <View style={styles.weekMid}>
                  <Text style={styles.weekLabel}>{weekLabel}</Text>
                  {!thisWeek ? (
                    <TouchableOpacity onPress={jumpToThisWeek} accessibilityRole="button" hitSlop={6}>
                      <Text style={styles.todayLink}>{t('schedule.backToThisWeek')}</Text>
                    </TouchableOpacity>
                  ) : returnWeek ? (
                    <TouchableOpacity onPress={() => goToWeek(returnWeek)} accessibilityRole="button" hitSlop={6}>
                      <Text style={styles.todayLink}>
                        {t('schedule.backToWeek').replace(
                          '{week}',
                          `${format(returnWeek, 'd MMM', { locale: dateLocale })} – ${format(addDays(returnWeek, 6), 'd MMM', { locale: dateLocale })}`,
                        )}
                      </Text>
                    </TouchableOpacity>
                  ) : null}
                </View>
                <TouchableOpacity
                  onPress={() => goToWeek(addWeeks(weekStart, 1))}
                  style={styles.weekArrow}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.nextWeek')}
                >
                  <Ionicons name="chevron-forward" size={22} color={COLORS.primaryLight} />
                </TouchableOpacity>
              </View>

              {/* Whose week, hours and sums on or off, and the rest behind ⋯. */}
              <View style={styles.controlRow}>
                {canManage && people.length > 1 ? (
                  <TouchableOpacity
                    style={styles.teamPicker}
                    onPress={() => setTeamSheet(true)}
                    accessibilityRole="button"
                    accessibilityLabel={t('schedule.pickPerson').replace('{name}', selectedUserId ? nameOf(selectedUserId) : t('schedule.wholeTeam'))}
                  >
                    <Ionicons name={selectedUserId ? 'person-outline' : 'people-outline'} size={16} color={COLORS.primaryLight} />
                    <Text style={styles.teamPickerText} numberOfLines={1}>
                      {selectedUserId ? nameOf(selectedUserId) : t('schedule.wholeTeam')}
                    </Text>
                    <Ionicons name="chevron-down" size={14} color={COLORS.textSecondary} />
                  </TouchableOpacity>
                ) : null}
                <View style={{ flex: 1 }} />
                <TouchableOpacity
                  style={[styles.iconTool, !showFigures && styles.iconToolOff]}
                  onPress={toggleFigures}
                  accessibilityRole="switch"
                  aria-checked={showFigures}
                  accessibilityLabel={figuresLabel}
                  accessibilityHint={t('schedule.figuresHint')}
                >
                  <Ionicons name={showFigures ? 'eye-outline' : 'eye-off-outline'} size={19} color="white" />
                </TouchableOpacity>
                <TouchableOpacity
                  style={styles.iconTool}
                  onPress={() => setMoreSheet(true)}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.more')}
                >
                  <Ionicons name="ellipsis-horizontal" size={19} color="white" />
                </TouchableOpacity>
              </View>

              {/* One person's week and month: hours, shifts and pay. */}
              {summary && showFigures && (
                <View style={styles.summaryCard}>
                  <View style={styles.summaryCols}>
                    <View style={styles.summaryCol}>
                      <Text style={styles.summaryColTitle}>{t('schedule.theWeek')}</Text>
                      <Text style={styles.summaryColSub}>{weekShort}</Text>
                      {showMoney && <Text style={styles.summaryMoney}>{weekPay > 0 ? formatMoney(weekPay) : '—'}</Text>}
                      <Text style={styles.summaryMeta}>
                        {t('schedule.hoursAndShifts').replace('{hours}', hoursNumber(weekHours)).replace('{count}', String(weekShiftCount))}
                      </Text>
                    </View>
                    <View style={styles.summaryDivider} />
                    <View style={styles.summaryCol}>
                      <Text style={styles.summaryColTitle}>{monthLabel}</Text>
                      <Text style={styles.summaryColSub}>{t('schedule.wholeMonth')}</Text>
                      {showMoney && (
                        <Text style={styles.summaryMoney}>{summary.estimated_pay > 0 ? formatMoney(summary.estimated_pay) : '—'}</Text>
                      )}
                      <Text style={styles.summaryMeta}>
                        {t('schedule.hoursAndShifts').replace('{hours}', hoursNumber(summary.total_hours)).replace('{count}', String(summary.shift_count))}
                      </Text>
                    </View>
                  </View>
                  {showMoney && (weekPay > 0 || summary.estimated_pay > 0) && (
                    <Text style={styles.summaryFoot}>
                      {basisLabel(canManage ? selectedUserId : null)}
                      {weekRate !== null ? ` · ${t('payroll.perHour').replace('{amount}', formatMoney(weekRate))}` : ''}
                      {summary.on_payroll ? ` · ${t('schedule.paidThroughPayroll')}` : ''}
                    </Text>
                  )}
                  {(summary.leave_days_excluded ?? 0) > 0 && (
                    <Text style={styles.leaveExcludedNote}>
                      {t('schedule.leaveDaysExcluded').replace('{count}', String(summary.leave_days_excluded))}
                    </Text>
                  )}
                </View>
              )}
              {showFigures && canManage && canPay && selectedUserId && summary && summary.estimated_pay > 0 && !summary.on_payroll && (
                schedulePayment ? (
                  <View style={styles.paidCard}>
                    <Ionicons name="checkmark-circle" size={18} color={COLORS.success} />
                    <Text style={styles.paidText}>
                      {t('schedule.paidLabel')
                        .replace('{amount}', formatAmount(schedulePayment.amount))
                        .replace('{date}', format(new Date(schedulePayment.created_at), 'd MMM yyyy', { locale: dateLocale }))}
                    </Text>
                    <TouchableOpacity onPress={undoPayment} disabled={payingBusy} hitSlop={8}>
                      <Text style={styles.revertLink}>{t('schedule.undoPaid')}</Text>
                    </TouchableOpacity>
                  </View>
                ) : (
                  <TouchableOpacity style={styles.markPaidButton} onPress={markPaid} disabled={payingBusy}>
                    {payingBusy ? <ActivityIndicator color="white" size="small" /> : (
                      <>
                        <Ionicons name="cash-outline" size={18} color="white" />
                        <Text style={styles.markPaidButtonText}>{t('schedule.markPaidMonth').replace('{month}', monthLabel)}</Text>
                      </>
                    )}
                  </TouchableOpacity>
                )
              )}

              {showGrid ? (
                rows.length === 0 ? (
                  <View style={styles.emptyContainer}>
                    <Ionicons name="people-outline" size={64} color={COLORS.border} />
                    <Text style={styles.emptyText}>{t('schedule.gridEmptyTeam')}</Text>
                    <TouchableOpacity style={styles.emptyAddButton} onPress={() => router.push('/users-management')} accessibilityRole="button">
                      <Ionicons name="people" size={16} color="white" />
                      <Text style={styles.emptyAddText}>{t('team.toTeam')}</Text>
                    </TouchableOpacity>
                  </View>
                ) : (
                  <View>
                    {occurrences.length === 0 && (
                      <View style={styles.startCard}>
                        <Text style={styles.startTitle}>{t('schedule.emptyWeekTitle')}</Text>
                        <Text style={styles.startText}>{t('schedule.emptyWeekText')}</Text>
                        <TouchableOpacity style={styles.startButton} onPress={copyLastWeek} disabled={busy} accessibilityRole="button">
                          {busy ? <ActivityIndicator color="white" size="small" /> : (
                            <>
                              <Ionicons name="copy-outline" size={16} color="white" />
                              <Text style={styles.startButtonText}>{t('schedule.copyLastWeek')}</Text>
                            </>
                          )}
                        </TouchableOpacity>
                      </View>
                    )}
                    {dayHeader}
                    {rows.map((p) => {
                      const color = personColor(p.user_id);
                      const hours = hoursByPerson[p.user_id] || 0;
                      return (
                        <View key={p.user_id} style={styles.personBlock}>
                          <TouchableOpacity
                            style={styles.personLine}
                            onPress={() => setProfileUserId(p.user_id)}
                            accessibilityRole="button"
                            accessibilityLabel={t('schedule.personCard').replace('{name}', p.name)}
                          >
                            <View style={[styles.personDot, { backgroundColor: color }]} />
                            <Avatar uri={p.picture} name={p.name} size={22} />
                            <Text style={styles.personName} numberOfLines={1}>{p.name}</Text>
                            {showFigures && (
                              <Text style={styles.personHours}>
                                {hours > 0 ? t('schedule.weekHours').replace('{hours}', hoursNumber(hours)) : ''}
                                {showMoney && (payByPerson[p.user_id] || 0) > 0 ? ` · ${formatMoney(payByPerson[p.user_id])}` : ''}
                              </Text>
                            )}
                          </TouchableOpacity>
                          <View style={styles.cellRow}>
                            {weekDays.map((d) => renderCell(p.user_id, d, color))}
                          </View>
                        </View>
                      );
                    })}
                    <Text style={styles.gridHint}>
                      {t('schedule.gridHintNew')}
                      {showFigures && weekHours > 0 ? `  ·  ${t('schedule.weekTotal').replace('{hours}', hoursNumber(weekHours))}` : ''}
                      {showFigures && showMoney && weekPay > 0 ? ` · ${formatMoney(weekPay)}` : ''}
                    </Text>
                  </View>
                )
              ) : (
                <>
                  {occurrences.length === 0 && (
                    <View style={styles.emptyContainer}>
                      <Ionicons name="calendar-outline" size={64} color={COLORS.border} />
                      <Text style={styles.emptyText}>{t('schedule.noShiftsWeek')}</Text>
                    </View>
                  )}
                  {weekDays.map((d) => {
                    const dayOccs = occurrences.filter((o) => o.date === d);
                    if (dayOccs.length === 0) return null;
                    return (
                      <View key={d} style={styles.dayGroup}>
                        <Text style={[styles.dayGroupTitle, d === today && { color: 'white' }]}>
                          {format(dayDate(d), 'EEEE, d MMMM', { locale: dateLocale }).replace(/^./, (c) => c.toUpperCase())}
                          {holidays[d] ? ` · ${holidays[d]}` : ''}
                        </Text>
                        {dayOccs.map((o) => {
                          // Whose, how long and the pay - the hours and the pay only while shown.
                          const meta = [
                            canManage ? nameOf(o.user_id) : '',
                            !showFigures ? '' : o.adjusted
                              ? t('schedule.hoursAdjusted').replace('{planned}', hoursNumber(o.scheduled_hours)).replace('{hours}', hoursNumber(o.hours))
                              : t('schedule.lengthHours').replace('{hours}', hoursNumber(o.hours)),
                            showFigures && showMoney && payOf(o) ? `${formatMoney(payOf(o) as number)} ${basisLabel(o.user_id)}` : '',
                          ].filter(Boolean).join(' · ');
                          return (
                          <TouchableOpacity
                            key={`${o.shift_id}-${o.date}`}
                            style={styles.listCard}
                            onPress={() => canManage && setDaySheet({ person: o.user_id, day: o.date })}
                            disabled={!canManage}
                            accessibilityRole="button"
                          >
                            <View style={[styles.listBar, { backgroundColor: personColor(o.user_id) }]} />
                            <View style={{ flex: 1 }}>
                              <Text style={styles.listTime}>{rangeText(o.start_time, o.end_time, clockFormat)}</Text>
                              {meta ? <Text style={styles.listMeta}>{meta}</Text> : null}
                              {o.note ? <Text style={styles.listNote}>{o.note}</Text> : null}
                              {o.leave_conflict && <Text style={styles.listConflict}>{t('schedule.leaveConflict')}</Text>}
                            </View>
                            {o.repeat_pattern !== 'none' && <Ionicons name="repeat" size={16} color={COLORS.textSecondary} />}
                            {canManage && <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />}
                          </TouchableOpacity>
                          );
                        })}
                      </View>
                    );
                  })}
                </>
              )}
            </ScrollView>
          )}

          <ShiftEditor
            visible={editorVisible}
            onClose={() => setEditorVisible(false)}
            onSaved={(message) => {
              setEditorVisible(false);
              Toast.success(message);
              readRecentTimes().then(setRecentTimes);
              loadData();
            }}
            people={people}
            weekDays={weekDays}
            personKey={editorPerson}
            day={editorDay}
            shift={editorShift}
            presets={presets}
            clockFormat={clockFormat}
            onClockFormat={setClockFormat}
            cardRateByKey={cardRateByKey}
            onLeaveInstead={(personKey, day) => openLeave(personKey, day)}
          />

          <ShiftDaySheet
            visible={!!daySheet && daySheetOccs.length > 0}
            onClose={() => setDaySheet(null)}
            personName={daySheet ? nameOf(daySheet.person) : ''}
            day={daySheet?.day || null}
            occurrences={daySheetOccs}
            clockFormat={clockFormat}
            moneyLabel={showMoney && daySheet ? basisLabel(daySheet.person) : null}
            payOf={payOf}
            onEdit={openEdit}
            onAdjust={openAdjust}
            onCopy={openCopy}
            onDelete={removeShift}
            onRevert={revertAdjustment}
            onAddAnother={() => {
              const target = daySheet;
              setDaySheet(null);
              if (target) openNewShift(target.person, target.day);
            }}
          />

          <BottomSheet visible={!!adjustingOcc} onClose={() => setAdjustingOcc(null)}>
            <View style={s.content}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={s.title}>{t('schedule.adjustTitle')}</Text>
                {adjustingOcc && (
                  <Text style={s.subtitle}>
                    {nameOf(adjustingOcc.user_id)} · {format(dayDate(adjustingOcc.date), 'd MMM yyyy', { locale: dateLocale })} · {t('schedule.scheduled')}: {t('schedule.lengthHours').replace('{hours}', hoursNumber(adjustingOcc.scheduled_hours))}
                  </Text>
                )}
                <Text style={s.label}>{t('schedule.actualHours')}</Text>
                <TextInput
                  style={s.input}
                  value={adjustHours}
                  onChangeText={setAdjustHours}
                  keyboardType="decimal-pad"
                  placeholder={t('schedule.actualHoursHint')}
                  placeholderTextColor={COLORS.textMuted}
                  accessibilityLabel={t('schedule.actualHours')}
                />
                <Text style={s.label}>{t('schedule.actualRate')}</Text>
                <TextInput
                  style={s.input}
                  value={adjustRate}
                  onChangeText={setAdjustRate}
                  keyboardType="decimal-pad"
                  placeholder={t('schedule.hourlyRatePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                />
                <Text style={s.label}>{t('schedule.adjustReason')}</Text>
                <TextInput
                  style={[s.input, { minHeight: 64 }]}
                  value={adjustReason}
                  onChangeText={setAdjustReason}
                  placeholder={t('schedule.adjustReasonPlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                  accessibilityLabel={t('schedule.adjustReason')}
                />
              </ScrollView>
              <TouchableOpacity style={[s.saveButton, adjustSaving && { opacity: 0.6 }]} onPress={saveAdjustment} disabled={adjustSaving}>
                {adjustSaving ? <ActivityIndicator color="white" /> : <Text style={s.saveButtonText}>{t('common.save')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={s.cancelButton} onPress={() => setAdjustingOcc(null)}>
                <Text style={s.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <BottomSheet visible={!!copySource} onClose={() => setCopySource(null)}>
            <View style={s.content}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={s.title}>{t('schedule.copyShiftTitle')}</Text>
                {copySource && (
                  <Text style={s.subtitle}>
                    {nameOf(copySource.user_id)} · {rangeText(copySource.start_time, copySource.end_time, clockFormat)}
                  </Text>
                )}
                <Text style={s.label}>{t('schedule.copyToDays')}</Text>
                {copySource && [0, 1].map((weekOffset) => {
                  const monday = addWeeks(mondayOf(dayDate(copySource.date)), weekOffset);
                  return (
                    <View key={weekOffset} style={[s.chipRow, { marginBottom: 10 }]}>
                      {Array.from({ length: 7 }, (_, i) => toDateStr(addDays(monday, i)))
                        .filter((d) => d !== copySource.date)
                        .map((d) => {
                          const active = copyTargetDates.includes(d);
                          return (
                            <TouchableOpacity
                              key={d}
                              style={[s.chip, styles.copyChip, active && s.chipActive]}
                              onPress={() => setCopyTargetDates((prev) => (active ? prev.filter((x) => x !== d) : [...prev, d]))}
                              accessibilityRole="button"
                              accessibilityState={{ selected: active }}
                            >
                              <Text style={[s.chipText, active && s.chipTextActive, { textTransform: 'capitalize' }]}>{dayTitle(d)}</Text>
                            </TouchableOpacity>
                          );
                        })}
                    </View>
                  );
                })}
              </ScrollView>
              <TouchableOpacity style={[s.saveButton, copyApplying && { opacity: 0.6 }]} onPress={applyCopy} disabled={copyApplying}>
                {copyApplying ? <ActivityIndicator color="white" /> : (
                  <Text style={s.saveButtonText}>
                    {copyTargetDates.length > 0 ? t('schedule.saveCount').replace('{count}', String(copyTargetDates.length)) : t('schedule.copyShiftApply')}
                  </Text>
                )}
              </TouchableOpacity>
              <TouchableOpacity style={s.cancelButton} onPress={() => setCopySource(null)}>
                <Text style={s.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <BottomSheet visible={leaveVisible} onClose={() => setLeaveVisible(false)}>
            <View style={s.content}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={s.title}>{t('schedule.addLeaveTitle')}</Text>
                <Text style={s.subtitle}>{nameOf(leaveFormUserId)}</Text>
                <Text style={s.label}>{t('schedule.leaveType')}</Text>
                <View style={s.chipRow}>
                  {LEAVE_TYPES.map((lt) => (
                    <TouchableOpacity key={lt} style={[s.chip, leaveType === lt && s.chipActive]} onPress={() => setLeaveType(lt)}>
                      <Text style={[s.chipText, leaveType === lt && s.chipTextActive]}>{t(`schedule.leaveType_${lt}`)}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
                <View style={styles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={s.label}>{t('schedule.startDate')}</Text>
                    <TouchableOpacity style={s.pickerButton} onPress={() => setLeaveStartPickerVisible(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={s.pickerButtonText}>{format(leaveStartDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                  </View>
                  <View style={{ width: 12 }} />
                  <View style={{ flex: 1 }}>
                    <Text style={s.label}>{t('schedule.endDate')}</Text>
                    <TouchableOpacity style={s.pickerButton} onPress={() => setLeaveEndPickerVisible(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={s.pickerButtonText}>{format(leaveEndDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                  </View>
                </View>
                <Text style={s.label}>{t('schedule.note')}</Text>
                <TextInput
                  style={[s.input, { minHeight: 56 }]}
                  value={leaveNoteText}
                  onChangeText={setLeaveNoteText}
                  placeholder={t('schedule.notePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                />
              </ScrollView>
              <TouchableOpacity style={[s.saveButton, leaveSaving && { opacity: 0.6 }]} onPress={saveLeave} disabled={leaveSaving}>
                {leaveSaving ? <ActivityIndicator color="white" /> : <Text style={s.saveButtonText}>{t('common.save')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={s.cancelButton} onPress={() => setLeaveVisible(false)}>
                <Text style={s.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <DateTimePickerModal
            isVisible={leaveStartPickerVisible}
            mode="date"
            date={leaveStartDate}
            onConfirm={(d) => {
              setLeaveStartDate(d);
              if (d > leaveEndDate) setLeaveEndDate(d);
              setLeaveStartPickerVisible(false);
            }}
            onCancel={() => setLeaveStartPickerVisible(false)}
          />
          <DateTimePickerModal
            isVisible={leaveEndPickerVisible}
            mode="date"
            date={leaveEndDate}
            onConfirm={(d) => { setLeaveEndDate(d); setLeaveEndPickerVisible(false); }}
            onCancel={() => setLeaveEndPickerVisible(false)}
          />

          {/* Share the week: as a picture (the browser draws it) or as text. */}
          <BottomSheet visible={shareSheet} onClose={() => setShareSheet(false)}>
            <View style={s.content}>
              <View style={styles.sheetHeader}>
                <Text style={s.title}>{t('schedule.shareWeek')}</Text>
                <TouchableOpacity onPress={() => setShareSheet(false)} accessibilityLabel={t('common.close')} hitSlop={8}>
                  <Ionicons name="close" size={26} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>
              <Text style={styles.sheetSub}>
                {weekLabel} · {selectedUserId ? nameOf(selectedUserId) : canManage ? t('schedule.wholeTeam').toLowerCase() : user?.name}
              </Text>
              {Platform.OS === 'web' && (
                <TouchableOpacity
                  style={styles.sheetOption}
                  onPress={() => { setShareSheet(false); shareWeekPicture(); }}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.asPicture')}
                >
                  <View style={[styles.sheetOptionIcon, { backgroundColor: withAlpha(COLORS.primary, 0.18) }]}>
                    <Ionicons name="image-outline" size={22} color={COLORS.primaryLight} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.sheetOptionTitle}>{t('schedule.asPicture')}</Text>
                    <Text style={styles.sheetOptionText}>{t('schedule.asPictureHint')}</Text>
                  </View>
                  <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
                </TouchableOpacity>
              )}
              <TouchableOpacity
                style={styles.sheetOption}
                onPress={() => { setShareSheet(false); shareWeek(); }}
                accessibilityRole="button"
                accessibilityLabel={t('schedule.asText')}
              >
                <View style={[styles.sheetOptionIcon, { backgroundColor: withAlpha(COLORS.success, 0.15) }]}>
                  <Ionicons name="chatbox-ellipses-outline" size={22} color={COLORS.successLight} />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.sheetOptionTitle}>{t('schedule.asText')}</Text>
                  <Text style={styles.sheetOptionText}>{t('schedule.asTextHint')}</Text>
                </View>
                <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
              </TouchableOpacity>
            </View>
          </BottomSheet>

          {/* The rest: last week copied, grid or list, the clock. */}
          <BottomSheet visible={moreSheet} onClose={() => setMoreSheet(false)}>
            <View style={s.content}>
              <View style={styles.sheetHeader}>
                <Text style={s.title}>{t('schedule.more')}</Text>
                <TouchableOpacity onPress={() => setMoreSheet(false)} accessibilityLabel={t('common.close')} hitSlop={8}>
                  <Ionicons name="close" size={26} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>
              {canManage && (
                <TouchableOpacity
                  style={[styles.sheetOption, { marginTop: 14 }]}
                  onPress={() => { setMoreSheet(false); copyLastWeek(); }}
                  disabled={busy}
                  accessibilityRole="button"
                  accessibilityLabel={t('schedule.copyLastWeek')}
                >
                  <View style={[styles.sheetOptionIcon, { backgroundColor: withAlpha(COLORS.primary, 0.18) }]}>
                    <Ionicons name="copy-outline" size={21} color={COLORS.primaryLight} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.sheetOptionTitle}>{t('schedule.copyLastWeek')}</Text>
                    <Text style={styles.sheetOptionText}>
                      {t('schedule.copyWeekHint').replace(
                        '{from}',
                        `${format(subWeeks(weekStart, 1), 'd MMM', { locale: dateLocale })} – ${format(addDays(subWeeks(weekStart, 1), 6), 'd MMM', { locale: dateLocale })}`,
                      )}
                    </Text>
                  </View>
                  <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
                </TouchableOpacity>
              )}
              {canManage && (
                <>
                  <Text style={styles.sheetLabel}>{t('schedule.viewLabel')}</Text>
                  <ChipTabs
                    options={[
                      { key: 'grid', label: t('schedule.viewGrid'), icon: 'grid-outline' },
                      { key: 'list', label: t('schedule.viewList'), icon: 'list-outline' },
                    ]}
                    active={viewMode}
                    onChange={setViewMode}
                  />
                </>
              )}
              <Text style={styles.sheetLabel}>{t('schedule.clockLabel')}</Text>
              <ChipTabs
                options={[
                  { key: '24h', label: t('schedule.clock24') },
                  { key: '12h', label: t('schedule.clock12') },
                ]}
                active={clockFormat}
                onChange={(next) => { setClockFormat(next); }}
              />
              <View style={{ height: 8 }} />
            </View>
          </BottomSheet>

          {/* Whose week: the whole team or one person. */}
          <BottomSheet visible={teamSheet} onClose={() => setTeamSheet(false)}>
            <View style={s.content}>
              <View style={[styles.sheetHeader, { marginBottom: 8 }]}>
                <Text style={s.title}>{t('schedule.showWhose')}</Text>
                <TouchableOpacity onPress={() => setTeamSheet(false)} accessibilityLabel={t('common.close')} hitSlop={8}>
                  <Ionicons name="close" size={26} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>
              <ScrollView keyboardShouldPersistTaps="handled">
                <TouchableOpacity
                  style={styles.sheetRow}
                  onPress={() => { setSelectedUserId(null); setTeamSheet(false); }}
                  accessibilityRole="button"
                  aria-selected={!selectedUserId}
                >
                  <View style={styles.teamIcon}><Ionicons name="people" size={16} color={COLORS.primaryLight} /></View>
                  <Text style={styles.sheetRowText}>{t('schedule.wholeTeam')}</Text>
                  {!selectedUserId && <Ionicons name="checkmark" size={20} color={COLORS.primaryLight} />}
                </TouchableOpacity>
                {people.map((p) => (
                  <TouchableOpacity
                    key={p.user_id}
                    style={styles.sheetRow}
                    onPress={() => { setSelectedUserId(p.user_id); setTeamSheet(false); }}
                    accessibilityRole="button"
                    aria-selected={selectedUserId === p.user_id}
                  >
                    <Avatar uri={p.picture} name={p.name} size={30} />
                    <Text style={styles.sheetRowText} numberOfLines={1}>{p.name}</Text>
                    {selectedUserId === p.user_id && <Ionicons name="checkmark" size={20} color={COLORS.primaryLight} />}
                  </TouchableOpacity>
                ))}
              </ScrollView>
            </View>
          </BottomSheet>

          <TeamMemberProfileSheet
            visible={!!profileUserId}
            userId={profileUserId}
            onClose={() => setProfileUserId(null)}
            weekStart={weekDays[0]}
            payBasis={profileUserId && basisByKey[profileUserId] === 'net' ? 'net' : 'gross'}
          />
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: withAlpha(COLORS.background, 0.85) },
  container: { flex: 1 },
  loadingContainer: { flex: 1, justifyContent: 'center', alignItems: 'center' },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: 16,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.surface,
  },
  iconButton: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: COLORS.surface,
    justifyContent: 'center',
    alignItems: 'center',
  },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white', flex: 1, textAlign: 'center' },
  content: { flex: 1, padding: 16 },
  noticeCard: {
    backgroundColor: withAlpha(COLORS.warning, 0.1), borderRadius: 14, borderWidth: 1,
    borderColor: withAlpha(COLORS.warning, 0.35), padding: 14, marginBottom: 12,
  },
  noticeHead: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 4 },
  noticeTitle: { fontSize: 15, fontWeight: '700', color: 'white', flex: 1 },
  noticeRow: { paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: withAlpha(COLORS.warning, 0.2) },
  noticeText: { fontSize: 14, color: 'white', lineHeight: 20 },
  noticeMeta: { fontSize: 12, color: COLORS.textSecondary, marginTop: 3 },
  noticeButton: {
    alignSelf: 'flex-end', marginTop: 10, paddingHorizontal: 18, paddingVertical: 9, borderRadius: 10,
    backgroundColor: COLORS.primary,
  },
  noticeButtonText: { fontSize: 14, fontWeight: '700', color: 'white' },
  weekBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 },
  weekArrow: {
    width: 40, height: 40, borderRadius: 12, alignItems: 'center', justifyContent: 'center',
    backgroundColor: COLORS.surface,
  },
  weekMid: { alignItems: 'center', flex: 1 },
  weekLabel: { fontSize: 16, fontWeight: '700', color: 'white' },
  todayLink: { fontSize: 12, color: COLORS.primaryLight, fontWeight: '600', marginTop: 2, textDecorationLine: 'underline' },
  headerActions: { flexDirection: 'row', gap: 8 },
  controlRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 },
  teamPicker: {
    flexDirection: 'row', alignItems: 'center', gap: 7, height: 38, paddingHorizontal: 12, borderRadius: 10,
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border, maxWidth: '62%',
  },
  teamPickerText: { fontSize: 13, fontWeight: '600', color: 'white', flexShrink: 1 },
  iconTool: {
    width: 38, height: 38, borderRadius: 10, alignItems: 'center', justifyContent: 'center',
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
  },
  // Hours and sums hidden - seen at a glance.
  iconToolOff: { borderColor: COLORS.primaryLight, borderStyle: 'dashed' },
  sheetHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  sheetSub: { fontSize: 13, color: COLORS.textSecondary, marginTop: 4, marginBottom: 14 },
  sheetOption: {
    flexDirection: 'row', alignItems: 'center', gap: 12, padding: 13, borderRadius: 14, marginBottom: 9,
    backgroundColor: withAlpha(COLORS.background, 0.5), borderWidth: 1, borderColor: COLORS.border,
  },
  sheetOptionIcon: { width: 42, height: 42, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
  sheetOptionTitle: { fontSize: 15, fontWeight: '700', color: 'white' },
  sheetOptionText: { fontSize: 12.5, color: COLORS.textSecondary, marginTop: 2, lineHeight: 17 },
  sheetLabel: { fontSize: 12.5, fontWeight: '700', color: COLORS.textSecondary, marginTop: 12, marginBottom: 7 },
  sheetRow: {
    flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 11, paddingHorizontal: 4,
    borderBottomWidth: 1, borderBottomColor: withAlpha(COLORS.border, 0.6),
  },
  sheetRowText: { flex: 1, fontSize: 15, color: 'white', fontWeight: '600' },
  teamIcon: {
    width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center',
    backgroundColor: withAlpha(COLORS.primary, 0.2),
  },
  summaryCard: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14, marginBottom: 12 },
  summaryCols: { flexDirection: 'row', alignItems: 'stretch' },
  summaryCol: { flex: 1, alignItems: 'center', paddingHorizontal: 4 },
  summaryDivider: { width: 1, backgroundColor: COLORS.border, marginHorizontal: 6 },
  summaryColTitle: { fontSize: 13, color: 'white', fontWeight: '700', textTransform: 'capitalize' },
  summaryColSub: { fontSize: 12, color: COLORS.textMuted, marginTop: 1 },
  summaryMoney: { fontSize: 22, color: 'white', fontWeight: 'bold', marginTop: 6 },
  summaryMeta: { fontSize: 12, color: COLORS.textSecondary, marginTop: 4, textAlign: 'center' },
  summaryFoot: { fontSize: 12, color: COLORS.textMuted, textAlign: 'center', marginTop: 10 },
  leaveExcludedNote: { fontSize: 12, color: COLORS.textMuted, marginTop: 8, textAlign: 'center' },
  markPaidButton: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
    backgroundColor: COLORS.success, borderRadius: 12, paddingVertical: 12, marginBottom: 12,
  },
  markPaidButtonText: { color: 'white', fontWeight: 'bold', fontSize: 15 },
  paidCard: {
    flexDirection: 'row', alignItems: 'center', gap: 8,
    backgroundColor: COLORS.surface, borderRadius: 12, padding: 12, marginBottom: 12,
  },
  paidText: { flex: 1, fontSize: 12, color: COLORS.textSecondary },
  revertLink: { fontSize: 12, color: COLORS.primary, fontWeight: '600', textDecorationLine: 'underline' },
  startCard: {
    backgroundColor: withAlpha(COLORS.primary, 0.12),
    borderRadius: 14,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.35),
  },
  startTitle: { color: 'white', fontSize: 15, fontWeight: '700' },
  startText: { color: COLORS.textSecondary, fontSize: 13, marginTop: 4, lineHeight: 18 },
  startButton: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, alignSelf: 'flex-start',
    backgroundColor: COLORS.primary, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 9, marginTop: 10,
  },
  startButtonText: { color: 'white', fontSize: 13, fontWeight: '700' },
  dayHeaderRow: { flexDirection: 'row', gap: 3, marginBottom: 6 },
  dayHeaderCell: { alignItems: 'center', paddingVertical: 4, borderRadius: 8 },
  dayHeaderToday: { backgroundColor: withAlpha(COLORS.primary, 0.25) },
  dayHeaderName: { fontSize: 12, fontWeight: '700', color: COLORS.primaryLight, textTransform: 'capitalize' },
  dayHeaderDate: { fontSize: 11, color: COLORS.textMuted, marginTop: 1 },
  dayHeaderDateToday: { color: 'white', fontWeight: '700' },
  personBlock: { marginBottom: 10 },
  personLine: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 5 },
  personDot: { width: 8, height: 8, borderRadius: 4 },
  personName: { flex: 1, fontSize: 14, fontWeight: '600', color: 'white' },
  personHours: { fontSize: 12, color: COLORS.textSecondary, fontWeight: '600' },
  cellRow: { flexDirection: 'row', gap: 3 },
  cell: {
    minHeight: 48,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 2,
    backgroundColor: withAlpha(COLORS.surface, 0.5),
  },
  cellToday: { borderColor: withAlpha(COLORS.primary, 0.8) },
  cellHoliday: { backgroundColor: withAlpha(COLORS.warning, 0.08) },
  shiftChip: {
    width: '100%',
    alignSelf: 'stretch',
    borderWidth: 1,
    borderRadius: 7,
    paddingVertical: 3,
    alignItems: 'center',
    justifyContent: 'center',
    flexGrow: 1,
  },
  shiftChipTime: { fontSize: 11, fontWeight: '700', color: 'white' },
  shiftChipSmall: { fontSize: 9.5, fontWeight: '700', color: 'white', letterSpacing: -0.2 },
  shiftChipPay: { fontSize: 10, fontWeight: '600', color: COLORS.success, marginTop: 1 },
  chipMarks: { flexDirection: 'row', alignItems: 'center', gap: 2, marginTop: 1 },
  conflictDot: { width: 5, height: 5, borderRadius: 2.5, backgroundColor: COLORS.danger },
  leaveBlock: {
    width: '100%', alignSelf: 'stretch', borderWidth: 1, borderRadius: 7, paddingVertical: 4,
    alignItems: 'center', justifyContent: 'center', gap: 1, flexGrow: 1,
  },
  leaveText: { fontSize: 10, fontWeight: '700' },
  gridHint: { fontSize: 12, color: COLORS.textMuted, marginTop: 4, lineHeight: 17 },
  emptyContainer: { alignItems: 'center', paddingVertical: 50 },
  emptyText: { fontSize: 15, color: COLORS.textMuted, marginTop: 14, textAlign: 'center', paddingHorizontal: 24 },
  emptyAddButton: {
    flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 16,
    backgroundColor: COLORS.primary, borderRadius: 12, paddingHorizontal: 18, paddingVertical: 11,
  },
  emptyAddText: { color: 'white', fontSize: 14, fontWeight: '700' },
  dayGroup: { marginBottom: 16 },
  dayGroupTitle: { fontSize: 14, fontWeight: '700', color: COLORS.primaryLight, marginBottom: 8 },
  listCard: {
    flexDirection: 'row', alignItems: 'center', gap: 10,
    backgroundColor: COLORS.surface, borderRadius: 14, padding: 12, marginBottom: 8,
  },
  listBar: { width: 4, alignSelf: 'stretch', borderRadius: 2 },
  listTime: { fontSize: 16, fontWeight: '700', color: 'white' },
  listMeta: { fontSize: 13, color: COLORS.textSecondary, marginTop: 2 },
  listNote: { fontSize: 12, color: COLORS.textSecondary, marginTop: 4, fontStyle: 'italic' },
  listConflict: { fontSize: 12, color: COLORS.danger, marginTop: 4, fontWeight: '600' },
  copyChip: { paddingHorizontal: 10 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between' },
});
