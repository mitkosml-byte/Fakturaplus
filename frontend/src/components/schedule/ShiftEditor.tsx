// A shift made or changed: for ONE person - the one whose cell was tapped,
// named at the top - on one day or several of the week at once, at a time
// picked by taps (24 hours or AM/PM, as the person reads the clock). Before,
// the form listed the whole team as chips, which read as if the shift were
// for all of them.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, TextInput, ScrollView, ActivityIndicator } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { format } from 'date-fns/format';
import { addDays } from 'date-fns/addDays';
import { BottomSheet } from '../BottomSheet';
import { Avatar } from '../Avatar';
import DateTimePickerModal from '../AppDateTimePicker';
import { ClockPicker } from './ClockPicker';
import { sheetStyles as s } from './sheetStyles';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { api } from '../../services/api';
import { Alert } from '../../utils/alert';
import { Haptics } from '../../utils/haptics';
import { formatMoney, readAmount } from '../../utils/money';
import { clockText, hoursNumber, parseClock, shiftLength } from '../../utils/clock';
import { rememberTimes } from '../../utils/recentShiftTimes';
import { withNotice } from '../../utils/shiftNotice';
import type { ClockFormat, ShiftRepeatPattern } from '../../types';

export type SchedulePerson = { user_id: string; name: string; picture: string | null };

export type EditableShift = {
  id: string;
  user_id: string;
  date: string;
  start_time: string;
  end_time: string;
  repeat_pattern: ShiftRepeatPattern;
  repeat_until?: string | null;
  // Its own rate only - never the one it takes from the person's card.
  hourly_rate?: number | null;
  note?: string | null;
};

type Props = {
  visible: boolean;
  onClose: () => void;
  onSaved: (message: string) => void;
  people: SchedulePerson[];
  // The 7 days ("YYYY-MM-DD") of the week shown, Monday first.
  weekDays: string[];
  // A new shift: whose cell was tapped (or none - chosen here) and its day.
  personKey: string | null;
  day: string | null;
  // A shift changed.
  shift: EditableShift | null;
  // The times used most, [start, end], to pick in one tap.
  presets: [string, string][];
  clockFormat: ClockFormat;
  onClockFormat: (format: ClockFormat) => void;
  cardRateByKey: Record<string, number>;
  onLeaveInstead?: (personKey: string, day: string) => void;
};

const REPEATS: ShiftRepeatPattern[] = ['none', 'daily', 'weekly', 'monthly'];

function dayDate(day: string): Date {
  return new Date(`${day}T00:00:00`);
}

