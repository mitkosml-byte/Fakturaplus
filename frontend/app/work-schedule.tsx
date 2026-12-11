import React, { useState, useCallback, useEffect } from 'react';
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
  useWindowDimensions,
} from 'react-native';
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
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { ShiftOccurrence, ShiftRepeatPattern, ScheduleSummary, SchedulePayment, ScheduleLeaveEntry, LeaveType, PublicHoliday } from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, BottomSheet, Avatar, TeamMemberProfileSheet, EdgeScrollRow } from '../src/components';
import { COLORS, CHART_PALETTE, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, readAmount } from '../src/utils/money';
import { paidByTheHour } from '../src/utils/pay';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

const REPEAT_PATTERNS: ShiftRepeatPattern[] = ['none', 'daily', 'weekly', 'monthly'];

function toDateStr(d: Date): string {
  return format(d, 'yyyy-MM-dd');
}
function toTimeStr(d: Date): string {
  return format(d, 'HH:mm');
}
function timeToDate(hhmm: string): Date {
  const [h, m] = hhmm.split(':').map(Number);
  const d = new Date();
  d.setHours(h, m, 0, 0);
  return d;
}
// Trims a round-hour time to just the hour ("09:00" -> "9") so it fits a
// narrow grid cell; anything with minutes is shown in full ("09:30").
function compactTime(t: string): string {
  return t.endsWith(':00') ? String(parseInt(t, 10)) : t;
}
// Deterministic color per team member (from the shared chart palette) so
// the same person reads as the same color across every cell/chip in the
// grid - mirrors how a manager color-codes names on a paper schedule.
function employeeColor(userId: string): string {
  let hash = 0;
  for (let i = 0; i < userId.length; i++) hash = (hash * 31 + userId.charCodeAt(i)) >>> 0;
  return CHART_PALETTE[hash % CHART_PALETTE.length];
}
function weekDates(monday: Date): Date[] {
  return Array.from({ length: 7 }, (_, i) => addDays(monday, i));
}
// Every date from start to end inclusive, as "YYYY-MM-DD" keys - used to
// fan a leave period out into the individual grid cells it covers.
function expandDateRange(startStr: string, endStr: string): string[] {
  const out: string[] = [];
  let d = new Date(`${startStr}T00:00:00`);
  const endD = new Date(`${endStr}T00:00:00`);
  let guard = 0;
  while (d <= endD && guard < 400) {
    out.push(toDateStr(d));
    d = addDays(d, 1);
    guard++;
  }
  return out;
}

const LEAVE_TYPES: LeaveType[] = ['paid', 'unpaid', 'sick'];
const LEAVE_COLORS: Record<LeaveType, string> = {
  paid: COLORS.info,
  unpaid: COLORS.textMuted,
  sick: COLORS.warning,
};

type DirectoryEntry = { user_id: string; name: string; picture: string | null };

