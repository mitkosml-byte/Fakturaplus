import React, { useState, useCallback, useMemo, useRef } from 'react';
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
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter, useFocusEffect, useLocalSearchParams } from 'expo-router';
import DateTimePickerModal from '../src/components/AppDateTimePicker';
import { format } from 'date-fns/format';
import { addDays } from 'date-fns/addDays';
import { parseISO } from 'date-fns/parseISO';
import { Alert } from '../src/utils/alert';
import { api } from '../src/services/api';
import { CalendarEvent, CalendarGroup, CalendarItem, CalendarItemKind, CalendarView } from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { ScreenEnter, BottomSheet, EdgeScrollRow } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatMoney } from '../src/utils/money';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

const REMINDER_OPTIONS: { key: string; minutes: number | null }[] = [
  { key: 'none', minutes: null },
  { key: 'min15', minutes: 15 },
  { key: 'hour1', minutes: 60 },
  { key: 'day1', minutes: 1440 },
];

// Each kind of dated thing, in the colour of its group.
const GROUP_COLOR: Record<CalendarGroup, string> = {
  deadlines: COLORS.warning,
  money: COLORS.success,
  team: COLORS.info,
  events: COLORS.primary,
  days: COLORS.pink,
};
const KIND_ICON: Record<CalendarItemKind, keyof typeof Ionicons.glyphMap> = {
  event: 'calendar-outline',
  deadline: 'alarm-outline',
  payable: 'arrow-up-circle-outline',
  receivable: 'arrow-down-circle-outline',
  subscription: 'repeat-outline',
  recurring: 'refresh-outline',
  payroll: 'wallet-outline',
  personal: 'person-circle-outline',
  vat: 'calculator-outline',
  leave: 'airplane-outline',
  sick: 'medkit-outline',
  holiday_work: 'briefcase-outline',
  shift: 'time-outline',
  shifts: 'people-outline',
  birthday: 'gift-outline',
  holiday: 'flag-outline',
  day_off: 'moon-outline',
  day_on: 'sunny-outline',
};
const DEADLINE_ICON: Record<string, keyof typeof Ionicons.glyphMap> = {
  insurance: 'shield-checkmark-outline',
  inspection: 'construct-outline',
  contract: 'document-text-outline',
  accountant: 'calculator-outline',
  tax: 'receipt-outline',
  license: 'ribbon-outline',
};
const FILTERS: { key: CalendarGroup | 'all'; label: string }[] = [
  { key: 'all', label: 'calendar.filterAll' },
  { key: 'money', label: 'calendar.filterMoney' },
  { key: 'deadlines', label: 'calendar.filterDeadlines' },
  { key: 'team', label: 'calendar.filterTeam' },
  { key: 'events', label: 'calendar.filterEvents' },
];

const DAY = /^\d{4}-\d{2}-\d{2}$/;

function toDateStr(d: Date): string {
  return format(d, 'yyyy-MM-dd');
}
function toTimeStr(d: Date): string {
  return format(d, 'HH:mm');
}
function nextDay(day: string): string {
  return toDateStr(addDays(parseISO(day), 1));
}
// An item on a day: its own, or one of the days of a leave.
function covers(item: CalendarItem, day: string): boolean {
  return item.date === day || (!!item.until && item.date <= day && day <= item.until);
}

