import React, { useEffect, useState } from 'react';
import { View, Text, StyleSheet, ScrollView, TouchableOpacity, TextInput, ActivityIndicator } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { format } from 'date-fns/format';
import { addDays } from 'date-fns/addDays';
import { addWeeks } from 'date-fns/addWeeks';
import { addMonths } from 'date-fns/addMonths';
import { startOfWeek } from 'date-fns/startOfWeek';
import { startOfMonth } from 'date-fns/startOfMonth';
import { endOfMonth } from 'date-fns/endOfMonth';
import { differenceInCalendarDays } from 'date-fns/differenceInCalendarDays';
import DateTimePickerModal from './AppDateTimePicker';
import { Alert } from '../utils/alert';
import { Haptics } from '../utils/haptics';
import { Toast } from '../utils/toast';
import { shareOrCopy } from '../utils/share';
import { clockOf, hoursNumber, rangeText } from '../utils/clock';
import { api } from '../services/api';
import { TeamMemberProfile, TeamNote, TeamNoteType } from '../types';
import { useTranslation, useLanguageStore } from '../i18n';
import { useAuth } from '../contexts/AuthContext';
import { getRoleName, getRoleColor } from '../utils/roles';
import { COLORS } from '../theme/colors';
import { BottomSheet } from './BottomSheet';
import { Avatar } from './Avatar';
import { formatMoney } from '../utils/money';
import { shiftPayKey, shiftPayShares } from '../utils/pay';

type Props = {
  visible: boolean;
  userId: string | null;
  onClose: () => void;
  // The week the schedule shows ("YYYY-MM-DD", its Monday) - shared from
  // here; this week when not given.
  weekStart?: string | null;
  // Whether this person's rate is agreed gross or in hand - how the sums
  // in a shared schedule are named.
  payBasis?: 'gross' | 'net';
};

type SharePeriod = { key: string; label: string; start: Date; end: Date };

// A schedule shared for up to three months at a time.
const SHARE_MAX_DAYS = 93;

const isoDay = (d: Date) => format(d, 'yyyy-MM-dd');
const firstUpper = (text: string) => text.replace(/^./, (c) => c.toUpperCase());