export default function WorkScheduleScreen() {
  const router = useRouter();
  const { t, dateLocale } = useTranslation();
  const { user, hasPermission } = useAuth();
  const canManage = hasPermission('manage_budget');
  // Paying hours is payroll - its own right since "Бюджет" was split.
  const canPay = hasPermission('manage_payroll');
  const { width: windowWidth } = useWindowDimensions();

  const [loading, setLoading] = useState(true);
  const [occurrences, setOccurrences] = useState<ShiftOccurrence[]>([]);
  const [summary, setSummary] = useState<ScheduleSummary | null>(null);
  const [directory, setDirectory] = useState<DirectoryEntry[]>([]);
  // null = whole team (managers only - a plain staff member is always
  // implicitly scoped to themselves server-side regardless of this).
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);

  const [modalVisible, setModalVisible] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [formUserId, setFormUserId] = useState('');
  const [shiftDate, setShiftDate] = useState(new Date());
  const [startTime, setStartTime] = useState(new Date());
  const [endTime, setEndTime] = useState(new Date());
  const [repeatPattern, setRepeatPattern] = useState<ShiftRepeatPattern>('none');
  const [repeatUntil, setRepeatUntil] = useState(new Date(Date.now() + 30 * 86400000));
  const [hourlyRate, setHourlyRate] = useState('');
  const [note, setNote] = useState('');
  const [datePickerVisible, setDatePickerVisible] = useState(false);
  const [startPickerVisible, setStartPickerVisible] = useState(false);
  const [endPickerVisible, setEndPickerVisible] = useState(false);
  const [untilPickerVisible, setUntilPickerVisible] = useState(false);
  const [saving, setSaving] = useState(false);

  // Correcting actual hours/pay for ONE occurrence - separate from the
  // edit-series form above, since it never touches the shift template.
  const [adjustModalVisible, setAdjustModalVisible] = useState(false);
  const [adjustingOcc, setAdjustingOcc] = useState<ShiftOccurrence | null>(null);
  const [adjustHours, setAdjustHours] = useState('');
  const [adjustRate, setAdjustRate] = useState('');
  const [adjustReason, setAdjustReason] = useState('');
  const [adjustSaving, setAdjustSaving] = useState(false);

  // "Mark as paid" for the currently selected member's current month -
  // manager-only. monthStart/monthEnd are kept in state (not just local
  // to loadData) so the pay action can reuse the exact same bounds the
  // summary card was computed over.
  const [monthStart, setMonthStart] = useState('');
  const [monthEnd, setMonthEnd] = useState('');
  const [schedulePayment, setSchedulePayment] = useState<SchedulePayment | null>(null);
  const [payingBusy, setPayingBusy] = useState(false);

  // Week grid ("plug and play" view) - employees x days, color per person,
  // tap a cell to add/act on a shift instead of picking a member + date
  // from the full form every time. Managers only; list view is the
  // fallback and the only view a plain staff member ever sees.
  const [viewMode, setViewMode] = useState<'list' | 'grid'>('grid');
  // From the calendar: on the week of the day opened.
  const { date: openedDay } = useLocalSearchParams<{ date?: string }>();
  const [gridWeekStart, setGridWeekStart] = useState<Date>(startOfWeek(
    openedDay && /^\d{4}-\d{2}-\d{2}$/.test(openedDay) ? new Date(`${openedDay}T00:00:00`) : new Date(), { weekStartsOn: 1 },
  ));
  const [copyModalVisible, setCopyModalVisible] = useState(false);
  const [copySource, setCopySource] = useState<ShiftOccurrence | null>(null);
  const [copyTargetDates, setCopyTargetDates] = useState<string[]>([]);
  const [copyApplying, setCopyApplying] = useState(false);

  // Opened by tapping a team member's avatar (grid label or list card) -
  // manager-only aggregated profile + private positive/negative notes.
  const [profileUserId, setProfileUserId] = useState<string | null>(null);

  // Leave + public holidays shown directly in the grid (not just as a
  // conflict flag on a shift that happens to collide) - a manager should
  // see who's already away before planning around them, not after.
  const [leaveEntries, setLeaveEntries] = useState<ScheduleLeaveEntry[]>([]);
  // user_id -> employee_id, for team members linked to a payroll record -
  // leave belongs to that record, so only linked members can get one
  // logged from here.
  const [employeeIdByUserId, setEmployeeIdByUserId] = useState<Record<string, string>>({});
  // Whoever is paid by the hour on the payroll: their card's rate, which a
  // shift without its own takes (seen by whoever keeps the payroll).
  const [cardRateByKey, setCardRateByKey] = useState<Record<string, number>>({});
  const [holidaysByYear, setHolidaysByYear] = useState<Record<number, PublicHoliday[]>>({});

  const [leaveModalVisible, setLeaveModalVisible] = useState(false);
  const [leaveFormUserId, setLeaveFormUserId] = useState('');
  const [leaveType, setLeaveType] = useState<LeaveType>('paid');
  const [leaveStartDate, setLeaveStartDate] = useState(new Date());
  const [leaveEndDate, setLeaveEndDate] = useState(new Date());
  const [leaveNoteText, setLeaveNoteText] = useState('');
  const [leaveStartPickerVisible, setLeaveStartPickerVisible] = useState(false);
  const [leaveEndPickerVisible, setLeaveEndPickerVisible] = useState(false);
  const [leaveSaving, setLeaveSaving] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const now = new Date();
      const start = toDateStr(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7));
      const end = toDateStr(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 60));
      const mStart = toDateStr(new Date(now.getFullYear(), now.getMonth(), 1));
      const mEnd = toDateStr(new Date(now.getFullYear(), now.getMonth() + 1, 0));
      setMonthStart(mStart);
      setMonthEnd(mEnd);

      const filterUserId = canManage ? (selectedUserId || undefined) : undefined;
      const [occData, leaveData, employees] = await Promise.all([
        api.getShiftOccurrences(start, end, filterUserId),
        canManage ? api.getScheduleLeave(start, end) : Promise.resolve({ leave: [] }),
        canManage ? api.getEmployees(true) : Promise.resolve([]),
      ]);
      setOccurrences(occData.occurrences);
      // The people of the schedule are the team (server: services/people) -
      // everyone who works here, with an account or without; each by their
      // key, which shifts, payments and leave all use.
      const team = employees.map((e) => ({ user_id: e.key || e.linked_user_id || `person:${e.id}`, name: e.name, picture: e.picture || null }));
      setDirectory(team);
      setCardRateByKey(Object.fromEntries(employees
        .filter((e) => paidByTheHour(e))
        .map((e) => [e.key || e.linked_user_id || `person:${e.id}`, e.hourly_rate as number])));
      setLeaveEntries(leaveData.leave);
      const linkMap: Record<string, string> = {};
      employees.forEach((e) => { linkMap[e.key || e.linked_user_id || `person:${e.id}`] = e.id; });
      setEmployeeIdByUserId(linkMap);

      // A summary only makes sense for ONE person - skip it in the
      // manager's "whole team" view rather than add up different
      // people's hours/pay into one meaningless total.
      if (!canManage || selectedUserId) {
        setSummary(await api.getScheduleSummary(mStart, mEnd, filterUserId));
      } else {
        setSummary(null);
      }

      if (canManage && selectedUserId) {
        const { payments } = await api.getSchedulePayments(mStart, mEnd, selectedUserId);
        setSchedulePayment(payments[0] || null);
      } else {
        setSchedulePayment(null);
      }
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canManage, selectedUserId]);

  useFocusEffect(useCallback(() => { loadData(); }, [loadData]));

  // Fetches a year's official Bulgarian holidays the first time the grid
  // shows a week touching it (a week only ever spans at most two years,
  // at the Dec/Jan boundary) and caches it - public info, no backend
  // permission gate, so this runs for every viewer of the grid.
  useEffect(() => {
    const years = Array.from(new Set(weekDates(gridWeekStart).map((d) => d.getFullYear())));
    years.forEach((year) => {
      if (holidaysByYear[year]) return;
      api.getPublicHolidays(year)
        .then((list) => setHolidaysByYear((prev) => ({ ...prev, [year]: list })))
        .catch(() => {});
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gridWeekStart]);

  const resetForm = () => {
    setEditingId(null);
    setFormUserId(canManage ? (selectedUserId || '') : (user?.user_id || ''));
    setShiftDate(new Date());
    setStartTime(timeToDate('09:00'));
    setEndTime(timeToDate('17:00'));
    setRepeatPattern('none');
    setRepeatUntil(new Date(Date.now() + 30 * 86400000));
    setHourlyRate('');
    setNote('');
  };

  const openCreateModal = () => {
    resetForm();
    setModalVisible(true);
  };

  const openEditModal = (occ: ShiftOccurrence) => {
    setEditingId(occ.shift_id);
    setFormUserId(occ.user_id);
    setShiftDate(new Date(`${occ.date}T00:00:00`));
    setStartTime(timeToDate(occ.start_time));
    setEndTime(timeToDate(occ.end_time));
    setRepeatPattern(occ.repeat_pattern);
    setRepeatUntil(occ.repeat_until ? new Date(`${occ.repeat_until}T00:00:00`) : new Date(Date.now() + 30 * 86400000));
    // A rate from the person's card stays the card's - kept off the shift,
    // so a new rate on the card reaches it too.
    setHourlyRate(occ.hourly_rate != null && !occ.rate_from_card ? String(occ.hourly_rate) : '');
    setNote(occ.note || '');
    setModalVisible(true);
  };

  const handleSave = async () => {
    if (!formUserId) {
      Alert.alert(t('common.error'), t('schedule.pickMemberError'));
      return;
    }
    if (repeatPattern !== 'none' && toDateStr(repeatUntil) < toDateStr(shiftDate)) {
      Alert.alert(t('common.error'), t('schedule.repeatUntilError'));
      return;
    }
    setSaving(true);
    try {
      const payload = {
        date: toDateStr(shiftDate),
        start_time: toTimeStr(startTime),
        end_time: toTimeStr(endTime),
        repeat_pattern: repeatPattern,
        repeat_until: repeatPattern !== 'none' ? toDateStr(repeatUntil) : undefined,
        hourly_rate: hourlyRate.trim() ? readAmount(hourlyRate) : undefined,
        note: note.trim() || undefined,
      };
      if (editingId) {
        await api.updateShift(editingId, payload);
      } else {
        await api.createShift({ user_id: formUserId, ...payload });
      }
      setModalVisible(false);
      Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.saveError'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = (occ: ShiftOccurrence) => {
    Alert.alert(t('schedule.deleteTitle'), t('schedule.deleteConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            await api.deleteShift(occ.shift_id);
            await loadData();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  const openAdjustModal = (occ: ShiftOccurrence) => {
    setAdjustingOcc(occ);
    setAdjustHours(String(occ.hours));
    setAdjustRate(occ.hourly_rate != null && !occ.rate_from_card ? String(occ.hourly_rate) : '');
    setAdjustReason('');
    setAdjustModalVisible(true);
  };

  const handleSaveAdjustment = async () => {
    if (!adjustingOcc) return;
    const hours = readAmount(adjustHours);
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
      setAdjustModalVisible(false);
      Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.adjustSaveError'));
    } finally {
      setAdjustSaving(false);
    }
  };

  const handleRemoveAdjustment = (occ: ShiftOccurrence) => {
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

  const openAddShiftAt = (userId: string, dateKey: string) => {
    resetForm();
    setFormUserId(userId);
    setShiftDate(new Date(`${dateKey}T00:00:00`));
    setModalVisible(true);
  };

  const handleGridCellPress = (userId: string, dateKey: string, dayOccs: ShiftOccurrence[], leave?: ScheduleLeaveEntry) => {
    if (dayOccs.length === 0 && leave) {
      const range = `${format(new Date(`${leave.start_date}T00:00:00`), 'd MMM', { locale: dateLocale })} - ${format(new Date(`${leave.end_date}T00:00:00`), 'd MMM yyyy', { locale: dateLocale })}`;
      Alert.alert(
        `${leave.employee_name} · ${t(`schedule.leaveType_${leave.leave_type}`)}`,
        leave.note ? `${range}\n${leave.note}` : range,
        [
          { text: t('schedule.addShiftAnyway'), onPress: () => openAddShiftAt(userId, dateKey) },
          { text: t('schedule.deleteLeave'), style: 'destructive', onPress: () => handleDeleteLeave(leave) },
          { text: t('common.cancel'), style: 'cancel' },
        ]
      );
      return;
    }
    if (dayOccs.length === 0) {
      openAddShiftAt(userId, dateKey);
      return;
    }
    const occ = dayOccs[0];
    Alert.alert(`${occ.user_name} · ${occ.start_time}-${occ.end_time}`, undefined, [
      { text: t('schedule.edit'), onPress: () => openEditModal(occ) },
      { text: t('schedule.adjustShort'), onPress: () => openAdjustModal(occ) },
      { text: t('schedule.copyShift'), onPress: () => openCopyModal(occ) },
      { text: t('common.delete'), style: 'destructive', onPress: () => handleDelete(occ) },
      { text: t('common.cancel'), style: 'cancel' },
    ]);
  };

  const handleGridCellLongPress = (userId: string, dateKey: string, dayOccs: ShiftOccurrence[], leave?: ScheduleLeaveEntry) => {
    // Everyone on the grid is a person of the team, so leave is theirs.
    if (dayOccs.length > 0 || leave || !employeeIdByUserId[userId]) return;
    setLeaveFormUserId(userId);
    const d = new Date(`${dateKey}T00:00:00`);
    setLeaveStartDate(d);
    setLeaveEndDate(d);
    setLeaveType('paid');
    setLeaveNoteText('');
    setLeaveModalVisible(true);
  };

  const handleSaveLeave = async () => {
    const employeeId = employeeIdByUserId[leaveFormUserId];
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
      setLeaveModalVisible(false);
      Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.leaveSaveError'));
    } finally {
      setLeaveSaving(false);
    }
  };

  const handleDeleteLeave = (leave: ScheduleLeaveEntry) => {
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

  const openCopyModal = (occ: ShiftOccurrence) => {
    setCopySource(occ);
    setCopyTargetDates([]);
    setCopyModalVisible(true);
  };

  const handleApplyCopy = async () => {
    if (!copySource) return;
    if (copyTargetDates.length === 0) {
      Alert.alert(t('common.error'), t('schedule.copyShiftNoneSelected'));
      return;
    }
    setCopyApplying(true);
    let ok = 0;
    let fail = 0;
    for (const dateKey of copyTargetDates) {
      try {
        await api.createShift({
          user_id: copySource.user_id,
          date: dateKey,
          start_time: copySource.start_time,
          end_time: copySource.end_time,
          repeat_pattern: 'none',
          hourly_rate: copySource.rate_from_card ? undefined : copySource.hourly_rate ?? undefined,
          note: copySource.note ?? undefined,
        });
        ok++;
      } catch {
        fail++;
      }
    }
    setCopyApplying(false);
    setCopyModalVisible(false);
    if (ok > 0) Haptics.success();
    Alert.alert(t('schedule.copyShiftTitle'), t('schedule.copyShiftResult').replace('{ok}', String(ok)).replace('{fail}', String(fail)));
    await loadData();
  };

  const handleMarkPaid = () => {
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
                // Already on formal payroll for the month - only on a yes.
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

  const handleUndoPayment = () => {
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

  const grouped: [string, ShiftOccurrence[]][] = Object.entries(
    occurrences.reduce((acc, occ) => {
      (acc[occ.date] = acc[occ.date] || []).push(occ);
      return acc;
    }, {} as Record<string, ShiftOccurrence[]>)
  ).sort(([a], [b]) => a.localeCompare(b));

  const occurrencesByUserDate: Record<string, Record<string, ShiftOccurrence[]>> = {};
  occurrences.forEach((occ) => {
    if (!occurrencesByUserDate[occ.user_id]) occurrencesByUserDate[occ.user_id] = {};
    (occurrencesByUserDate[occ.user_id][occ.date] = occurrencesByUserDate[occ.user_id][occ.date] || []).push(occ);
  });
  const gridDays = weekDates(gridWeekStart);
  const gridEmployees = selectedUserId ? directory.filter((d) => d.user_id === selectedUserId) : directory;
  const showGrid = canManage && viewMode === 'grid';

  // Day columns default to a fixed 56 (GRID_DAY_MIN_WIDTH) - sized for a
  // phone, where the grid is meant to scroll horizontally (see the
  // `horizontal` ScrollView wrapping it below). On a wide/desktop viewport
  // that fixed width left most of the screen empty instead of using it, so
  // once the available width (content's own 16+16 padding subtracted) is
  // wider than the grid's natural phone-sized width, spread the day columns
  // out to fill it - capped so an ultra-wide monitor doesn't get absurdly
  // wide cells. Narrower than that threshold, this evaluates to exactly
  // GRID_DAY_MIN_WIDTH, so mobile's layout is byte-for-byte unchanged.
  const GRID_LABEL_WIDTH = 96;
  const GRID_DAY_MIN_WIDTH = 56;
  const GRID_DAY_MAX_WIDTH = 140;
  const availableGridWidth = windowWidth - 32;
  const naturalGridWidth = GRID_LABEL_WIDTH + GRID_DAY_MIN_WIDTH * 7;
  const gridDayWidth = availableGridWidth > naturalGridWidth
    ? Math.min(GRID_DAY_MAX_WIDTH, Math.floor((availableGridWidth - GRID_LABEL_WIDTH) / 7))
    : GRID_DAY_MIN_WIDTH;

  const leaveByUserDate: Record<string, Record<string, ScheduleLeaveEntry>> = {};
  leaveEntries.forEach((entry) => {
    expandDateRange(entry.start_date, entry.end_date).forEach((dateKey) => {
      if (!leaveByUserDate[entry.user_id]) leaveByUserDate[entry.user_id] = {};
      leaveByUserDate[entry.user_id][dateKey] = entry;
    });
  });
  const holidaysThisWeek: Record<string, string> = {};
  gridDays.forEach((d) => {
    const dateKey = toDateStr(d);
    const match = (holidaysByYear[d.getFullYear()] || []).find((h) => h.date === dateKey);
    if (match) holidaysThisWeek[dateKey] = match.name;
  });

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title}>{t('schedule.title')}</Text>
            {canManage ? (
              <TouchableOpacity onPress={openCreateModal} style={styles.backButton} accessibilityRole="button" accessibilityLabel={t('schedule.newShift')}>
                <Ionicons name="add" size={24} color="white" />
              </TouchableOpacity>
            ) : (
              <View style={{ width: 40 }} />
            )}
          </View>

          {loading ? (
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color={COLORS.primary} />
            </View>
          ) : (
            <ScrollView style={styles.content} contentContainerStyle={{ paddingBottom: 32 }}>
              {canManage && (
                <View style={styles.viewToggleRow}>
                  <TouchableOpacity
                    style={[styles.viewToggleBtn, viewMode === 'grid' && styles.viewToggleBtnActive]}
                    onPress={() => setViewMode('grid')}
                  >
                    <Ionicons name="grid-outline" size={15} color={viewMode === 'grid' ? 'white' : COLORS.textSecondary} />
                    <Text style={[styles.viewToggleText, viewMode === 'grid' && styles.viewToggleTextActive]}>{t('schedule.viewGrid')}</Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    style={[styles.viewToggleBtn, viewMode === 'list' && styles.viewToggleBtnActive]}
                    onPress={() => setViewMode('list')}
                  >
                    <Ionicons name="list-outline" size={15} color={viewMode === 'list' ? 'white' : COLORS.textSecondary} />
                    <Text style={[styles.viewToggleText, viewMode === 'list' && styles.viewToggleTextActive]}>{t('schedule.viewList')}</Text>
                  </TouchableOpacity>
                </View>
              )}

              {canManage && (
                <EdgeScrollRow style={{ marginBottom: 12 }}>
                  <View style={styles.chipRow}>
                    <TouchableOpacity
                      style={[styles.chip, !selectedUserId && styles.chipActive]}
                      onPress={() => setSelectedUserId(null)}
                    >
                      <Text style={[styles.chipText, !selectedUserId && styles.chipTextActive]}>{t('schedule.wholeTeam')}</Text>
                    </TouchableOpacity>
                    {directory.map((d) => (
                      <TouchableOpacity
                        key={d.user_id}
                        style={[styles.chip, selectedUserId === d.user_id && styles.chipActive]}
                        onPress={() => setSelectedUserId(d.user_id)}
                      >
                        <Text style={[styles.chipText, selectedUserId === d.user_id && styles.chipTextActive]}>{d.name}</Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                </EdgeScrollRow>
              )}

              {summary && (
                <View style={styles.summaryCard}>
                  <View style={styles.summaryItem}>
                    <Text style={styles.summaryValue}>{summary.total_hours}</Text>
                    <Text style={styles.summaryLabel}>{t('schedule.hoursThisMonth')}</Text>
                  </View>
                  <View style={styles.summaryItem}>
                    <Text style={styles.summaryValue}>
                      {summary.on_payroll && !(summary.estimated_pay > 0) ? '—' : formatMoney(summary.estimated_pay)}
                    </Text>
                    <Text style={styles.summaryLabel}>{t(summary.on_payroll ? 'schedule.payInPayroll' : 'schedule.estimatedPay')}</Text>
                  </View>
                  <View style={styles.summaryItem}>
                    <Text style={styles.summaryValue}>{summary.shift_count}</Text>
                    <Text style={styles.summaryLabel}>{t('schedule.shiftsThisMonth')}</Text>
                  </View>
                </View>
              )}
              {summary && (summary.leave_days_excluded ?? 0) > 0 && (
                <Text style={styles.leaveExcludedNote}>
                  {t('schedule.leaveDaysExcluded').replace('{count}', String(summary.leave_days_excluded))}
                </Text>
              )}

              {canManage && canPay && selectedUserId && summary && summary.estimated_pay > 0 && !summary.on_payroll && (
                schedulePayment ? (
                  <View style={styles.paidCard}>
                    <Ionicons name="checkmark-circle" size={18} color={COLORS.success} />
                    <Text style={styles.paidText}>
                      {t('schedule.paidLabel')
                        .replace('{amount}', formatAmount(schedulePayment.amount))
                        .replace('{date}', format(new Date(schedulePayment.created_at), 'd MMM yyyy', { locale: dateLocale }))}
                    </Text>
                    <TouchableOpacity onPress={handleUndoPayment} disabled={payingBusy} hitSlop={8}>
                      <Text style={styles.revertLink}>{t('schedule.undoPaid')}</Text>
                    </TouchableOpacity>
                  </View>
                ) : (
                  <TouchableOpacity style={styles.markPaidButton} onPress={handleMarkPaid} disabled={payingBusy}>
                    {payingBusy ? (
                      <ActivityIndicator color="white" size="small" />
                    ) : (
                      <>
                        <Ionicons name="cash-outline" size={18} color="white" />
                        <Text style={styles.markPaidButtonText}>{t('schedule.markPaid')}</Text>
                      </>
                    )}
                  </TouchableOpacity>
                )
              )}

              {showGrid ? (
                <View style={styles.gridWrap}>
                  <View style={styles.weekNav}>
                    <TouchableOpacity onPress={() => setGridWeekStart(subWeeks(gridWeekStart, 1))} hitSlop={8}>
                      <Ionicons name="chevron-back" size={20} color={COLORS.primaryLight} />
                    </TouchableOpacity>
                    <TouchableOpacity onPress={() => setGridWeekStart(startOfWeek(new Date(), { weekStartsOn: 1 }))}>
                      <Text style={styles.weekNavLabel}>
                        {format(gridDays[0], 'd MMM', { locale: dateLocale })} - {format(gridDays[6], 'd MMM', { locale: dateLocale })}
                      </Text>
                    </TouchableOpacity>
                    <TouchableOpacity onPress={() => setGridWeekStart(addWeeks(gridWeekStart, 1))} hitSlop={8}>
                      <Ionicons name="chevron-forward" size={20} color={COLORS.primaryLight} />
                    </TouchableOpacity>
                  </View>

                  {gridEmployees.length === 0 ? (
                    <View style={styles.emptyContainer}>
                      <Ionicons name="people-outline" size={64} color={COLORS.border} />
                      <Text style={styles.emptyText}>{t('schedule.gridEmptyTeam')}</Text>
                      <TouchableOpacity style={styles.emptyAddButton} onPress={() => router.push('/users-management')} accessibilityRole="button">
                        <Ionicons name="people" size={16} color="white" />
                        <Text style={styles.emptyAddText}>{t('team.toTeam')}</Text>
                      </TouchableOpacity>
                    </View>
                  ) : (
                    <>
                      <Text style={styles.gridHint}>{t('schedule.gridTapHint')}</Text>
                      <ScrollView horizontal showsHorizontalScrollIndicator>
                        <View>
                          <View style={styles.gridRow}>
                            <View style={styles.gridLabelCell} />
                            {gridDays.map((d) => {
                              const dateKey = toDateStr(d);
                              const holidayName = holidaysThisWeek[dateKey];
                              return (
                                <TouchableOpacity
                                  key={dateKey}
                                  style={[styles.gridDayHeaderCell, { width: gridDayWidth }, !!holidayName && styles.gridDayHeaderHoliday]}
                                  onPress={() => holidayName && Alert.alert(holidayName)}
                                  disabled={!holidayName}
                                >
                                  <Text style={[styles.gridDayHeaderText, !!holidayName && styles.gridDayHeaderHolidayText]}>
                                    {format(d, 'EEE', { locale: dateLocale })}
                                  </Text>
                                  <Text style={[styles.gridDayHeaderDate, !!holidayName && styles.gridDayHeaderHolidayText]}>
                                    {format(d, 'd.MM')}
                                  </Text>
                                  {holidayName && <Ionicons name="star" size={8} color={COLORS.warning} />}
                                </TouchableOpacity>
                              );
                            })}
                          </View>
                          {gridEmployees.map((emp) => {
                            const color = employeeColor(emp.user_id);
                            return (
                              <View key={emp.user_id} style={styles.gridRow}>
                                <TouchableOpacity style={styles.gridLabelCell} onPress={() => setProfileUserId(emp.user_id)}>
                                  <View style={[styles.gridColorDot, { backgroundColor: color }]} />
                                  <Avatar uri={emp.picture} name={emp.name} size={20} />
                                  <Text style={styles.gridLabelText} numberOfLines={1}>{emp.name}</Text>
                                </TouchableOpacity>
                                {gridDays.map((d) => {
                                  const dateKey = toDateStr(d);
                                  const dayOccs = occurrencesByUserDate[emp.user_id]?.[dateKey] || [];
                                  const leaveHere = dayOccs.length === 0 ? leaveByUserDate[emp.user_id]?.[dateKey] : undefined;
                                  const leaveColor = leaveHere ? LEAVE_COLORS[leaveHere.leave_type] : undefined;
                                  return (
                                    <TouchableOpacity
                                      key={dateKey}
                                      style={[styles.gridCell, { width: gridDayWidth }, !!holidaysThisWeek[dateKey] && styles.gridCellHoliday]}
                                      onPress={() => handleGridCellPress(emp.user_id, dateKey, dayOccs, leaveHere)}
                                      onLongPress={() => handleGridCellLongPress(emp.user_id, dateKey, dayOccs, leaveHere)}
                                    >
                                      {dayOccs.length > 0 ? (
                                        dayOccs.map((occ) => (
                                          <View
                                            key={occ.shift_id}
                                            style={[styles.gridShiftChip, { backgroundColor: `${color}33`, borderColor: color }]}
                                          >
                                            <Text style={[styles.gridShiftChipText, { color }]} numberOfLines={1}>
                                              {compactTime(occ.start_time)}-{compactTime(occ.end_time)}
                                            </Text>
                                            <View style={styles.gridChipIcons}>
                                              {occ.leave_conflict && <View style={styles.gridConflictDot} />}
                                              {occ.adjusted && <Ionicons name="calculator" size={8} color={COLORS.warning} />}
                                            </View>
                                          </View>
                                        ))
                                      ) : leaveHere ? (
                                        <View style={[styles.gridLeaveBlock, { borderColor: leaveColor, backgroundColor: `${leaveColor}22` }]}>
                                          <Ionicons name="moon" size={10} color={leaveColor} />
                                          <Text style={[styles.gridLeaveText, { color: leaveColor }]} numberOfLines={1}>
                                            {t(`schedule.leaveShort_${leaveHere.leave_type}`)}
                                          </Text>
                                        </View>
                                      ) : (
                                        <Ionicons name="add" size={14} color={COLORS.textMuted} />
                                      )}
                                    </TouchableOpacity>
                                  );
                                })}
                              </View>
                            );
                          })}
                        </View>
                      </ScrollView>
                    </>
                  )}
                </View>
              ) : (
                <>
              {grouped.length === 0 && (
                <View style={styles.emptyContainer}>
                  <Ionicons name="calendar-outline" size={64} color={COLORS.border} />
                  <Text style={styles.emptyText}>{t('schedule.noShifts')}</Text>
                </View>
              )}

              {grouped.map(([dateKey, dayOccs]) => (
                <View key={dateKey} style={styles.dayGroup}>
                  <Text style={styles.dayHeader}>
                    {format(new Date(`${dateKey}T00:00:00`), 'EEEE, d MMMM yyyy', { locale: dateLocale })}
                  </Text>
                  {dayOccs.map((occ) => (
                    <View key={`${occ.shift_id}-${occ.date}`} style={styles.shiftCard}>
                      <View style={styles.shiftRow}>
                        <View style={styles.shiftTimeBlock}>
                          <Ionicons name="time-outline" size={16} color={COLORS.primary} />
                          <Text style={styles.shiftTime}>{occ.start_time} - {occ.end_time}</Text>
                          {occ.adjusted ? (
                            <>
                              <Text style={styles.shiftHoursStrike}>{occ.scheduled_hours}ч</Text>
                              <Text style={styles.shiftHoursAdjusted}>→ {occ.hours}ч</Text>
                            </>
                          ) : (
                            <Text style={styles.shiftHours}>({occ.hours}ч)</Text>
                          )}
                        </View>
                        {canManage && (
                          <View style={styles.shiftActions}>
                            <TouchableOpacity onPress={() => openAdjustModal(occ)} hitSlop={8}>
                              <Ionicons name="calculator-outline" size={18} color={COLORS.warning} />
                            </TouchableOpacity>
                            <TouchableOpacity onPress={() => openCopyModal(occ)} hitSlop={8}>
                              <Ionicons name="copy-outline" size={18} color={COLORS.textSecondary} />
                            </TouchableOpacity>
                            <TouchableOpacity onPress={() => openEditModal(occ)} hitSlop={8}>
                              <Ionicons name="create-outline" size={18} color={COLORS.primary} />
                            </TouchableOpacity>
                            <TouchableOpacity onPress={() => handleDelete(occ)} hitSlop={8}>
                              <Ionicons name="trash-outline" size={18} color={COLORS.danger} />
                            </TouchableOpacity>
                          </View>
                        )}
                      </View>

                      {(canManage && !selectedUserId) && (
                        <TouchableOpacity style={styles.shiftMemberRow} onPress={() => setProfileUserId(occ.user_id)}>
                          <Avatar uri={directory.find((d) => d.user_id === occ.user_id)?.picture} name={occ.user_name} size={18} />
                          <Text style={styles.shiftMemberName}>{occ.user_name}</Text>
                        </TouchableOpacity>
                      )}

                      <View style={styles.shiftFooter}>
                        {occ.repeat_pattern !== 'none' && (
                          <Text style={styles.shiftBadge}>{t(`schedule.repeat_${occ.repeat_pattern}`)}</Text>
                        )}
                        {occ.hourly_rate != null && (
                          <Text style={styles.shiftMeta}>{formatMoney(occ.hourly_rate)}/ч</Text>
                        )}
                      </View>
                      {occ.note ? <Text style={styles.shiftNote}>{occ.note}</Text> : null}
                      {occ.leave_conflict && (
                        <View style={styles.conflictRow}>
                          <Ionicons name="alert-circle" size={14} color={COLORS.danger} />
                          <Text style={styles.conflictText}>{t('schedule.leaveConflict')}</Text>
                        </View>
                      )}
                      {occ.adjusted && (
                        <View style={styles.adjustedRow}>
                          <Ionicons name="calculator-outline" size={14} color={COLORS.warning} />
                          <Text style={styles.adjustedText}>
                            {t('schedule.adjustedBy').replace('{name}', occ.adjusted_by_name || '?')}
                            {occ.adjustment_reason ? `: ${occ.adjustment_reason}` : ''}
                          </Text>
                          {canManage && (
                            <TouchableOpacity onPress={() => handleRemoveAdjustment(occ)} hitSlop={8}>
                              <Text style={styles.revertLink}>{t('schedule.revert')}</Text>
                            </TouchableOpacity>
                          )}
                        </View>
                      )}
                    </View>
                  ))}
                </View>
              ))}
                </>
              )}
            </ScrollView>
          )}

          <BottomSheet visible={modalVisible} onClose={() => setModalVisible(false)}>
            <View style={styles.modalContent}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={styles.modalTitle}>
                  {editingId ? t('schedule.editShift') : t('schedule.newShift')}
                </Text>

                {canManage && (
                  <>
                    <Text style={styles.inputLabel}>{t('schedule.member')}</Text>
                    {editingId ? (
                      <Text style={styles.pickerButtonText}>
                        {directory.find((d) => d.user_id === formUserId)?.name || formUserId}
                      </Text>
                    ) : (
                      <View style={styles.chipRow}>
                        {directory.map((d) => (
                          <TouchableOpacity
                            key={d.user_id}
                            style={[styles.chip, formUserId === d.user_id && styles.chipActive]}
                            onPress={() => setFormUserId(d.user_id)}
                          >
                            <Text style={[styles.chipText, formUserId === d.user_id && styles.chipTextActive]}>{d.name}</Text>
                          </TouchableOpacity>
                        ))}
                      </View>
                    )}
                  </>
                )}

                <Text style={styles.inputLabel}>{t('schedule.date')}</Text>
                <TouchableOpacity style={styles.pickerButton} onPress={() => setDatePickerVisible(true)}>
                  <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                  <Text style={styles.pickerButtonText}>{format(shiftDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                </TouchableOpacity>

                <View style={styles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.inputLabel}>{t('schedule.startTime')}</Text>
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setStartPickerVisible(true)}>
                      <Ionicons name="time-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{toTimeStr(startTime)}</Text>
                    </TouchableOpacity>
                  </View>
                  <View style={{ width: 12 }} />
                  <View style={{ flex: 1 }}>
                    <Text style={styles.inputLabel}>{t('schedule.endTime')}</Text>
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setEndPickerVisible(true)}>
                      <Ionicons name="time-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{toTimeStr(endTime)}</Text>
                    </TouchableOpacity>
                  </View>
                </View>

                <Text style={styles.inputLabel}>{t('schedule.repeat')}</Text>
                <View style={styles.chipRow}>
                  {REPEAT_PATTERNS.map((p) => (
                    <TouchableOpacity
                      key={p}
                      style={[styles.chip, repeatPattern === p && styles.chipActive]}
                      onPress={() => setRepeatPattern(p)}
                    >
                      <Text style={[styles.chipText, repeatPattern === p && styles.chipTextActive]}>{t(`schedule.repeat_${p}`)}</Text>
                    </TouchableOpacity>
                  ))}
                </View>

                {repeatPattern !== 'none' && (
                  <>
                    <Text style={styles.inputLabel}>{t('schedule.repeatUntil')}</Text>
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setUntilPickerVisible(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{format(repeatUntil, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                    {editingId && <Text style={styles.hint}>{t('schedule.editAffectsSeries')}</Text>}
                  </>
                )}

                <Text style={styles.inputLabel}>{t('schedule.hourlyRate')}</Text>
                <TextInput
                  style={styles.input}
                  value={hourlyRate}
                  onChangeText={setHourlyRate}
                  placeholder={t('schedule.hourlyRatePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  keyboardType="decimal-pad"
                />
                {cardRateByKey[formUserId] !== undefined && (
                  <Text style={styles.hint}>
                    {t('schedule.rateFromCard').replace('{rate}', t('payroll.perHour').replace('{amount}', formatMoney(cardRateByKey[formUserId])))}
                  </Text>
                )}

                <Text style={styles.inputLabel}>{t('schedule.note')}</Text>
                <TextInput
                  style={[styles.input, { height: 60 }]}
                  value={note}
                  onChangeText={setNote}
                  placeholder={t('schedule.notePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                />

              </ScrollView>
              <TouchableOpacity
                style={[styles.saveButton, saving && { opacity: 0.6 }]}
                onPress={handleSave}
                disabled={saving}
              >
                {saving ? <ActivityIndicator color="white" /> : <Text style={styles.saveButtonText}>{t('common.save')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={styles.cancelButton} onPress={() => setModalVisible(false)}>
                <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <BottomSheet visible={adjustModalVisible} onClose={() => setAdjustModalVisible(false)}>
            <View style={styles.modalContent}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={styles.modalTitle}>{t('schedule.adjustTitle')}</Text>
                {adjustingOcc && (
                  <Text style={styles.hint}>
                    {format(new Date(`${adjustingOcc.date}T00:00:00`), 'd MMM yyyy', { locale: dateLocale })} · {adjustingOcc.user_name} · {t('schedule.scheduled')}: {adjustingOcc.scheduled_hours}ч
                  </Text>
                )}

                <Text style={styles.inputLabel}>{t('schedule.actualHours')}</Text>
                <TextInput
                  style={styles.input}
                  value={adjustHours}
                  onChangeText={setAdjustHours}
                  keyboardType="decimal-pad"
                  placeholder={t('schedule.hourlyRatePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                />

                <Text style={styles.inputLabel}>{t('schedule.actualRate')}</Text>
                <TextInput
                  style={styles.input}
                  value={adjustRate}
                  onChangeText={setAdjustRate}
                  keyboardType="decimal-pad"
                  placeholder={t('schedule.hourlyRatePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                />

                <Text style={styles.inputLabel}>{t('schedule.adjustReason')}</Text>
                <TextInput
                  style={[styles.input, { height: 70 }]}
                  value={adjustReason}
                  onChangeText={setAdjustReason}
                  placeholder={t('schedule.adjustReasonPlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                />

              </ScrollView>
              <TouchableOpacity
                style={[styles.saveButton, adjustSaving && { opacity: 0.6 }]}
                onPress={handleSaveAdjustment}
                disabled={adjustSaving}
              >
                {adjustSaving ? <ActivityIndicator color="white" /> : <Text style={styles.saveButtonText}>{t('common.save')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={styles.cancelButton} onPress={() => setAdjustModalVisible(false)}>
                <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <BottomSheet visible={copyModalVisible} onClose={() => setCopyModalVisible(false)}>
            <View style={styles.modalContent}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={styles.modalTitle}>{t('schedule.copyShiftTitle')}</Text>
                {copySource && (
                  <Text style={styles.hint}>
                    {copySource.user_name} · {copySource.start_time}-{copySource.end_time}
                  </Text>
                )}
                <Text style={[styles.inputLabel, { marginTop: 12 }]}>{t('schedule.copyShiftHint')}</Text>
                <View style={styles.chipRow}>
                  {copySource &&
                    weekDates(startOfWeek(new Date(`${copySource.date}T00:00:00`), { weekStartsOn: 1 }))
                      .filter((d) => toDateStr(d) !== copySource.date)
                      .map((d) => {
                        const dateKey = toDateStr(d);
                        const active = copyTargetDates.includes(dateKey);
                        return (
                          <TouchableOpacity
                            key={dateKey}
                            style={[styles.chip, active && styles.chipActive]}
                            onPress={() =>
                              setCopyTargetDates((prev) =>
                                active ? prev.filter((x) => x !== dateKey) : [...prev, dateKey]
                              )
                            }
                          >
                            <Text style={[styles.chipText, active && styles.chipTextActive]}>
                              {format(d, 'EEE d', { locale: dateLocale })}
                            </Text>
                          </TouchableOpacity>
                        );
                      })}
                </View>

              </ScrollView>
              <TouchableOpacity
                style={[styles.saveButton, copyApplying && { opacity: 0.6 }]}
                onPress={handleApplyCopy}
                disabled={copyApplying}
              >
                {copyApplying ? <ActivityIndicator color="white" /> : <Text style={styles.saveButtonText}>{t('schedule.copyShiftApply')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={styles.cancelButton} onPress={() => setCopyModalVisible(false)}>
                <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
            </View>
          </BottomSheet>

          <BottomSheet visible={leaveModalVisible} onClose={() => setLeaveModalVisible(false)}>
            <View style={styles.modalContent}>
              <ScrollView keyboardShouldPersistTaps="handled">
                <Text style={styles.modalTitle}>{t('schedule.addLeaveTitle')}</Text>
                <Text style={styles.hint}>{directory.find((d) => d.user_id === leaveFormUserId)?.name}</Text>

                <Text style={styles.inputLabel}>{t('schedule.leaveType')}</Text>
                <View style={styles.chipRow}>
                  {LEAVE_TYPES.map((lt) => (
                    <TouchableOpacity
                      key={lt}
                      style={[styles.chip, leaveType === lt && styles.chipActive]}
                      onPress={() => setLeaveType(lt)}
                    >
                      <Text style={[styles.chipText, leaveType === lt && styles.chipTextActive]}>{t(`schedule.leaveType_${lt}`)}</Text>
                    </TouchableOpacity>
                  ))}
                </View>

                <View style={styles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.inputLabel}>{t('schedule.startDate')}</Text>
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setLeaveStartPickerVisible(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{format(leaveStartDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                  </View>
                  <View style={{ width: 12 }} />
                  <View style={{ flex: 1 }}>
                    <Text style={styles.inputLabel}>{t('schedule.endDate')}</Text>
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setLeaveEndPickerVisible(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{format(leaveEndDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                  </View>
                </View>

                <Text style={styles.inputLabel}>{t('schedule.note')}</Text>
                <TextInput
                  style={[styles.input, { height: 60 }]}
                  value={leaveNoteText}
                  onChangeText={setLeaveNoteText}
                  placeholder={t('schedule.notePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                />

              </ScrollView>
              <TouchableOpacity
                style={[styles.saveButton, leaveSaving && { opacity: 0.6 }]}
                onPress={handleSaveLeave}
                disabled={leaveSaving}
              >
                {leaveSaving ? <ActivityIndicator color="white" /> : <Text style={styles.saveButtonText}>{t('common.save')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity style={styles.cancelButton} onPress={() => setLeaveModalVisible(false)}>
                <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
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

          <DateTimePickerModal
            isVisible={datePickerVisible}
            mode="date"
            date={shiftDate}
            onConfirm={(d) => { setShiftDate(d); setDatePickerVisible(false); }}
            onCancel={() => setDatePickerVisible(false)}
          />
          <DateTimePickerModal
            isVisible={startPickerVisible}
            mode="time"
            date={startTime}
            onConfirm={(d) => { setStartTime(d); setStartPickerVisible(false); }}
            onCancel={() => setStartPickerVisible(false)}
          />
          <DateTimePickerModal
            isVisible={endPickerVisible}
            mode="time"
            date={endTime}
            onConfirm={(d) => { setEndTime(d); setEndPickerVisible(false); }}
            onCancel={() => setEndPickerVisible(false)}
          />
          <DateTimePickerModal
            isVisible={untilPickerVisible}
            mode="date"
            date={repeatUntil}
            onConfirm={(d) => { setRepeatUntil(d); setUntilPickerVisible(false); }}
            onCancel={() => setUntilPickerVisible(false)}
          />

          <TeamMemberProfileSheet
            visible={!!profileUserId}
            userId={profileUserId}
            onClose={() => setProfileUserId(null)}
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
  backButton: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: COLORS.surface,
    justifyContent: 'center',
    alignItems: 'center',
  },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  content: { flex: 1, padding: 16 },
  emptyContainer: { alignItems: 'center', paddingVertical: 60 },
  emptyText: { fontSize: 16, color: COLORS.textMuted, marginTop: 16, textAlign: 'center', paddingHorizontal: 24 },
  emptyAddButton: {
    flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 16,
    backgroundColor: COLORS.primary, borderRadius: 12, paddingHorizontal: 18, paddingVertical: 11,
  },
  emptyAddText: { color: 'white', fontSize: 14, fontWeight: '700' },
  leaveExcludedNote: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: -4,
    marginBottom: 10,
    paddingHorizontal: 4,
  },
  summaryCard: {
    flexDirection: 'row',
    backgroundColor: COLORS.surface,
    borderRadius: 14,
    padding: 16,
    marginBottom: 16,
    justifyContent: 'space-around',
  },
  // Equal thirds: a long label wraps instead of running into the next.
  summaryItem: { alignItems: 'center', flex: 1, paddingHorizontal: 4 },
  summaryValue: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  summaryLabel: { fontSize: 12, color: COLORS.textMuted, marginTop: 2, textAlign: 'center' },
  markPaidButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    backgroundColor: COLORS.success,
    borderRadius: 12,
    paddingVertical: 12,
    marginBottom: 16,
  },
  markPaidButtonText: { color: 'white', fontWeight: 'bold', fontSize: 15 },
  paidCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 12,
    marginBottom: 16,
  },
  paidText: { flex: 1, fontSize: 12, color: COLORS.textSecondary },
  viewToggleRow: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  viewToggleBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 10,
    backgroundColor: COLORS.surface,
  },
  viewToggleBtnActive: { backgroundColor: COLORS.primary },
  viewToggleText: { fontSize: 12, fontWeight: '600', color: COLORS.textSecondary },
  viewToggleTextActive: { color: 'white' },
  gridWrap: { marginBottom: 16 },
  weekNav: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 16,
    marginBottom: 10,
  },
  weekNavLabel: { fontSize: 14, fontWeight: '700', color: 'white', textTransform: 'capitalize' },
  gridHint: { fontSize: 12, color: COLORS.textMuted, marginBottom: 8 },
  gridRow: { flexDirection: 'row' },
  gridLabelCell: {
    width: 96,
    paddingVertical: 6,
    paddingRight: 6,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  gridColorDot: { width: 6, height: 6, borderRadius: 3 },
  gridLabelText: { fontSize: 12, color: COLORS.textSubtle, flexShrink: 1 },
  gridDayHeaderCell: { width: 56, alignItems: 'center', paddingBottom: 8 },
  gridDayHeaderHoliday: { backgroundColor: 'rgba(245, 158, 11, 0.12)', borderRadius: 8 },
  gridDayHeaderText: { fontSize: 12, fontWeight: '700', color: COLORS.primaryLight, textTransform: 'capitalize' },
  gridDayHeaderHolidayText: { color: COLORS.warning },
  gridDayHeaderDate: { fontSize: 12, color: COLORS.textMuted, marginTop: 1 },
  gridCell: {
    width: 56,
    minHeight: 44,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    marginRight: 2,
    marginBottom: 2,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 2,
  },
  gridCellHoliday: { backgroundColor: 'rgba(245, 158, 11, 0.06)' },
  gridLeaveBlock: {
    width: '100%',
    borderWidth: 1,
    borderRadius: 6,
    paddingVertical: 4,
    alignItems: 'center',
    gap: 1,
  },
  gridLeaveText: { fontSize: 12, fontWeight: '700' },
  gridShiftChip: {
    width: '100%',
    borderWidth: 1,
    borderRadius: 6,
    paddingVertical: 3,
    paddingHorizontal: 2,
    alignItems: 'center',
  },
  gridShiftChipText: { fontSize: 12, fontWeight: '700' },
  gridChipIcons: { flexDirection: 'row', alignItems: 'center', gap: 2, marginTop: 1 },
  gridConflictDot: { width: 5, height: 5, borderRadius: 2.5, backgroundColor: COLORS.danger },
  dayGroup: { marginBottom: 18 },
  dayHeader: {
    fontSize: 14,
    fontWeight: '700',
    color: COLORS.primaryLight,
    textTransform: 'capitalize',
    marginBottom: 8,
  },
  shiftCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 14,
    padding: 14,
    marginBottom: 8,
  },
  shiftRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  shiftTimeBlock: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  shiftTime: { fontSize: 15, fontWeight: '600', color: 'white' },
  shiftHours: { fontSize: 12, color: COLORS.textMuted },
  shiftHoursStrike: { fontSize: 12, color: COLORS.textMuted, textDecorationLine: 'line-through' },
  shiftHoursAdjusted: { fontSize: 12, color: COLORS.warning, fontWeight: '700' },
  shiftActions: { flexDirection: 'row', gap: 14 },
  shiftMemberRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8 },
  shiftMemberName: { fontSize: 13, color: COLORS.textSecondary },
  shiftFooter: { flexDirection: 'row', gap: 10, marginTop: 8 },
  shiftBadge: {
    fontSize: 11,
    fontWeight: '600',
    color: COLORS.primary,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 8,
  },
  shiftMeta: { fontSize: 12, color: COLORS.textMuted, alignSelf: 'center' },
  shiftNote: { fontSize: 12, color: COLORS.textSecondary, marginTop: 6, fontStyle: 'italic' },
  conflictRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8 },
  conflictText: { fontSize: 12, color: COLORS.danger, fontWeight: '600' },
  adjustedRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8, flexWrap: 'wrap' },
  adjustedText: { fontSize: 12, color: COLORS.warning, flexShrink: 1 },
  revertLink: { fontSize: 12, color: COLORS.primary, fontWeight: '600', textDecorationLine: 'underline' },
  modalContent: {
    flexShrink: 1,
    backgroundColor: COLORS.surface,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    padding: 24,
    maxHeight: '90%',
  },
  modalTitle: { fontSize: 20, fontWeight: 'bold', color: 'white', marginBottom: 16 },
  inputLabel: { fontSize: 13, color: COLORS.textSecondary, marginBottom: 6, marginTop: 12 },
  input: {
    backgroundColor: COLORS.background,
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 10,
    color: 'white',
    fontSize: 15,
  },
  pickerButton: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: COLORS.background,
    borderRadius: 10,
    paddingHorizontal: 14,
    paddingVertical: 12,
  },
  pickerButtonText: { color: 'white', fontSize: 14 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between' },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 20,
    backgroundColor: COLORS.background,
  },
  chipActive: { backgroundColor: COLORS.primary },
  chipText: { fontSize: 13, color: COLORS.textSecondary, fontWeight: '500' },
  chipTextActive: { color: 'white' },
  hint: { fontSize: 12, color: COLORS.textMuted, marginTop: 6 },
  saveButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: 'center',
    marginTop: 20,
  },
  saveButtonText: { color: 'white', fontWeight: 'bold', fontSize: 16 },
  cancelButton: { alignItems: 'center', paddingVertical: 14 },
  cancelButtonText: { color: COLORS.textSecondary, fontSize: 14 },
});