// The business's calendar: every dated thing the program keeps - the
// deadlines, the money due, the VAT, leave, shifts, birthdays, holidays
// and the calendar's own events - each opening its own screen. Nothing is
// entered here twice: what is shown comes from where it is kept, and only
// what the viewer may see (server: routers/calendar.py).
export default function CalendarScreen() {
  const router = useRouter();
  const { t, language, dateLocale } = useTranslation();
  const { user } = useAuth();
  const params = useLocalSearchParams<{ date?: string }>();
  const opened = params.date && DAY.test(params.date) ? params.date : null;

  const [month, setMonth] = useState<Date>(() => {
    const base = opened ? parseISO(opened) : new Date();
    return new Date(base.getFullYear(), base.getMonth(), 1);
  });
  const [view, setView] = useState<CalendarView | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [selected, setSelected] = useState<string | null>(opened);
  const [filter, setFilter] = useState<CalendarGroup | 'all'>('all');

  const [modalVisible, setModalVisible] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [eventDate, setEventDate] = useState<Date>(new Date());
  const [hasTime, setHasTime] = useState(false);
  const [eventTime, setEventTime] = useState<Date>(new Date());
  const [visibility, setVisibility] = useState<'personal' | 'shared'>('personal');
  const [reminderKey, setReminderKey] = useState('none');
  const [datePickerVisible, setDatePickerVisible] = useState(false);
  const [timePickerVisible, setTimePickerVisible] = useState(false);
  const [saving, setSaving] = useState(false);

  const monthStart = toDateStr(month);
  const monthEnd = toDateStr(new Date(month.getFullYear(), month.getMonth() + 1, 0));

  // Months turned quickly: only the answer for the month on screen counts.
  const asked = useRef('');
  const load = useCallback(async () => {
    const range = `${monthStart}:${monthEnd}`;
    asked.current = range;
    try {
      const answer = await api.getCalendar(monthStart, monthEnd, language);
      if (asked.current === range) setView(answer);
    } catch (error: any) {
      if (asked.current === range) Alert.alert(t('common.error'), error.message);
    } finally {
      if (asked.current === range) setLoading(false);
    }
  }, [monthStart, monthEnd, language, t]);

  useFocusEffect(useCallback(() => { load(); }, [load]));

  const onRefresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const changeMonth = (delta: number) => {
    setLoading(true);
    setSelected(null);
    setMonth((current) => new Date(current.getFullYear(), current.getMonth() + delta, 1));
  };

  const today = view?.today || toDateStr(new Date());
  const isCurrentMonth = monthStart <= today && today <= monthEnd;
  const allItems = useMemo(() => view?.items || [], [view]);
  const items = useMemo(
    () => allItems.filter((item) => filter === 'all' || item.group === filter),
    [allItems, filter],
  );
  // The groups there are this month - a filter only for what is there.
  const filters = useMemo(
    () => FILTERS.filter((f) => f.key === 'all' || allItems.some((item) => item.group === f.key)),
    [allItems],
  );

  // The month's grid: a dot of each group a day has (and a red one for what is late).
  const marks = useMemo(() => {
    const byDay: Record<string, { groups: CalendarGroup[]; overdue: boolean }> = {};
    for (const item of items) {
      const last = item.until && item.until > item.date ? item.until : item.date;
      for (let day = item.date, guard = 0; day <= last && guard < 62; day = nextDay(day), guard += 1) {
        const mark = byDay[day] || (byDay[day] = { groups: [], overdue: false });
        if (!mark.groups.includes(item.group)) mark.groups.push(item.group);
        if (item.overdue) mark.overdue = true;
      }
    }
    return byDay;
  }, [items]);

  const weeks = useMemo(() => {
    const first = new Date(month.getFullYear(), month.getMonth(), 1);
    const offset = (first.getDay() + 6) % 7;
    const days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
    const cells: (string | null)[] = Array(offset).fill(null);
    for (let d = 1; d <= days; d += 1) cells.push(toDateStr(new Date(month.getFullYear(), month.getMonth(), d)));
    while (cells.length % 7) cells.push(null);
    const rows: (string | null)[][] = [];
    for (let i = 0; i < cells.length; i += 7) rows.push(cells.slice(i, i + 7));
    return rows;
  }, [month]);
  const weekdayNames = useMemo(
    () => Array.from({ length: 7 }, (_, i) => format(new Date(2024, 0, 1 + i), 'EEEEEE', { locale: dateLocale })),
    [dateLocale],
  );

  // What the list shows: a day's own, or - for this month - what is late
  // and what is ahead; another month whole.
  const overdue = useMemo(
    () => (!selected && isCurrentMonth ? items.filter((item) => item.overdue && item.date < today) : []),
    [items, selected, isCurrentMonth, today],
  );
  const days = useMemo(() => {
    const listed = selected
      ? items.filter((item) => covers(item, selected))
      : items.filter((item) => !isCurrentMonth || item.date >= today || (!!item.until && item.until >= today) || false)
        .filter((item) => !(item.overdue && item.date < today && isCurrentMonth));
    const byDay = new Map<string, CalendarItem[]>();
    for (const item of listed) {
      const day = selected || (isCurrentMonth && item.date < today ? today : item.date);
      if (!byDay.has(day)) byDay.set(day, []);
      byDay.get(day)!.push(item);
    }
    return Array.from(byDay.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [items, selected, isCurrentMonth, today]);

  const resetForm = (day?: string) => {
    setEditingId(null);
    setTitle('');
    setDescription('');
    setEventDate(day ? parseISO(day) : new Date());
    setHasTime(false);
    setEventTime(new Date());
    setVisibility('personal');
    setReminderKey('none');
  };

  const openCreateModal = (day?: string) => {
    resetForm(day);
    setModalVisible(true);
  };

  const openEditModal = (ev: CalendarEvent) => {
    setEditingId(ev.id);
    setTitle(ev.title);
    setDescription(ev.description || '');
    setEventDate(new Date(`${ev.event_date}T00:00:00`));
    setHasTime(!!ev.event_time);
    if (ev.event_time) {
      setEventTime(new Date(`${ev.event_date}T${ev.event_time}:00`));
    }
    setVisibility(ev.visibility);
    const match = REMINDER_OPTIONS.find((o) => o.minutes === (ev.reminder_minutes_before ?? null));
    setReminderKey(match ? match.key : 'none');
    setModalVisible(true);
  };

  // Adding: an event here, a deadline where deadlines are kept - on the
  // day chosen, else today (or the month's first day).
  const addOn = selected || (isCurrentMonth ? today : monthStart);
  const addDeadline = () => router.push(`/deadlines?new=1&date=${addOn}`);
  const onAdd = () => {
    const can = view?.can;
    if (can?.events && can?.deadlines) {
      Alert.alert(t('calendar.addWhat'), undefined, [
        { text: t('calendar.addEvent'), onPress: () => openCreateModal(addOn) },
        { text: t('calendar.addDeadline'), onPress: addDeadline },
        { text: t('common.cancel'), style: 'cancel' },
      ]);
    } else if (can?.events) {
      openCreateModal(addOn);
    } else if (can?.deadlines) {
      addDeadline();
    }
  };

  const openItem = (item: CalendarItem) => {
    if (item.kind === 'event' && item.ref) {
      const ev = item.ref as CalendarEvent;
      if (ev.creator_id === user?.user_id) {
        openEditModal(ev);
      } else {
        Alert.alert(ev.title, [ev.description, `${t('calendar.sharedBy')} ${ev.creator_name}`].filter(Boolean).join('\n\n'));
      }
      return;
    }
    if (item.route) router.push(item.route as any);
  };

  const handleSave = async () => {
    if (!title.trim()) {
      Alert.alert(t('common.error'), t('calendar.titleRequired'));
      return;
    }
    setSaving(true);
    try {
      const reminderMinutes = REMINDER_OPTIONS.find((o) => o.key === reminderKey)?.minutes ?? null;
      const payload = {
        title: title.trim(),
        description: description.trim() || undefined,
        event_date: toDateStr(eventDate),
        event_time: hasTime ? toTimeStr(eventTime) : null,
        visibility,
        reminder_minutes_before: reminderMinutes,
      };
      if (editingId) {
        await api.updateCalendarEvent(editingId, payload);
      } else {
        await api.createCalendarEvent(payload);
      }
      setModalVisible(false);
      resetForm();
      await load();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = () => {
    if (!editingId) return;
    const id = editingId;
    Alert.alert(t('calendar.deleteTitle'), t('calendar.deleteConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            await api.deleteCalendarEvent(id);
            setModalVisible(false);
            resetForm();
            await load();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  const iconFor = (item: CalendarItem): keyof typeof Ionicons.glyphMap => {
    if (item.done) return 'checkmark-circle-outline';
    if (item.kind === 'deadline') {
      const category = (item.ref as { category?: string } | null)?.category;
      return (category && DEADLINE_ICON[category]) || KIND_ICON.deadline;
    }
    if (item.kind === 'event') {
      return (item.ref as CalendarEvent | null)?.visibility === 'shared' ? 'people-outline' : 'person-outline';
    }
    return KIND_ICON[item.kind] || 'ellipse-outline';
  };

  const renderItem = (item: CalendarItem) => {
    const color = item.done ? COLORS.textMuted : item.overdue ? COLORS.danger : GROUP_COLOR[item.group];
    const opens = item.kind === 'event' || !!item.route;
    const meta = [
      item.kind === 'event' ? item.time : null,
      item.detail,
      item.overdue ? t('calendar.overdue') : null,
    ].filter(Boolean).join(' · ');
    return (
      <TouchableOpacity
        key={item.id}
        style={[styles.itemCard, item.overdue && styles.itemCardOverdue]}
        onPress={() => openItem(item)}
        disabled={!opens}
        activeOpacity={0.8}
        accessibilityRole={opens ? 'button' : undefined}
      >
        <View style={[styles.itemIcon, { backgroundColor: withAlpha(color, 0.15) }]}>
          <Ionicons name={iconFor(item)} size={18} color={color} />
        </View>
        <View style={styles.itemBody}>
          <Text style={[styles.itemTitle, item.done && styles.itemTitleDone]} numberOfLines={2}>{item.title}</Text>
          {!!meta && (
            <Text style={[styles.itemMeta, item.overdue && { color: COLORS.danger }]} numberOfLines={2}>{meta}</Text>
          )}
        </View>
        {item.amount != null && (
          <Text style={[styles.itemAmount, { color: item.amount > 0 ? COLORS.success : COLORS.textLight }]}>
            {item.amount > 0 ? '+' : '−'}{formatMoney(Math.abs(item.amount))}
          </Text>
        )}
        {opens && <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />}
      </TouchableOpacity>
    );
  };

  const dayTitle = (day: string) => {
    const text = format(parseISO(day), 'EEEE, d MMMM', { locale: dateLocale });
    const title = text.charAt(0).toUpperCase() + text.slice(1);
    return day === today ? `${title} · ${t('calendar.today')}` : title;
  };
  const canAdd = !!(view?.can.events || view?.can.deadlines);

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
            <Text style={styles.title}>{t('calendar.title')}</Text>
            {canAdd ? (
              <TouchableOpacity onPress={onAdd} style={styles.backButton} accessibilityLabel={t('calendar.add')}>
                <Ionicons name="add" size={24} color="white" />
              </TouchableOpacity>
            ) : (
              <View style={styles.headerSpacer} />
            )}
          </View>

          <ScrollView
            style={styles.content}
            contentContainerStyle={{ paddingBottom: 32 }}
            refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.primary} colors={[COLORS.primary]} />}
          >
            {/* The month: its days, a dot for each kind of thing on them. */}
            <View style={styles.monthBar}>
              <TouchableOpacity onPress={() => changeMonth(-1)} hitSlop={10} accessibilityLabel={t('calendar.previousMonth')}>
                <Ionicons name="chevron-back" size={22} color={COLORS.primaryLight} />
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => { if (!isCurrentMonth) { setLoading(true); setSelected(null); setMonth(new Date(new Date().getFullYear(), new Date().getMonth(), 1)); } }}
                disabled={isCurrentMonth}
              >
                <Text style={styles.monthTitle}>{format(month, 'LLLL yyyy', { locale: dateLocale })}</Text>
                {!isCurrentMonth && <Text style={styles.backToToday}>{t('calendar.backToToday')}</Text>}
              </TouchableOpacity>
              <TouchableOpacity onPress={() => changeMonth(1)} hitSlop={10} accessibilityLabel={t('calendar.nextMonth')}>
                <Ionicons name="chevron-forward" size={22} color={COLORS.primaryLight} />
              </TouchableOpacity>
            </View>

            <View style={styles.grid}>
              <View style={styles.weekRow}>
                {weekdayNames.map((name) => (
                  <Text key={name} style={styles.weekday}>{name}</Text>
                ))}
              </View>
              {weeks.map((week, index) => (
                <View key={index} style={styles.weekRow}>
                  {week.map((day, cell) => {
                    if (!day) return <View key={`blank-${cell}`} style={styles.cell} />;
                    const mark = marks[day];
                    const isSelected = day === selected;
                    return (
                      <TouchableOpacity
                        key={day}
                        style={[styles.cell, isSelected && styles.cellSelected, day === today && !isSelected && styles.cellToday]}
                        onPress={() => setSelected(isSelected ? null : day)}
                        accessibilityLabel={format(parseISO(day), 'd MMMM', { locale: dateLocale })}
                      >
                        <Text style={[styles.cellText, day < today && !isSelected && styles.cellTextPast, isSelected && styles.cellTextSelected]}>
                          {Number(day.slice(8))}
                        </Text>
                        <View style={styles.dots}>
                          {(mark?.groups || []).slice(0, 3).map((group) => (
                            <View key={group} style={[styles.dot, { backgroundColor: GROUP_COLOR[group] }]} />
                          ))}
                          {mark?.overdue && <View style={[styles.dot, { backgroundColor: COLORS.danger }]} />}
                        </View>
                      </TouchableOpacity>
                    );
                  })}
                </View>
              ))}
            </View>

            {filters.length > 2 && (
              <EdgeScrollRow style={styles.filterRow}>
                <View style={styles.chipRow}>
                  {filters.map((f) => (
                    <TouchableOpacity
                      key={f.key}
                      style={[styles.chip, filter === f.key && styles.chipActive]}
                      onPress={() => setFilter(f.key)}
                    >
                      {f.key !== 'all' && <View style={[styles.chipDot, { backgroundColor: GROUP_COLOR[f.key as CalendarGroup] }]} />}
                      <Text style={[styles.chipText, filter === f.key && styles.chipTextActive]}>{t(f.label)}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </EdgeScrollRow>
            )}

            {loading ? (
              <View style={styles.loadingContainer}>
                <ActivityIndicator size="large" color={COLORS.primary} />
              </View>
            ) : (
              <>
                {overdue.length > 0 && (
                  <View style={styles.dayGroup}>
                    <Text style={[styles.dayHeader, { color: COLORS.danger }]}>{t('calendar.overdueSection')}</Text>
                    {overdue.map(renderItem)}
                  </View>
                )}
                {days.map(([day, dayItems]) => (
                  <View key={day} style={styles.dayGroup}>
                    <Text style={styles.dayHeader}>{dayTitle(day)}</Text>
                    {dayItems.map(renderItem)}
                  </View>
                ))}
                {days.length === 0 && overdue.length === 0 && (
                  <View style={styles.emptyContainer}>
                    <Ionicons name="calendar-clear-outline" size={48} color={COLORS.border} />
                    <Text style={styles.emptyText}>
                      {selected ? t('calendar.nothingThisDay') : isCurrentMonth ? t('calendar.nothingAhead') : t('calendar.nothingThisMonth')}
                    </Text>
                    {view?.can.events && (
                      <TouchableOpacity style={styles.emptyAdd} onPress={() => openCreateModal(addOn)}>
                        <Ionicons name="add" size={16} color="white" />
                        <Text style={styles.emptyAddText}>{t('calendar.newEvent')}</Text>
                      </TouchableOpacity>
                    )}
                  </View>
                )}
                <Text style={styles.footnote}>{t('calendar.footnote')}</Text>
              </>
            )}
          </ScrollView>

          <BottomSheet visible={modalVisible} onClose={() => setModalVisible(false)}>
              <View style={styles.modalContent}>
                <ScrollView keyboardShouldPersistTaps="handled">
                  <Text style={styles.modalTitle}>
                    {editingId ? t('calendar.editEvent') : t('calendar.newEvent')}
                  </Text>

                  <Text style={styles.inputLabel}>{t('calendar.eventTitle')}</Text>
                  <TextInput
                    style={styles.input}
                    value={title}
                    onChangeText={setTitle}
                    placeholder={t('calendar.eventTitlePlaceholder')}
                    placeholderTextColor={COLORS.textMuted}
                  />

                  <Text style={styles.inputLabel}>{t('calendar.eventDescription')}</Text>
                  <TextInput
                    style={[styles.input, { height: 70 }]}
                    value={description}
                    onChangeText={setDescription}
                    placeholder={t('calendar.eventDescriptionPlaceholder')}
                    placeholderTextColor={COLORS.textMuted}
                    multiline
                  />

                  <Text style={styles.inputLabel}>{t('calendar.eventDate')}</Text>
                  <TouchableOpacity style={styles.pickerButton} onPress={() => setDatePickerVisible(true)}>
                    <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                    <Text style={styles.pickerButtonText}>{format(eventDate, 'd MMM yyyy', { locale: dateLocale })}</Text>
                  </TouchableOpacity>

                  <View style={styles.rowBetween}>
                    <Text style={styles.inputLabel}>{t('calendar.specificTime')}</Text>
                    <TouchableOpacity onPress={() => setHasTime((v) => !v)}>
                      <Ionicons name={hasTime ? 'checkbox' : 'square-outline'} size={22} color={COLORS.primary} />
                    </TouchableOpacity>
                  </View>
                  {hasTime && (
                    <TouchableOpacity style={styles.pickerButton} onPress={() => setTimePickerVisible(true)}>
                      <Ionicons name="time-outline" size={18} color={COLORS.primary} />
                      <Text style={styles.pickerButtonText}>{format(eventTime, 'HH:mm')}</Text>
                    </TouchableOpacity>
                  )}

                  <Text style={styles.inputLabel}>{t('calendar.visibility')}</Text>
                  <View style={styles.chipRow}>
                    <TouchableOpacity
                      style={[styles.chip, visibility === 'personal' && styles.chipActive]}
                      onPress={() => setVisibility('personal')}
                    >
                      <Text style={[styles.chipText, visibility === 'personal' && styles.chipTextActive]}>
                        {t('calendar.personal')}
                      </Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      style={[styles.chip, visibility === 'shared' && styles.chipActive]}
                      onPress={() => setVisibility('shared')}
                    >
                      <Text style={[styles.chipText, visibility === 'shared' && styles.chipTextActive]}>
                        {t('calendar.shared')}
                      </Text>
                    </TouchableOpacity>
                  </View>

                  <Text style={styles.inputLabel}>{t('calendar.reminder')}</Text>
                  <View style={styles.chipRow}>
                    {REMINDER_OPTIONS.map((opt) => (
                      <TouchableOpacity
                        key={opt.key}
                        style={[styles.chip, reminderKey === opt.key && styles.chipActive]}
                        onPress={() => setReminderKey(opt.key)}
                      >
                        <Text style={[styles.chipText, reminderKey === opt.key && styles.chipTextActive]}>
                          {t(`calendar.reminder_${opt.key}`)}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>

                  {editingId && (
                    <TouchableOpacity style={styles.deleteButton} onPress={handleDelete}>
                      <Ionicons name="trash-outline" size={16} color={COLORS.danger} />
                      <Text style={styles.deleteButtonText}>{t('calendar.deleteTitle')}</Text>
                    </TouchableOpacity>
                  )}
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

          <DateTimePickerModal
            isVisible={datePickerVisible}
            mode="date"
            date={eventDate}
            onConfirm={(d) => { setEventDate(d); setDatePickerVisible(false); }}
            onCancel={() => setDatePickerVisible(false)}
          />
          <DateTimePickerModal
            isVisible={timePickerVisible}
            mode="time"
            date={eventTime}
            onConfirm={(d) => { setEventTime(d); setTimePickerVisible(false); }}
            onCancel={() => setTimePickerVisible(false)}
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
  loadingContainer: { paddingVertical: 40, alignItems: 'center' },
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
  headerSpacer: { width: 40 },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  content: { flex: 1, padding: 16 },
  monthBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10, paddingHorizontal: 4 },
  monthTitle: { fontSize: 17, fontWeight: '700', color: 'white', textAlign: 'center', textTransform: 'capitalize' },
  backToToday: { fontSize: 12, color: COLORS.primaryLight, textAlign: 'center', marginTop: 2 },
  grid: { backgroundColor: withAlpha(COLORS.surface, 0.7), borderRadius: 16, padding: 8, marginBottom: 12 },
  weekRow: { flexDirection: 'row' },
  weekday: { flex: 1, textAlign: 'center', fontSize: 11, color: COLORS.textMuted, paddingVertical: 4, textTransform: 'capitalize' },
  cell: { flex: 1, alignItems: 'center', paddingVertical: 6, borderRadius: 10, minHeight: 44 },
  cellToday: { borderWidth: 1, borderColor: COLORS.primaryLight },
  cellSelected: { backgroundColor: COLORS.primary },
  cellText: { fontSize: 14, color: 'white', fontWeight: '600' },
  cellTextPast: { color: COLORS.textSecondary, fontWeight: '400' },
  cellTextSelected: { color: 'white' },
  dots: { flexDirection: 'row', gap: 3, marginTop: 4, minHeight: 5 },
  dot: { width: 5, height: 5, borderRadius: 3 },
  filterRow: { marginBottom: 12 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 20,
    backgroundColor: COLORS.surface,
  },
  chipActive: { backgroundColor: COLORS.primary },
  chipDot: { width: 7, height: 7, borderRadius: 4 },
  chipText: { fontSize: 13, color: COLORS.textSecondary, fontWeight: '500' },
  chipTextActive: { color: 'white' },
  dayGroup: { marginBottom: 16 },
  dayHeader: {
    fontSize: 13,
    fontWeight: '700',
    color: COLORS.primaryLight,
    marginBottom: 8,
  },
  itemCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: COLORS.surface,
    borderRadius: 14,
    paddingVertical: 12,
    paddingHorizontal: 12,
    marginBottom: 8,
  },
  itemCardOverdue: { borderWidth: 1, borderColor: withAlpha(COLORS.danger, 0.5) },
  itemIcon: { width: 34, height: 34, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  itemBody: { flex: 1 },
  itemTitle: { fontSize: 14.5, fontWeight: '600', color: 'white' },
  itemTitleDone: { color: COLORS.textMuted, textDecorationLine: 'line-through' },
  itemMeta: { fontSize: 12.5, color: COLORS.textSecondary, marginTop: 2 },
  itemAmount: { fontSize: 13.5, fontWeight: '700', marginLeft: 4 },
  emptyContainer: { alignItems: 'center', paddingVertical: 32 },
  emptyText: { fontSize: 14, color: COLORS.textMuted, marginTop: 12, textAlign: 'center' },
  emptyAdd: {
    flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 14,
    paddingHorizontal: 16, paddingVertical: 10, borderRadius: 12, backgroundColor: COLORS.primary,
  },
  emptyAddText: { color: 'white', fontWeight: '600', fontSize: 14 },
  footnote: { fontSize: 12, color: COLORS.textMuted, lineHeight: 17, marginTop: 4, textAlign: 'center' },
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
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  deleteButton: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 18, alignSelf: 'flex-start' },
  deleteButtonText: { color: COLORS.danger, fontSize: 14, fontWeight: '600' },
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