export function ShiftEditor({
  visible, onClose, onSaved, people, weekDays, personKey, day, shift, presets,
  clockFormat, onClockFormat, cardRateByKey, onLeaveInstead,
}: Props) {
  const { t, dateLocale } = useTranslation();
  const editing = !!shift;
  const series = !!shift && shift.repeat_pattern !== 'none';

  const [person, setPerson] = useState<string | null>(null);
  const [choosingPerson, setChoosingPerson] = useState(false);
  const [start, setStart] = useState('09:00');
  const [end, setEnd] = useState('17:00');
  const [openClock, setOpenClock] = useState<'start' | 'end' | null>(null);
  const [days, setDays] = useState<string[]>([]);
  const [moreOpen, setMoreOpen] = useState(false);
  const [repeat, setRepeat] = useState<ShiftRepeatPattern>('none');
  const [until, setUntil] = useState<Date>(new Date());
  const [untilPicker, setUntilPicker] = useState(false);
  const [rate, setRate] = useState('');
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  // The picker brought into view when it opens and when an hour is picked -
  // on a small phone its minutes were below the fold.
  const scrollRef = useRef<ScrollView>(null);
  const viewHeight = useRef(0);
  const scrollY = useRef(0);
  const pickerBox = useRef<{ y: number; height: number } | null>(null);
  const showPicker = () => {
    const box = pickerBox.current;
    if (!box || !viewHeight.current) return;
    const bottom = box.y + box.height;
    if (bottom > scrollY.current + viewHeight.current) {
      scrollRef.current?.scrollTo({ y: bottom - viewHeight.current + 12, animated: true });
    }
  };

  // Each time it opens: the shift's own values, or a new one's.
  useEffect(() => {
    if (!visible) return;
    if (shift) {
      setPerson(shift.user_id);
      setChoosingPerson(false);
      setStart(shift.start_time);
      setEnd(shift.end_time);
      setDays([shift.date]);
      setRepeat(shift.repeat_pattern);
      setUntil(shift.repeat_until ? dayDate(shift.repeat_until) : addDays(dayDate(shift.date), 30));
      setRate(shift.hourly_rate != null ? String(shift.hourly_rate) : '');
      setNote(shift.note || '');
      setMoreOpen(shift.repeat_pattern !== 'none' || shift.hourly_rate != null || !!shift.note);
    } else {
      const first = presets[0] || ['09:00', '17:00'];
      setPerson(personKey);
      setChoosingPerson(!personKey);
      setStart(first[0]);
      setEnd(first[1]);
      setDays(day ? [day] : []);
      setRepeat('none');
      setUntil(addDays(dayDate(day || weekDays[0]), 30));
      setRate('');
      setNote('');
      setMoreOpen(false);
    }
    setOpenClock(null);
    setSaving(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  const personName = people.find((p) => p.user_id === person)?.name || '';
  const personPicture = people.find((p) => p.user_id === person)?.picture || null;
  const length = shiftLength(start, end);
  const overnight = (parseClock(end)?.[0] ?? 0) * 60 + (parseClock(end)?.[1] ?? 0)
    <= (parseClock(start)?.[0] ?? 0) * 60 + (parseClock(start)?.[1] ?? 0);
  const dayLabel = (d: string) => format(dayDate(d), 'EEEEEE d', { locale: dateLocale });
  const workdays = weekDays.slice(0, 5);
  const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

  const toggleDay = (d: string) => {
    if (editing) {
      setDays([d]);
      return;
    }
    setDays((prev) => (prev.includes(d) ? prev.filter((x) => x !== d) : [...prev, d].sort()));
  };

  const presetChips = useMemo(() => presets.slice(0, 6), [presets]);

  const save = async () => {
    if (!person) {
      Alert.alert(t('common.error'), t('schedule.pickMemberError'));
      return;
    }
    if (start === end) {
      Alert.alert(t('common.error'), t('schedule.sameStartEnd'));
      return;
    }
    if (days.length === 0) {
      Alert.alert(t('common.error'), t('schedule.pickDaysError'));
      return;
    }
    const untilText = format(until, 'yyyy-MM-dd');
    if (repeat !== 'none' && untilText < days[days.length - 1]) {
      Alert.alert(t('common.error'), t('schedule.repeatUntilError'));
      return;
    }
    const ownRate = rate.trim() ? readAmount(rate) : null;
    const ownNote = note.trim() || null;
    setSaving(true);
    rememberTimes(start, end);
    try {
      if (shift) {
        const saved = await api.updateShift(shift.id, {
          ...(series ? {} : { date: days[0] }),
          start_time: start,
          end_time: end,
          repeat_pattern: repeat,
          repeat_until: repeat !== 'none' ? untilText : null,
          hourly_rate: ownRate,
          note: ownNote,
        });
        Haptics.success();
        // And whether its person gets a message about the change.
        onSaved(withNotice(t('schedule.savedShift').replace('{name}', personName), saved.notice, personName, t));
      } else if (repeat === 'none') {
        const result = await api.createShiftsBulk({
          user_ids: [person], dates: days, start_time: start, end_time: end, hourly_rate: ownRate, note: ownNote,
        });
        Haptics.success();
        onSaved(
          (result.created.length === 1 ? t('schedule.savedOne') : t('schedule.savedMany').replace('{count}', String(result.created.length)))
            .replace('{name}', personName)
          + (result.skipped > 0 ? ` ${t('schedule.alreadyThere').replace('{count}', String(result.skipped))}` : ''),
        );
      } else {
        for (const d of days) {
          await api.createShift({
            user_id: person, date: d, start_time: start, end_time: end,
            repeat_pattern: repeat, repeat_until: untilText, hourly_rate: ownRate, note: ownNote,
          });
        }
        Haptics.success();
        onSaved(t('schedule.savedRepeating').replace('{name}', personName));
      }
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('schedule.saveError'));
    } finally {
      setSaving(false);
    }
  };

  const timeField = (which: 'start' | 'end') => {
    const value = which === 'start' ? start : end;
    const open = openClock === which;
    return (
      <TouchableOpacity
        style={[styles.timeField, open && styles.timeFieldOpen]}
        onPress={() => setOpenClock(open ? null : which)}
        accessibilityRole="button"
        accessibilityLabel={`${t(which === 'start' ? 'schedule.startTime' : 'schedule.endTime')} ${clockText(value, clockFormat)}`}
      >
        <Text style={styles.timeFieldLabel}>{t(which === 'start' ? 'schedule.startTime' : 'schedule.endTime')}</Text>
        <Text style={styles.timeFieldValue}>{clockText(value, clockFormat)}</Text>
      </TouchableOpacity>
    );
  };

  return (
    <>
      <BottomSheet visible={visible} onClose={onClose}>
        <View style={s.content}>
          <ScrollView
            ref={scrollRef}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            onLayout={(e) => { viewHeight.current = e.nativeEvent.layout.height; }}
            onScroll={(e) => { scrollY.current = e.nativeEvent.contentOffset.y; }}
            scrollEventThrottle={16}
          >
            <Text style={s.title}>{editing ? t('schedule.editShift') : t('schedule.newShift')}</Text>

            {/* Whose shift: the one person, by name. */}
            {person && !choosingPerson ? (
              <View style={s.personBadge}>
                <Avatar uri={personPicture} name={personName} size={28} />
                <Text style={s.personName} numberOfLines={1}>{personName}</Text>
                <View style={{ flex: 1 }} />
                {!editing && (
                  <TouchableOpacity onPress={() => setChoosingPerson(true)} hitSlop={8} accessibilityRole="button">
                    <Text style={s.linkText}>{t('schedule.changePerson')}</Text>
                  </TouchableOpacity>
                )}
              </View>
            ) : (
              <>
                <Text style={s.label}>{t('schedule.whoseShift')}</Text>
                <View style={s.chipRow}>
                  {people.map((p) => (
                    <TouchableOpacity
                      key={p.user_id}
                      style={[s.chip, person === p.user_id && s.chipActive]}
                      onPress={() => { setPerson(p.user_id); setChoosingPerson(false); }}
                      accessibilityRole="button"
                      accessibilityState={{ selected: person === p.user_id }}
                    >
                      <Text style={[s.chipText, person === p.user_id && s.chipTextActive]}>{p.name}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </>
            )}

            <Text style={s.label}>{t('schedule.shiftTime')}</Text>
            {presetChips.length > 0 && (
              <View style={[s.chipRow, { marginBottom: 10 }]}>
                {presetChips.map(([a, b]) => {
                  const active = a === start && b === end;
                  return (
                    <TouchableOpacity
                      key={`${a}-${b}`}
                      style={[s.chip, active && s.chipActive]}
                      onPress={() => { setStart(a); setEnd(b); setOpenClock(null); }}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                    >
                      <Text style={[s.chipText, active && s.chipTextActive]}>
                        {clockText(a, clockFormat)}–{clockText(b, clockFormat)}
                      </Text>
                    </TouchableOpacity>
                  );
                })}
              </View>
            )}
            <View style={styles.timeRow}>
              {timeField('start')}
              <Ionicons name="arrow-forward" size={16} color={COLORS.textMuted} />
              {timeField('end')}
            </View>
            <Text style={s.hint}>
              {t('schedule.lengthHours').replace('{hours}', hoursNumber(length))}
              {overnight ? ` · ${t('schedule.overnight')}` : ''}
            </Text>
            {openClock && (
              <View
                onLayout={(e) => {
                  pickerBox.current = { y: e.nativeEvent.layout.y, height: e.nativeEvent.layout.height };
                  showPicker();
                }}
              >
                <ClockPicker
                  key={openClock}
                  value={openClock === 'start' ? start : end}
                  format={clockFormat}
                  onChange={openClock === 'start' ? setStart : setEnd}
                  onFormatChange={onClockFormat}
                  onHourPicked={showPicker}
                  label={t(openClock === 'start' ? 'schedule.startTime' : 'schedule.endTime')}
                />
              </View>
            )}

            {/* The days: one or several of the week at once. */}
            {!series && (
              <>
                <View style={styles.daysHeader}>
                  <Text style={[s.label, { marginBottom: 0 }]}>{editing ? t('schedule.dayOfShift') : t('schedule.days')}</Text>
                  {!editing && (
                    <View style={styles.daysQuick}>
                      <TouchableOpacity onPress={() => setDays(sameSet(days, workdays) ? (day ? [day] : []) : workdays)} hitSlop={6}>
                        <Text style={[s.linkText, sameSet(days, workdays) && styles.quickActive]}>{t('schedule.monToFri')}</Text>
                      </TouchableOpacity>
                      <TouchableOpacity onPress={() => setDays(sameSet(days, weekDays) ? (day ? [day] : []) : weekDays)} hitSlop={6}>
                        <Text style={[s.linkText, sameSet(days, weekDays) && styles.quickActive]}>{t('schedule.wholeWeek')}</Text>
                      </TouchableOpacity>
                    </View>
                  )}
                </View>
                <View style={[s.chipRow, { marginTop: 8 }]}>
                  {weekDays.map((d) => {
                    const active = days.includes(d);
                    return (
                      <TouchableOpacity
                        key={d}
                        style={[s.chip, styles.dayChip, active && s.chipActive]}
                        onPress={() => toggleDay(d)}
                        accessibilityRole="button"
                        accessibilityState={{ selected: active }}
                        accessibilityLabel={format(dayDate(d), 'EEEE d MMMM', { locale: dateLocale })}
                      >
                        <Text style={[s.chipText, active && s.chipTextActive, styles.dayChipText]}>{dayLabel(d)}</Text>
                      </TouchableOpacity>
                    );
                  })}
                </View>
                {!editing && days.length > 1 && (
                  <Text style={s.hint}>{t('schedule.eachDayOwn').replace('{count}', String(days.length))}</Text>
                )}
              </>
            )}
            {series && (
              <Text style={[s.hint, { marginTop: 14 }]}>
                {t('schedule.seriesNote')
                  .replace('{repeat}', t(`schedule.repeat_${shift!.repeat_pattern}`).toLowerCase())
                  .replace('{until}', shift!.repeat_until ? format(dayDate(shift!.repeat_until), 'd MMM yyyy', { locale: dateLocale }) : '')}
              </Text>
            )}

            <TouchableOpacity style={styles.moreToggle} onPress={() => setMoreOpen(!moreOpen)} accessibilityRole="button">
              <Text style={s.linkText}>{t('schedule.moreOptions')}</Text>
              <Ionicons name={moreOpen ? 'chevron-up' : 'chevron-down'} size={16} color={COLORS.primaryLight} />
            </TouchableOpacity>
            {moreOpen && (
              <>
                <Text style={s.label}>{t('schedule.repeat')}</Text>
                <View style={s.chipRow}>
                  {REPEATS.map((p) => (
                    <TouchableOpacity
                      key={p}
                      style={[s.chip, repeat === p && s.chipActive]}
                      onPress={() => setRepeat(p)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: repeat === p }}
                    >
                      <Text style={[s.chipText, repeat === p && s.chipTextActive]}>{t(`schedule.repeat_${p}`)}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
                {repeat !== 'none' && (
                  <>
                    <Text style={s.label}>{t('schedule.repeatUntil')}</Text>
                    <TouchableOpacity style={s.pickerButton} onPress={() => setUntilPicker(true)}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.primary} />
                      <Text style={s.pickerButtonText}>{format(until, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                    {series && <Text style={s.hint}>{t('schedule.editAffectsSeries')}</Text>}
                  </>
                )}

                <Text style={s.label}>{t('schedule.hourlyRate')}</Text>
                <TextInput
                  style={s.input}
                  value={rate}
                  onChangeText={setRate}
                  placeholder={t('schedule.hourlyRatePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  keyboardType="decimal-pad"
                  accessibilityLabel={t('schedule.hourlyRate')}
                />
                {person && cardRateByKey[person] !== undefined && (
                  <Text style={s.hint}>
                    {t('schedule.rateFromCard').replace('{rate}', t('payroll.perHour').replace('{amount}', formatMoney(cardRateByKey[person])))}
                  </Text>
                )}

                <Text style={s.label}>{t('schedule.note')}</Text>
                <TextInput
                  style={[s.input, { minHeight: 56 }]}
                  value={note}
                  onChangeText={setNote}
                  placeholder={t('schedule.notePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                  accessibilityLabel={t('schedule.note')}
                />
              </>
            )}

            {!editing && person && days.length === 1 && onLeaveInstead && (
              <TouchableOpacity style={styles.leaveInstead} onPress={() => onLeaveInstead(person, days[0])} accessibilityRole="button">
                <Ionicons name="moon-outline" size={15} color={COLORS.textSecondary} />
                <Text style={styles.leaveInsteadText}>{t('schedule.leaveInstead')}</Text>
              </TouchableOpacity>
            )}
          </ScrollView>

          <TouchableOpacity
            style={[s.saveButton, saving && { opacity: 0.6 }]}
            onPress={save}
            disabled={saving}
            accessibilityRole="button"
          >
            {saving ? <ActivityIndicator color="white" /> : (
              <Text style={s.saveButtonText}>
                {!editing && days.length > 1 ? t('schedule.saveCount').replace('{count}', String(days.length)) : t('common.save')}
              </Text>
            )}
          </TouchableOpacity>
          <TouchableOpacity style={s.cancelButton} onPress={onClose}>
            <Text style={s.cancelButtonText}>{t('common.cancel')}</Text>
          </TouchableOpacity>
        </View>
      </BottomSheet>
      <DateTimePickerModal
        isVisible={untilPicker}
        mode="date"
        date={until}
        onConfirm={(d) => { setUntil(d); setUntilPicker(false); }}
        onCancel={() => setUntilPicker(false)}
      />
    </>
  );
}

const styles = StyleSheet.create({
  timeRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  timeField: {
    flex: 1,
    backgroundColor: COLORS.background,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  timeFieldOpen: { borderColor: COLORS.primary, backgroundColor: withAlpha(COLORS.primary, 0.12) },
  timeFieldLabel: { color: COLORS.textMuted, fontSize: 12 },
  timeFieldValue: { color: 'white', fontSize: 22, fontWeight: '700', marginTop: 2 },
  daysHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 14 },
  daysQuick: { flexDirection: 'row', gap: 14 },
  quickActive: { color: 'white', textDecorationLine: 'underline' },
  dayChip: { paddingHorizontal: 10, minWidth: 58, alignItems: 'center' },
  dayChipText: { textTransform: 'capitalize' },
  moreToggle: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 18 },
  leaveInstead: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 18 },
  leaveInsteadText: { color: COLORS.textSecondary, fontSize: 13, textDecorationLine: 'underline' },
});