// Opened by tapping a team member's avatar (e.g. the work-schedule grid) -
// everything a manager can already see about that person in one place,
// plus private positive/negative performance notes only managers ever see.
export function TeamMemberProfileSheet({ visible, userId, onClose, weekStart, payBasis = 'gross' }: Props) {
  const { t, dateLocale } = useTranslation();
  const { language } = useLanguageStore();
  const { user: currentUser, hasPermission } = useAuth();
  // Pay in a shared schedule: only from whoever keeps the payroll.
  const canPay = hasPermission('manage_payroll');

  const [loading, setLoading] = useState(false);
  const [profile, setProfile] = useState<TeamMemberProfile | null>(null);
  const [addingType, setAddingType] = useState<TeamNoteType | null>(null);
  const [noteText, setNoteText] = useState('');
  const [noteTextError, setNoteTextError] = useState(false);
  const [savingNote, setSavingNote] = useState(false);
  const [sharing, setSharing] = useState(false);
  // Sharing this person's schedule: open, the period chosen, and a period
  // of one's own (from - to).
  const [shareOpen, setShareOpen] = useState(false);
  // The sums for each day and the period in the message (gross, or in hand).
  const [withPay, setWithPay] = useState(true);
  const [periodKey, setPeriodKey] = useState('');
  const [customFrom, setCustomFrom] = useState(new Date());
  const [customTo, setCustomTo] = useState(new Date());
  const [fromPicker, setFromPicker] = useState(false);
  const [toPicker, setToPicker] = useState(false);

  // The periods offered: the week the schedule shows (when it is neither
  // this week nor the next), this and next week, this and next month.
  const today = new Date();
  const thisMonday = startOfWeek(today, { weekStartsOn: 1 });
  const shownMonday = weekStart ? new Date(`${weekStart}T00:00:00`) : thisMonday;
  const periods: SharePeriod[] = [];
  if (![isoDay(thisMonday), isoDay(addWeeks(thisMonday, 1))].includes(isoDay(shownMonday))) {
    periods.push({ key: 'shown', label: t('teamProfile.periodShownWeek'), start: shownMonday, end: addDays(shownMonday, 6) });
  }
  periods.push(
    { key: 'thisWeek', label: t('teamProfile.periodThisWeek'), start: thisMonday, end: addDays(thisMonday, 6) },
    { key: 'nextWeek', label: t('teamProfile.periodNextWeek'), start: addWeeks(thisMonday, 1), end: addDays(addWeeks(thisMonday, 1), 6) },
    { key: 'thisMonth', label: t('teamProfile.periodThisMonth'), start: startOfMonth(today), end: endOfMonth(today) },
    { key: 'nextMonth', label: t('teamProfile.periodNextMonth'), start: startOfMonth(addMonths(today, 1)), end: endOfMonth(addMonths(today, 1)) },
  );
  const chosen = periodKey === 'custom'
    ? { start: customFrom, end: customTo }
    : periods.find((p) => p.key === periodKey) || periods[0];

  const payName = t(payBasis === 'net' ? 'schedule.inHand' : 'schedule.gross');

  const rangeLabel = (from: Date, to: Date) => {
    if (from.getFullYear() !== to.getFullYear()) {
      return `${format(from, 'd MMM yyyy', { locale: dateLocale })} – ${format(to, 'd MMM yyyy', { locale: dateLocale })}`;
    }
    if (from.getMonth() === to.getMonth()) {
      return `${format(from, 'd', { locale: dateLocale })}–${format(to, 'd MMM', { locale: dateLocale })}`;
    }
    return `${format(from, 'd MMM', { locale: dateLocale })} – ${format(to, 'd MMM', { locale: dateLocale })}`;
  };

  const openShare = () => {
    if (shareOpen) {
      setShareOpen(false);
      return;
    }
    // The week the schedule shows, chosen first.
    const first = periods.find((p) => isoDay(p.start) === isoDay(shownMonday) && differenceInCalendarDays(p.end, p.start) === 6) || periods[0];
    setPeriodKey(first.key);
    setCustomFrom(first.start);
    setCustomTo(first.end);
    setShareOpen(true);
  };

  // One person's schedule as a message to them: their shifts day by day -
  // up to two weeks with the days off too, longer only the working days -
  // and the hours. No pay in it: it is the schedule, for the person and
  // whoever they pass it to.
  const shareSchedule = async () => {
    if (!profile || !userId) return;
    const { start, end } = chosen;
    const days = differenceInCalendarDays(end, start) + 1;
    if (days < 1) {
      Alert.alert(t('common.error'), t('schedule.repeatUntilError'));
      return;
    }
    if (days > SHARE_MAX_DAYS) {
      Alert.alert(t('common.error'), t('teamProfile.periodTooLong'));
      return;
    }
    const everyDay = days <= 14;
    const wholeMonth = isoDay(start) === isoDay(startOfMonth(start)) && isoDay(end) === isoDay(endOfMonth(start));
    setSharing(true);
    try {
      const [occData, leaveData] = await Promise.all([
        api.getShiftOccurrences(isoDay(start), isoDay(end), userId),
        api.getScheduleLeave(isoDay(start), isoDay(end)).catch(() => ({ leave: [] })),
      ]);
      const away = leaveData.leave.filter((entry) => entry.user_id === userId);
      const clock = clockOf(currentUser?.time_format);
      const lines = [
        t('teamProfile.shareHeading').replace('{name}', profile.member.name),
        wholeMonth
          ? firstUpper(format(start, 'LLLL yyyy', { locale: dateLocale }))
          : start.getFullYear() === end.getFullYear()
            ? `${format(start, 'd MMM', { locale: dateLocale })} – ${format(end, 'd MMM yyyy', { locale: dateLocale })}`
            : `${format(start, 'd MMM yyyy', { locale: dateLocale })} – ${format(end, 'd MMM yyyy', { locale: dateLocale })}`,
        '',
      ];
      let hours = 0;
      let shifts = 0;
      let pay = 0;
      // A total only when every shift's sum is known - never a part of it.
      let allPayKnown = true;
      const rates = new Set<number>();
      const includePay = canPay && withPay;
      // Each day's sum split so that the days add up exactly to the total -
      // as the schedule's cells show them (utils/pay shiftPayShares).
      const shares = shiftPayShares(occData.occurrences);
      for (let d = start; d <= end; d = addDays(d, 1)) {
        const key = isoDay(d);
        const label = firstUpper(format(d, 'EEEEEE d.MM', { locale: dateLocale }));
        const dayShifts = occData.occurrences.filter((o) => o.date === key);
        const leave = away.find((entry) => entry.start_date <= key && key <= entry.end_date);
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
        } else if (leave) {
          lines.push(`${label}   ${t(`teamProfile.shareLeave_${leave.leave_type}`)}`);
        } else if (everyDay) {
          lines.push(`${label}   ${t('teamProfile.shareDayOff')}`);
        }
      }
      if (shifts === 0) {
        Toast.info(t('teamProfile.shareNothing'));
        return;
      }
      lines.push('', t('teamProfile.shareTotal').replace('{hours}', hoursNumber(hours)).replace('{count}', String(shifts)));
      if (includePay && allPayKnown && pay > 0) {
        // The sum worked out where anyone can check it - the hours times the
        // one rate, rounded once: "310,00 € (77,5 ч × 4,00 €)".
        const [rate] = Array.from(rates);
        const oneRate = rates.size === 1 && Math.abs(rate * 100 - Math.round(rate * 100)) < 1e-6;
        lines.push(`${firstUpper(payName)}: ${oneRate
          ? t('teamProfile.sharePayMath')
            .replace('{amount}', formatMoney(pay)).replace('{hours}', hoursNumber(hours)).replace('{rate}', formatMoney(rate))
          : formatMoney(pay)}`);
      }
      if (await shareOrCopy(lines.join('\n')) === 'copied') Toast.success(t('schedule.shareCopied'));
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSharing(false);
    }
  };

  useEffect(() => {
    if (!visible || !userId) {
      setProfile(null);
      setAddingType(null);
      setNoteText('');
      setShareOpen(false);
      return;
    }
    setLoading(true);
    api.getTeamMemberProfile(userId)
      .then(setProfile)
      .catch((error: any) => Alert.alert(t('common.error'), error.message || t('teamProfile.loadError')))
      .finally(() => setLoading(false));
    // t() is a plain function from useTranslation(), recreated on every
    // render (not memoized) - listing it here would refire this effect on
    // every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, userId]);

  const refreshNotes = async () => {
    if (!userId) return;
    const notes = await api.getTeamNotes(userId);
    setProfile((prev) => (prev ? { ...prev, notes } : prev));
  };

  const handleSaveNote = async () => {
    if (!userId || !addingType) return;
    const text = noteText.trim();
    if (!text) {
      setNoteTextError(true);
      return;
    }
    setSavingNote(true);
    try {
      await api.createTeamNote({ user_id: userId, note_type: addingType, text });
      setAddingType(null);
      setNoteText('');
      setNoteTextError(false);
      Haptics.success();
      await refreshNotes();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('teamProfile.noteSaveError'));
    } finally {
      setSavingNote(false);
    }
  };

  const handleDeleteNote = (note: TeamNote) => {
    Alert.alert(t('teamProfile.deleteNoteTitle'), t('teamProfile.deleteNoteConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            await api.deleteTeamNote(note.id);
            await refreshNotes();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  return (
    <>
    <BottomSheet visible={visible} onClose={onClose}>
      <View style={styles.sheet}>
        {loading || !profile ? (
          <View style={styles.loadingBox}>
            <ActivityIndicator size="large" color={COLORS.primary} />
          </View>
        ) : (
          <ScrollView showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
            <View style={styles.header}>
              <Avatar uri={profile.member.picture} name={profile.member.name} size={56} />
              <View style={{ flex: 1 }}>
                <Text style={styles.name} numberOfLines={1}>{profile.member.name}</Text>
                {/* A person of the team without an account has no role in the app. */}
                {profile.member.role ? (
                  <View style={[styles.roleBadge, { backgroundColor: `${getRoleColor(profile.member.role)}20` }]}>
                    <Text style={[styles.roleBadgeText, { color: getRoleColor(profile.member.role) }]}>
                      {getRoleName(profile.member.role, language)}
                    </Text>
                  </View>
                ) : (
                  <View style={[styles.roleBadge, { backgroundColor: `${COLORS.textMuted}20` }]}>
                    <Text style={[styles.roleBadgeText, { color: COLORS.textMuted }]}>{t('team.noAccount')}</Text>
                  </View>
                )}
              </View>
              <TouchableOpacity onPress={onClose} hitSlop={8}>
                <Ionicons name="close" size={26} color={COLORS.textSecondary} />
              </TouchableOpacity>
            </View>
            <Text style={styles.memberSince}>
              {t('teamProfile.memberSince').replace('{date}', format(new Date(profile.member.created_at), 'd MMM yyyy', { locale: dateLocale }))}
            </Text>

            {/* This person's schedule, as a message to send them - for the
                period chosen. */}
            <TouchableOpacity
              style={[styles.shareButton, shareOpen && styles.shareButtonOpen]}
              onPress={openShare}
              accessibilityRole="button"
              accessibilityLabel={t('teamProfile.shareTitle')}
            >
              <Ionicons name="share-social-outline" size={18} color={COLORS.primaryLight} />
              <Text style={styles.shareButtonText}>{t('teamProfile.shareTitle')}</Text>
              <Ionicons name={shareOpen ? 'chevron-up' : 'chevron-down'} size={16} color={COLORS.primaryLight} />
            </TouchableOpacity>
            {shareOpen && (
              <View style={styles.sharePanel}>
                <Text style={styles.shareLabel}>{t('teamProfile.sharePeriod')}</Text>
                <View style={styles.periodGrid}>
                  {[...periods, { key: 'custom', label: t('teamProfile.periodCustom'), start: customFrom, end: customTo }].map((p) => {
                    const active = periodKey === p.key;
                    return (
                      <TouchableOpacity
                        key={p.key}
                        style={[styles.periodChip, active && styles.periodChipActive]}
                        onPress={() => {
                          if (p.key === 'custom' && periodKey !== 'custom') {
                            // From the period chosen so far, to change.
                            setCustomFrom(chosen.start);
                            setCustomTo(chosen.end);
                          }
                          setPeriodKey(p.key);
                        }}
                        accessibilityRole="button"
                        accessibilityState={{ selected: active }}
                        accessibilityLabel={p.label}
                      >
                        <Text style={[styles.periodTitle, active && styles.periodTitleActive]}>{p.label}</Text>
                        <Text style={[styles.periodRange, active && styles.periodRangeActive]}>
                          {p.key === 'custom' && !active ? t('teamProfile.periodFromTo') : rangeLabel(p.start, p.end)}
                        </Text>
                      </TouchableOpacity>
                    );
                  })}
                </View>
                {periodKey === 'custom' && (
                  <View style={styles.customRow}>
                    <TouchableOpacity
                      style={styles.dateButton}
                      onPress={() => setFromPicker(true)}
                      accessibilityRole="button"
                      accessibilityLabel={`${t('teamProfile.periodFrom')} ${format(customFrom, 'd MMM yyyy', { locale: dateLocale })}`}
                    >
                      <Text style={styles.dateLabel}>{t('teamProfile.periodFrom')}</Text>
                      <Text style={styles.dateValue}>{format(customFrom, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      style={styles.dateButton}
                      onPress={() => setToPicker(true)}
                      accessibilityRole="button"
                      accessibilityLabel={`${t('teamProfile.periodTo')} ${format(customTo, 'd MMM yyyy', { locale: dateLocale })}`}
                    >
                      <Text style={styles.dateLabel}>{t('teamProfile.periodTo')}</Text>
                      <Text style={styles.dateValue}>{format(customTo, 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </TouchableOpacity>
                  </View>
                )}
                {canPay && (
                  <TouchableOpacity
                    style={styles.payToggle}
                    onPress={() => setWithPay(!withPay)}
                    accessibilityRole="checkbox"
                    accessibilityState={{ checked: withPay }}
                    accessibilityLabel={t('teamProfile.shareWithPay').replace('{basis}', payName)}
                  >
                    <Ionicons name={withPay ? 'checkbox' : 'square-outline'} size={20} color={withPay ? COLORS.primaryLight : COLORS.textMuted} />
                    <Text style={styles.payToggleText}>{t('teamProfile.shareWithPay').replace('{basis}', payName)}</Text>
                  </TouchableOpacity>
                )}
                <TouchableOpacity
                  style={[styles.sendButton, sharing && { opacity: 0.6 }]}
                  onPress={shareSchedule}
                  disabled={sharing}
                  accessibilityRole="button"
                  accessibilityLabel={t('teamProfile.shareSend')}
                >
                  {sharing ? <ActivityIndicator color="white" size="small" /> : (
                    <>
                      <Ionicons name="paper-plane-outline" size={17} color="white" />
                      <Text style={styles.sendButtonText}>{t('teamProfile.shareSend')}</Text>
                    </>
                  )}
                </TouchableOpacity>
              </View>
            )}

            {/* What is known of the person - nothing shown when nothing is. */}
            {(!profile.employee || profile.employee.position || profile.employee.hire_date) && (
            <View style={styles.card}>
              {profile.employee ? (
                <>
                  {profile.employee.position && (
                    <View style={styles.infoRow}>
                      <Text style={styles.infoLabel}>{t('teamProfile.position')}</Text>
                      <Text style={styles.infoValue}>{profile.employee.position}</Text>
                    </View>
                  )}
                  {profile.employee.hire_date && (
                    <View style={styles.infoRow}>
                      <Text style={styles.infoLabel}>{t('teamProfile.hireDate')}</Text>
                      <Text style={styles.infoValue}>{format(new Date(profile.employee.hire_date), 'd MMM yyyy', { locale: dateLocale })}</Text>
                    </View>
                  )}
                </>
              ) : (
                <Text style={styles.noLinkText}>{t('teamProfile.noEmployeeLink')}</Text>
              )}
            </View>
            )}

            <Text style={styles.sectionTitle}>{t('teamProfile.thisMonth')}</Text>
            <View style={styles.statsRow}>
              <View style={styles.statItem}>
                <Text style={styles.statValue}>{hoursNumber(profile.schedule_summary.total_hours)}</Text>
                <Text style={styles.statLabel}>{t('schedule.hoursShort')}</Text>
              </View>
              {/* The pay: for whoever keeps the payroll, gross or in hand. */}
              {canPay && (
                <View style={styles.statItem}>
                  <Text style={styles.statValue}>
                    {profile.schedule_summary.estimated_pay > 0 ? formatMoney(profile.schedule_summary.estimated_pay) : '—'}
                  </Text>
                  <Text style={styles.statLabel}>{payName}</Text>
                </View>
              )}
              <View style={styles.statItem}>
                <Text style={styles.statValue}>{profile.schedule_summary.shift_count}</Text>
                <Text style={styles.statLabel}>{t('schedule.shiftsShort')}</Text>
              </View>
            </View>

            {profile.employee && (
              <View style={styles.statsRow}>
                <View style={styles.statItem}>
                  <Text style={styles.statValue}>{profile.leave_entries.length}</Text>
                  <Text style={styles.statLabel}>{t('teamProfile.leaveCount')}</Text>
                </View>
                <View style={styles.statItem}>
                  <Text style={styles.statValue}>{profile.holiday_work_entries.length}</Text>
                  <Text style={styles.statLabel}>{t('teamProfile.holidayWorkCount')}</Text>
                </View>
              </View>
            )}

            <View style={styles.notesHeader}>
              <Text style={styles.sectionTitle}>{t('teamProfile.notesTitle')}</Text>
              <Text style={[
                styles.netScore,
                { color: profile.notes.net_score > 0 ? COLORS.success : profile.notes.net_score < 0 ? COLORS.danger : COLORS.textMuted },
              ]}>
                {profile.notes.net_score > 0 ? '+' : ''}{profile.notes.net_score}
              </Text>
            </View>
            <Text style={styles.notesHint}>{t('teamProfile.notesHint')}</Text>

            <View style={styles.noteTypeRow}>
              <TouchableOpacity
                style={[styles.noteTypeButton, { borderColor: COLORS.success }, addingType === 'positive' && { backgroundColor: `${COLORS.success}22` }]}
                onPress={() => { setAddingType('positive'); setNoteText(''); setNoteTextError(false); }}
              >
                <Ionicons name="add-circle-outline" size={16} color={COLORS.success} />
                <Text style={[styles.noteTypeText, { color: COLORS.success }]}>{t('teamProfile.addPositive')}</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.noteTypeButton, { borderColor: COLORS.danger }, addingType === 'negative' && { backgroundColor: `${COLORS.danger}22` }]}
                onPress={() => { setAddingType('negative'); setNoteText(''); setNoteTextError(false); }}
              >
                <Ionicons name="remove-circle-outline" size={16} color={COLORS.danger} />
                <Text style={[styles.noteTypeText, { color: COLORS.danger }]}>{t('teamProfile.addNegative')}</Text>
              </TouchableOpacity>
            </View>

            {addingType && (
              <View style={styles.addNoteBox}>
                <TextInput
                  style={[styles.noteInput, noteTextError && styles.noteInputError]}
                  value={noteText}
                  onChangeText={(v) => { setNoteText(v); setNoteTextError(false); }}
                  placeholder={t('teamProfile.notePlaceholder')}
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                />
                {noteTextError && <Text style={styles.fieldErrorText}>{t('teamProfile.noteTextError')}</Text>}
                <View style={styles.addNoteActions}>
                  <TouchableOpacity style={styles.cancelButton} onPress={() => setAddingType(null)}>
                    <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    style={[styles.saveButton, savingNote && { opacity: 0.6 }]}
                    onPress={handleSaveNote}
                    disabled={savingNote}
                  >
                    {savingNote ? <ActivityIndicator color="white" size="small" /> : <Text style={styles.saveButtonText}>{t('common.save')}</Text>}
                  </TouchableOpacity>
                </View>
              </View>
            )}

            {profile.notes.notes.length === 0 ? (
              <Text style={styles.noNotesText}>{t('teamProfile.noNotes')}</Text>
            ) : (
              profile.notes.notes.map((note) => (
                <View key={note.id} style={styles.noteCard}>
                  <Ionicons
                    name={note.note_type === 'positive' ? 'add-circle' : 'remove-circle'}
                    size={18}
                    color={note.note_type === 'positive' ? COLORS.success : COLORS.danger}
                  />
                  <View style={{ flex: 1 }}>
                    <Text style={styles.noteText}>{note.text}</Text>
                    <Text style={styles.noteMeta}>
                      {note.created_by_name} · {format(new Date(note.created_at), 'd MMM yyyy', { locale: dateLocale })}
                    </Text>
                  </View>
                  {currentUser?.user_id === note.created_by && (
                    <TouchableOpacity onPress={() => handleDeleteNote(note)} hitSlop={8}>
                      <Ionicons name="trash-outline" size={16} color={COLORS.textMuted} />
                    </TouchableOpacity>
                  )}
                </View>
              ))
            )}
          </ScrollView>
        )}
      </View>
    </BottomSheet>
    <DateTimePickerModal
      isVisible={fromPicker}
      mode="date"
      date={customFrom}
      onConfirm={(d) => {
        setCustomFrom(d);
        if (d > customTo) setCustomTo(d);
        setFromPicker(false);
      }}
      onCancel={() => setFromPicker(false)}
    />
    <DateTimePickerModal
      isVisible={toPicker}
      mode="date"
      date={customTo}
      onConfirm={(d) => { setCustomTo(d); setToPicker(false); }}
      onCancel={() => setToPicker(false)}
    />
    </>
  );
}

const styles = StyleSheet.create({
  sheet: {
    backgroundColor: COLORS.surface,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    padding: 24,
    maxHeight: '90%',
    minHeight: 200,
  },
  loadingBox: { paddingVertical: 60, alignItems: 'center' },
  header: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  name: { fontSize: 19, fontWeight: 'bold', color: 'white' },
  roleBadge: { alignSelf: 'flex-start', paddingHorizontal: 10, paddingVertical: 3, borderRadius: 10, marginTop: 4 },
  roleBadgeText: { fontSize: 11, fontWeight: '700' },
  memberSince: { fontSize: 12, color: COLORS.textMuted, marginTop: 10 },
  shareButton: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
    borderWidth: 1, borderColor: COLORS.primary, borderRadius: 12, paddingVertical: 11, marginTop: 14,
  },
  shareButtonOpen: { borderBottomLeftRadius: 0, borderBottomRightRadius: 0 },
  shareButtonText: { color: COLORS.primaryLight, fontSize: 15, fontWeight: '700' },
  sharePanel: {
    borderWidth: 1, borderTopWidth: 0, borderColor: COLORS.primary,
    borderBottomLeftRadius: 12, borderBottomRightRadius: 12, padding: 12, backgroundColor: COLORS.background,
  },
  shareLabel: { fontSize: 12, color: COLORS.textSecondary, fontWeight: '600', marginBottom: 8 },
  periodGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  periodChip: {
    flexBasis: '47%', flexGrow: 1, borderRadius: 10, borderWidth: 1, borderColor: COLORS.border,
    backgroundColor: COLORS.surface, paddingVertical: 8, paddingHorizontal: 10,
  },
  periodChipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  periodTitle: { color: 'white', fontSize: 13, fontWeight: '700' },
  periodTitleActive: { color: 'white' },
  periodRange: { color: COLORS.textMuted, fontSize: 12, marginTop: 2 },
  periodRangeActive: { color: 'white' },
  customRow: { flexDirection: 'row', gap: 8, marginTop: 10 },
  dateButton: {
    flex: 1, borderRadius: 10, borderWidth: 1, borderColor: COLORS.primary,
    backgroundColor: COLORS.surface, paddingVertical: 8, paddingHorizontal: 10,
  },
  dateLabel: { color: COLORS.textMuted, fontSize: 12 },
  dateValue: { color: 'white', fontSize: 15, fontWeight: '700', marginTop: 2 },
  payToggle: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 12 },
  payToggleText: { color: 'white', fontSize: 13, fontWeight: '600', flexShrink: 1 },
  sendButton: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
    backgroundColor: COLORS.primary, borderRadius: 10, paddingVertical: 11, marginTop: 12,
  },
  sendButtonText: { color: 'white', fontSize: 15, fontWeight: '700' },
  card: { backgroundColor: COLORS.background, borderRadius: 12, padding: 12, marginTop: 14 },
  infoRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 4 },
  infoLabel: { fontSize: 13, color: COLORS.textSecondary },
  infoValue: { fontSize: 13, color: 'white', fontWeight: '600' },
  noLinkText: { fontSize: 12, color: COLORS.textMuted, fontStyle: 'italic' },

  sectionTitle: { fontSize: 14, fontWeight: '700', color: COLORS.primaryLight, marginTop: 18, marginBottom: 8 },
  statsRow: {
    flexDirection: 'row', backgroundColor: COLORS.background, borderRadius: 12, padding: 12,
    justifyContent: 'space-around', marginBottom: 8,
  },
  // Equal parts: a long label wraps instead of running into the next.
  statItem: { alignItems: 'center', flex: 1, paddingHorizontal: 4 },
  statValue: { fontSize: 16, fontWeight: 'bold', color: 'white' },
  statLabel: { fontSize: 12, color: COLORS.textMuted, marginTop: 2, textAlign: 'center' },
  notesHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: 18, marginBottom: 0 },
  netScore: { fontSize: 20, fontWeight: 'bold' },
  notesHint: { fontSize: 12, color: COLORS.textMuted, marginBottom: 10 },
  noteTypeRow: { flexDirection: 'row', gap: 8, marginBottom: 10 },
  noteTypeButton: {
    flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6,
    borderWidth: 1, borderRadius: 10, paddingVertical: 8,
  },
  noteTypeText: { fontSize: 12, fontWeight: '700' },
  addNoteBox: { backgroundColor: COLORS.background, borderRadius: 12, padding: 12, marginBottom: 12 },
  noteInput: { color: 'white', fontSize: 14, minHeight: 60, textAlignVertical: 'top' },
  noteInputError: { borderWidth: 1, borderColor: COLORS.danger, borderRadius: 8, padding: 6 },
  fieldErrorText: { fontSize: 12, color: COLORS.danger, marginTop: 4 },
  addNoteActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 8 },
  cancelButton: { paddingVertical: 8, paddingHorizontal: 12 },
  cancelButtonText: { color: COLORS.textSecondary, fontSize: 13 },
  saveButton: { backgroundColor: COLORS.primary, borderRadius: 8, paddingVertical: 8, paddingHorizontal: 16 },
  saveButtonText: { color: 'white', fontSize: 13, fontWeight: '700' },
  noNotesText: { fontSize: 13, color: COLORS.textMuted, textAlign: 'center', paddingVertical: 20 },
  noteCard: { flexDirection: 'row', alignItems: 'flex-start', gap: 10, backgroundColor: COLORS.background, borderRadius: 10, padding: 10, marginBottom: 8 },
  noteText: { fontSize: 13, color: 'white' },
  noteMeta: { fontSize: 12, color: COLORS.textMuted, marginTop: 4 },
});
