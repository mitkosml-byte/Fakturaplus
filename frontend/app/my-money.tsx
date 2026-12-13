// „Моите пари“: each person's own money - what is free until the next pay
// and per day, quick entries in two taps, envelopes, goals, yearly costs and
// a short lesson when it helps, with the numbers the work already knows.
// Theirs alone: nobody at the company sees it (backend routers/my_money).
import React, { useCallback, useState } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  ActivityIndicator,
  TextInput,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { useFocusEffect, useRouter } from 'expo-router';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { BottomSheet, Expandable, ScreenEnter } from '../src/components';
import { api } from '../src/services/api';
import type { MyMoneyEntry, MyMoneyEntryKind, MyMoneyGoal, MyMoneyReview, MyMoneyView } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, readAmount } from '../src/utils/money';
import { hoursNumber } from '../src/utils/clock';
import { myMoneyPin } from '../src/utils/myMoneyPin';
import { saveJsonFile } from '../src/utils/saveJsonFile';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';

type IconName = keyof typeof Ionicons.glyphMap;
type Refusal = Error & { code?: string };

const PIN_CODES = new Set(['pin_needed', 'pin_wrong', 'pin_locked']);
const ENTRY_ICON: Record<MyMoneyEntryKind, IconName> = {
  spend: 'remove-circle-outline',
  income: 'add-circle-outline',
  save: 'shield-checkmark-outline',
};

function fill(text: string, values: Record<string, string | number>): string {
  return Object.entries(values).reduce((out, [key, value]) => out.split(`{${key}}`).join(String(value)), text);
}

function shortDay(iso: string): string {
  return `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
}

function days(value: number): string {
  return Number.isInteger(value) ? String(value) : formatAmount(value, 2).replace(/[,.]?0+$/, '');
}

export default function MyMoneyScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const [view, setView] = useState<MyMoneyView | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [pinNeeded, setPinNeeded] = useState(false);
  const [pinText, setPinText] = useState('');
  const [pinMessage, setPinMessage] = useState<string | null>(null);
  const [sheet, setSheet] = useState<MyMoneyEntryKind | null>(null);
  const [amountText, setAmountText] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [incomeText, setIncomeText] = useState('');
  const [review, setReview] = useState<MyMoneyReview | null>(null);
  const [pinSheet, setPinSheet] = useState(false);
  const [newPin, setNewPin] = useState('');
  const [lessonsOpen, setLessonsOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api.getMyMoney(myMoneyPin.get()));
      setPinNeeded(false);
      setPinMessage(null);
      setFailed(null);
    } catch (error) {
      const refusal = error as Refusal;
      if (refusal.code && PIN_CODES.has(refusal.code)) {
        myMoneyPin.set(null);
        setView(null);
        setPinNeeded(true);
        setPinMessage(refusal.code === 'pin_needed' ? null : refusal.message);
      } else {
        setFailed(refusal.message);
      }
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(useCallback(() => { load(); }, [load]));

  const envelopeName = (key: string | null | undefined, name?: string | null) =>
    name || t(`myMoney.env.${key || 'other'}`);
  const goalName = (goal: Pick<MyMoneyGoal, 'kind' | 'name'>) => (goal.kind === 'cushion' ? t('myMoney.cushion') : goal.name || '');

  const openPin = () => {
    if (!/^\d{4,8}$/.test(pinText)) {
      setPinMessage(t('myMoney.pinInvalid'));
      return;
    }
    myMoneyPin.set(pinText);
    setPinText('');
    setLoading(true);
    load();
  };

  const forgotPin = async () => {
    try {
      await api.forgotMyMoneyPin();
      Toast.success(t('myMoney.pinRemoved'));
      setLoading(true);
      load();
    } catch {
      Alert.alert(t('myMoney.pinForgot'), t('myMoney.pinForgotHint'));
    }
  };

  const closeSheet = () => {
    setSheet(null);
    setAmountText('');
    setNote('');
  };

  const addEntry = async (kind: MyMoneyEntryKind, target: { envelope?: string | null; goal?: string | null }) => {
    const amount = readAmount(amountText);
    if (!(amount > 0)) {
      Toast.info(t('myMoney.amountNeeded'));
      return;
    }
    setBusy(true);
    try {
      await api.addMyMoneyEntry({ amount, kind, ...target, note: note.trim() || null }, myMoneyPin.get());
      Toast.success(t('myMoney.saved'));
      closeSheet();
      await load();
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveIncome = async () => {
    const income = readAmount(incomeText);
    if (!(income > 0)) {
      Toast.info(t('myMoney.amountNeeded'));
      return;
    }
    setBusy(true);
    try {
      setView(await api.saveMyMoneyPlan({ income }, myMoneyPin.get()));
      setIncomeText('');
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const lessonRead = async (key: string) => {
    try {
      await api.markMyMoneyLessonSeen(key, myMoneyPin.get());
      await load();
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    }
  };

  const loadReview = async () => {
    try {
      setReview(await api.getMyMoneyReview(myMoneyPin.get()));
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    }
  };

  const removeEntry = (entry: MyMoneyEntry) => {
    Alert.alert(t('myMoney.deleteEntry'), `${formatMoney(entry.amount)} · ${shortDay(entry.date)}`, [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'), style: 'destructive', onPress: async () => {
          try {
            await api.deleteMyMoneyEntry(entry.id, myMoneyPin.get());
            await load();
          } catch (error) {
            Alert.alert(t('common.error'), (error as Error).message);
          }
        },
      },
    ]);
  };

  const savePin = async (value: string | null) => {
    if (value !== null && !/^\d{4,8}$/.test(value)) {
      Toast.info(t('myMoney.pinInvalid'));
      return;
    }
    try {
      await api.setMyMoneyPin(value, myMoneyPin.get());
      myMoneyPin.set(value);
      setPinSheet(false);
      setNewPin('');
      Toast.success(t(value ? 'myMoney.pinSaved' : 'myMoney.pinRemoved'));
      await load();
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    }
  };

  const exportData = async () => {
    try {
      const data = await api.exportMyMoney(myMoneyPin.get());
      await saveJsonFile(`moite-pari-${(view?.today ?? '').replace(/-/g, '')}.json`, data, t('myMoney.export'));
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    }
  };

  const deleteAll = () => {
    Alert.alert(t('myMoney.deleteAll'), t('myMoney.deleteAllConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('myMoney.deleteAll'), style: 'destructive', onPress: async () => {
          try {
            await api.deleteMyMoney(myMoneyPin.get());
            myMoneyPin.set(null);
            Toast.success(t('myMoney.deleted'));
            await load();
          } catch (error) {
            Alert.alert(t('common.error'), (error as Error).message);
          }
        },
      },
    ]);
  };

  const hero = () => {
    if (!view) return null;
    const s = view.summary;
    if (!s.base_income) {
      return (
        <View style={styles.card} testID="my-money-setup">
          <Text style={styles.cardTitle}>{t('myMoney.setupTitle')}</Text>
          <Text style={styles.muted}>{t('myMoney.setupHint')}</Text>
          <TextInput
            value={incomeText}
            onChangeText={setIncomeText}
            placeholder={t('myMoney.incomePlaceholder')}
            placeholderTextColor={COLORS.textMuted}
            keyboardType="decimal-pad"
            style={styles.input}
            accessibilityLabel={t('myMoney.incomePlaceholder')}
          />
          <TouchableOpacity style={styles.primaryButton} onPress={saveIncome} disabled={busy} accessibilityRole="button">
            <Text style={styles.primaryButtonText}>{t('myMoney.save')}</Text>
          </TouchableOpacity>
        </View>
      );
    }
    const one = s.days_left === 1;
    const daysLine = view.cycle.pay_day
      ? (one ? t('myMoney.untilPayOne') : fill(t('myMoney.untilPay'), { days: s.days_left }))
      : (one ? t('myMoney.untilMonthEndOne') : fill(t('myMoney.untilMonthEnd'), { days: s.days_left }));
    const paceColor = s.pace === 'fast' ? COLORS.warning : s.pace === 'slow' ? COLORS.success : COLORS.textLight;
    return (
      <LinearGradient colors={[COLORS.primary, COLORS.primaryDark]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.hero}>
        <Text style={styles.heroDays}>{daysLine}</Text>
        {s.left >= 0 ? (
          <>
            <Text style={styles.heroLabel}>{t('myMoney.free')}</Text>
            <Text style={styles.heroAmount} testID="my-money-left">{formatMoney(s.left)}</Text>
            <Text style={styles.heroPerDay} testID="my-money-per-day">{fill(t('myMoney.perDay'), { amount: formatMoney(s.per_day) })}</Text>
          </>
        ) : (
          <Text style={styles.heroOver} testID="my-money-left">{fill(t('myMoney.over'), { amount: formatMoney(-s.left) })}</Text>
        )}
        {s.carried > 0 && <Text style={styles.heroSmall}>{fill(t('myMoney.carried'), { amount: formatMoney(s.carried) })}</Text>}
        {s.pace && (
          <View style={[styles.paceChip, { borderColor: withAlpha(paceColor, 0.6) }]}>
            <Text style={[styles.paceText, { color: paceColor }]}>{t(`myMoney.pace.${s.pace}`)}</Text>
          </View>
        )}
        <Text style={styles.heroSmall}>
          {fill(t('myMoney.breakdown'), {
            income: formatMoney(s.income), aside: formatMoney(s.set_aside), bills: formatMoney(s.bills), spent: formatMoney(s.spent),
          })}
        </Text>
        {s.income_source === 'work' && <Text style={styles.heroSmall}>{t('myMoney.incomeFromWork')}</Text>}
      </LinearGradient>
    );
  };

  const workCard = () => {
    if (!view) return null;
    const work = view.work;
    if (!work.company) {
      return (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>{t('myMoney.work')}</Text>
          <Text style={styles.muted}>{t('myMoney.work.none')}</Text>
        </View>
      );
    }
    const payDay = view.cycle.pay_day;
    const lines: { key: string; icon: IconName; text: string; muted?: boolean }[] = [];
    lines.push({
      key: 'payday', icon: 'calendar-outline',
      text: payDay
        ? fill(t(view.cycle.pay_day_from === 'own' ? 'myMoney.work.payDayOwn' : 'myMoney.work.payDay'), { day: payDay })
        : t('myMoney.work.noPayDay'),
    });
    if (work.shifts && work.shifts.count > 0) {
      lines.push({
        key: 'shifts', icon: 'time-outline',
        text: fill(t('myMoney.work.shifts'), { count: work.shifts.count, hours: hoursNumber(work.shifts.hours), done: hoursNumber(work.shifts.done_hours) }),
      });
      if (work.shifts.estimated_pay) {
        lines.push({ key: 'estimated', icon: 'cash-outline', text: fill(t('myMoney.work.estimated'), { amount: formatMoney(work.shifts.estimated_pay) }) });
      }
      if (work.shifts.next) {
        lines.push({
          key: 'next', icon: 'arrow-forward-circle-outline',
          text: fill(t('myMoney.work.next'), { date: shortDay(work.shifts.next.date), from: work.shifts.next.start_time, to: work.shifts.next.end_time }),
        });
      }
    }
    if (work.leave) {
      lines.push({ key: 'leave', icon: 'sunny-outline', text: fill(t('myMoney.work.leave'), { days: days(work.leave.remaining) }) });
    }
    if (work.sick_days) {
      lines.push({ key: 'sick', icon: 'medkit-outline', text: fill(t('myMoney.work.sick'), { days: work.sick_days }) });
    }
    if (work.pay) {
      lines.push({ key: 'pay', icon: 'wallet-outline', text: fill(t('myMoney.work.pay'), { net: formatMoney(work.pay.net), gross: formatMoney(work.pay.gross) }) });
      // By the hour: what the pay is made of - this month's hours at the rate.
      if (work.pay.hourly_rate) {
        lines.push({
          key: 'hours', icon: 'time-outline',
          text: fill(t('myMoney.work.payHours'), { hours: hoursNumber(work.pay.hours ?? 0), rate: formatMoney(work.pay.hourly_rate) }),
        });
      }
      if (work.pay.vouchers > 0) {
        lines.push({ key: 'vouchers', icon: 'restaurant-outline', text: fill(t('myMoney.work.vouchers'), { amount: formatMoney(work.pay.vouchers) }) });
      }
      if (work.pay.holiday_days > 0) {
        lines.push({ key: 'holiday', icon: 'star-outline', text: fill(t('myMoney.work.holiday'), { days: work.pay.holiday_days }) });
      }
      lines.push({ key: 'estimate', icon: 'information-circle-outline', text: t('myMoney.work.estimateNote'), muted: true });
    } else if (!work.pay_visible) {
      lines.push({ key: 'hidden', icon: 'eye-off-outline', text: t('myMoney.work.payHidden'), muted: true });
    }
    return (
      <View style={styles.card} testID="my-money-work">
        <Text style={styles.sectionTitle}>{t('myMoney.work')}</Text>
        {lines.map((line) => (
          <View key={line.key} style={styles.line}>
            <Ionicons name={line.icon} size={16} color={line.muted ? COLORS.textMuted : COLORS.primaryLight} />
            <Text style={line.muted ? styles.lineMuted : styles.lineText}>{line.text}</Text>
          </View>
        ))}
      </View>
    );
  };

  const bar = (used: number, whole: number, over: boolean) => (
    <View style={styles.barTrack}>
      <View style={[styles.barFill, {
        width: `${Math.min(whole > 0 ? (used / whole) * 100 : 0, 100)}%`,
        backgroundColor: over ? COLORS.danger : COLORS.primary,
      }]} />
    </View>
  );

  const envelopesCard = () => {
    if (!view) return null;
    const rows = view.summary.envelopes;
    const anyLimit = rows.some((row) => row.limit > 0);
    return (
      <View style={styles.card} testID="my-money-envelopes">
        <View style={styles.cardHead}>
          <Text style={styles.sectionTitle}>{t('myMoney.envelopes')}</Text>
          <TouchableOpacity onPress={() => router.push('/my-money-plan')} accessibilityRole="button">
            <Text style={styles.link}>{anyLimit ? t('myMoney.edit') : t('myMoney.setLimits')}</Text>
          </TouchableOpacity>
        </View>
        {rows.filter((row) => row.limit > 0 || row.spent > 0).map((row) => {
          const whole = row.limit + row.carried;
          const over = row.left < 0;
          return (
            <View key={row.key} style={styles.envelope}>
              <View style={styles.envelopeTop}>
                <Text style={styles.envelopeName}>{envelopeName(row.key, row.name)}</Text>
                <Text style={[styles.envelopeLeft, over && { color: COLORS.danger }]}>
                  {row.limit > 0
                    ? (over ? fill(t('myMoney.envOver'), { amount: formatMoney(-row.left) }) : fill(t('myMoney.envLeft'), { amount: formatMoney(row.left) }))
                    : fill(t('myMoney.envNoLimit'), { spent: formatMoney(row.spent) })}
                </Text>
              </View>
              {row.limit > 0 && bar(row.spent, whole, over)}
              {row.limit > 0 && (
                <Text style={styles.lineMuted}>
                  {fill(t('myMoney.envSpent'), { spent: formatMoney(row.spent), limit: formatMoney(row.limit) })}
                  {row.carried > 0 ? ` · ${fill(t('myMoney.envCarried'), { amount: formatMoney(row.carried) })}` : ''}
                </Text>
              )}
            </View>
          );
        })}
        {anyLimit && <Text style={styles.lineMuted}>{t('myMoney.billsNote')}</Text>}
      </View>
    );
  };

  const goalsCard = () => {
    if (!view) return null;
    return (
      <View style={styles.card} testID="my-money-goals">
        <View style={styles.cardHead}>
          <Text style={styles.sectionTitle}>{t('myMoney.goals')}</Text>
          <TouchableOpacity onPress={() => router.push('/my-money-plan')} accessibilityRole="button">
            <Text style={styles.link}>{t('myMoney.edit')}</Text>
          </TouchableOpacity>
        </View>
        {view.goals.map((goal) => (
          <View key={goal.id} style={styles.envelope}>
            <View style={styles.envelopeTop}>
              <Text style={styles.envelopeName}>{goalName(goal)}</Text>
              <Text style={styles.envelopeLeft}>
                {goal.target > 0 ? fill(t('myMoney.goalProgress'), { saved: formatMoney(goal.saved), target: formatMoney(goal.target) }) : t('myMoney.noTarget')}
              </Text>
            </View>
            {goal.target > 0 && bar(goal.saved, goal.target, false)}
            {goal.monthly > 0 && <Text style={styles.lineMuted}>{fill(t('myMoney.goalMonthly'), { amount: formatMoney(goal.monthly) })}</Text>}
            {goal.kind === 'cushion' && view.cushion_steps[0] > 0 && (
              <Text style={styles.lineMuted}>
                {fill(t('myMoney.cushionSteps'), { one: formatMoney(view.cushion_steps[0]), three: formatMoney(view.cushion_steps[1]) })}
              </Text>
            )}
          </View>
        ))}
      </View>
    );
  };

  const yearlyCard = () => {
    if (!view) return null;
    const yearly = view.yearly;
    const named = (key: string, name?: string | null) => name || t(`myMoney.year.${key}`);
    return (
      <View style={styles.card} testID="my-money-yearly">
        <View style={styles.cardHead}>
          <Text style={styles.sectionTitle}>{t('myMoney.yearly')}</Text>
          <TouchableOpacity onPress={() => router.push('/my-money-plan')} accessibilityRole="button">
            <Text style={styles.link}>{t('myMoney.edit')}</Text>
          </TouchableOpacity>
        </View>
        {yearly.items.length === 0 ? (
          <Text style={styles.muted}>{t('myMoney.yearlyEmpty')}</Text>
        ) : (
          <>
            <Text style={styles.lineText}>{fill(t('myMoney.yearlyMonthly'), { amount: formatMoney(yearly.monthly) })}</Text>
            {yearly.this_month.length > 0 && (
              <Text style={[styles.lineText, { color: COLORS.warning }]}>
                {fill(t('myMoney.yearlyThisMonth'), {
                  items: yearly.this_month.map((key) => named(key, yearly.items.find((i) => i.key === key)?.name)).join(', '),
                })}
              </Text>
            )}
            {yearly.items.map((item) => (
              <View key={item.key} style={styles.yearRow}>
                <Text style={styles.yearName}>{named(item.key, item.name)}</Text>
                <Text style={styles.lineMuted}>{formatMoney(item.amount)}{item.month ? ` · ${String(item.month).padStart(2, '0')}` : ''}</Text>
              </View>
            ))}
          </>
        )}
      </View>
    );
  };

  const lessonCard = () => {
    if (!view) return null;
    return (
      <View style={styles.card} testID="my-money-learn">
        <Text style={styles.sectionTitle}>{t('myMoney.learn')}</Text>
        {view.lesson && (
          <View style={styles.lesson}>
            <Text style={styles.lessonTitle}>{t(`myMoney.lesson.${view.lesson}.title`)}</Text>
            <Text style={styles.lessonBody}>{t(`myMoney.lesson.${view.lesson}.body`)}</Text>
            <TouchableOpacity style={styles.secondaryButton} onPress={() => lessonRead(view.lesson as string)} accessibilityRole="button">
              <Text style={styles.secondaryButtonText}>{t('myMoney.gotIt')}</Text>
            </TouchableOpacity>
          </View>
        )}
        <TouchableOpacity style={styles.cardHead} onPress={() => setLessonsOpen((open) => !open)} accessibilityRole="button">
          <Text style={styles.link}>{t('myMoney.allLessons')}</Text>
          <Ionicons name={lessonsOpen ? 'chevron-up' : 'chevron-down'} size={16} color={COLORS.primaryLight} />
        </TouchableOpacity>
        <Expandable expanded={lessonsOpen}>
          {view.lessons.map((lesson) => (
            <View key={lesson.key} style={styles.lessonListItem}>
              <Text style={styles.lessonTitle}>{t(`myMoney.lesson.${lesson.key}.title`)}</Text>
              <Text style={styles.lessonBody}>{t(`myMoney.lesson.${lesson.key}.body`)}</Text>
            </View>
          ))}
        </Expandable>
        <Text style={styles.lineMuted}>{t('myMoney.educational')}</Text>
      </View>
    );
  };

  const entriesCard = () => {
    if (!view || view.entries.length === 0) return null;
    return (
      <View style={styles.card} testID="my-money-entries">
        <Text style={styles.sectionTitle}>{t('myMoney.recent')}</Text>
        {view.entries.map((entry) => {
          const goal = view.goals.find((g) => g.id === entry.goal);
          const label = entry.kind === 'spend'
            ? envelopeName(entry.envelope, view.plan.envelopes.find((e) => e.key === entry.envelope)?.name)
            : entry.kind === 'save' ? (goal ? goalName(goal) : t('myMoney.addSave')) : t('myMoney.addIncome');
          const sign = entry.kind === 'spend' ? '−' : entry.kind === 'income' ? '+' : '';
          return (
            <View key={entry.id} style={styles.entry}>
              <Ionicons name={ENTRY_ICON[entry.kind]} size={18} color={entry.kind === 'spend' ? COLORS.textSecondary : COLORS.success} />
              <View style={styles.entryText}>
                <Text style={styles.entryLabel}>{label}{entry.note ? ` · ${entry.note}` : ''}</Text>
                <Text style={styles.lineMuted}>{shortDay(entry.date)}</Text>
              </View>
              <Text style={styles.entryAmount}>{sign}{formatMoney(entry.amount)}</Text>
              <TouchableOpacity onPress={() => removeEntry(entry)} accessibilityLabel={`${t('myMoney.deleteEntry')}: ${label}`} style={styles.entryDelete}>
                <Ionicons name="close" size={16} color={COLORS.textMuted} />
              </TouchableOpacity>
            </View>
          );
        })}
      </View>
    );
  };

  const reviewCard = () => {
    if (!view?.started) return null;
    return (
      <View style={styles.card}>
        <TouchableOpacity style={styles.cardHead} onPress={loadReview} accessibilityRole="button">
          <Text style={styles.sectionTitle}>{t('myMoney.review')}</Text>
          <Ionicons name="chevron-down" size={18} color={COLORS.textSecondary} />
        </TouchableOpacity>
        {review && (review.period.entries === 0 ? (
          <Text style={styles.muted}>{t('myMoney.reviewEmpty')}</Text>
        ) : (
          <>
            <Text style={styles.lineMuted}>{shortDay(review.period.start)} – {shortDay(review.period.end)}</Text>
            <Text style={styles.lineText}>
              {fill(t('myMoney.reviewLine'), {
                spent: formatMoney(review.period.spent), bills: formatMoney(review.period.bills), saved: formatMoney(review.period.saved),
              })}
            </Text>
            {review.before.entries > 0 && (
              <Text style={styles.lineMuted}>{fill(t('myMoney.reviewCompare'), { spent: formatMoney(review.before.spent) })}</Text>
            )}
            {review.period.envelopes.filter((e) => e.spent > 0).map((e) => (
              <Text key={e.key} style={styles.lineMuted}>• {envelopeName(e.key, e.name)}: {formatMoney(e.spent)}</Text>
            ))}
          </>
        ))}
      </View>
    );
  };

  const dataCard = () => {
    if (!view) return null;
    return (
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>{t('myMoney.yourData')}</Text>
        <Text style={styles.muted}>{t('myMoney.leaveNote')}</Text>
        <TouchableOpacity style={styles.dataRow} onPress={() => setPinSheet(true)} accessibilityRole="button">
          <Ionicons name="keypad-outline" size={18} color={COLORS.primaryLight} />
          <Text style={styles.dataText}>{view.pin ? t('myMoney.pinChange') : t('myMoney.pinSet')}</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.dataRow} onPress={exportData} accessibilityRole="button">
          <Ionicons name="download-outline" size={18} color={COLORS.primaryLight} />
          <Text style={styles.dataText}>{t('myMoney.export')}</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.dataRow} onPress={deleteAll} accessibilityRole="button">
          <Ionicons name="trash-outline" size={18} color={COLORS.danger} />
          <Text style={[styles.dataText, { color: COLORS.danger }]}>{t('myMoney.deleteAll')}</Text>
        </TouchableOpacity>
      </View>
    );
  };

  const pinGate = () => (
    <View style={styles.card} testID="my-money-pin">
      <Ionicons name="lock-closed" size={28} color={COLORS.primaryLight} style={{ alignSelf: 'center' }} />
      <Text style={[styles.cardTitle, { textAlign: 'center' }]}>{t('myMoney.pinEnter')}</Text>
      <TextInput
        value={pinText}
        onChangeText={(text) => setPinText(text.replace(/\D/g, '').slice(0, 8))}
        keyboardType="number-pad"
        secureTextEntry
        style={[styles.input, styles.pinInput]}
        accessibilityLabel={t('myMoney.pinEnter')}
        onSubmitEditing={openPin}
        autoFocus
      />
      {!!pinMessage && <Text style={[styles.muted, { color: COLORS.danger, textAlign: 'center' }]}>{pinMessage}</Text>}
      <TouchableOpacity style={styles.primaryButton} onPress={openPin} accessibilityRole="button">
        <Text style={styles.primaryButtonText}>{t('myMoney.pinOpen')}</Text>
      </TouchableOpacity>
      <TouchableOpacity onPress={forgotPin} style={{ alignSelf: 'center', paddingVertical: 8 }} accessibilityRole="button">
        <Text style={styles.link}>{t('myMoney.pinForgot')}</Text>
      </TouchableOpacity>
    </View>
  );

  const sheetTitle = sheet === 'spend' ? t('myMoney.spend') : sheet === 'income' ? t('myMoney.addIncome') : t('myMoney.addSave');

  return (
    <ScreenEnter>
      <View style={styles.screen}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.iconButton} accessibilityLabel={t('common.back')}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title}>{t('myMoney.title')}</Text>
            <View style={{ width: 40 }} />
          </View>
          <ScrollView
            style={styles.content}
            contentContainerStyle={{ paddingBottom: 48 }}
            keyboardShouldPersistTaps="handled"
            refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); load(); }} tintColor={COLORS.primary} />}
          >
            <Text style={styles.private}>{t('myMoney.private')}</Text>
            {loading ? (
              <ActivityIndicator size="large" color={COLORS.primary} style={{ marginTop: 40 }} />
            ) : pinNeeded ? (
              pinGate()
            ) : !view ? (
              <View style={styles.card}>
                <Text style={styles.muted}>{failed}</Text>
                <TouchableOpacity style={styles.primaryButton} onPress={() => { setLoading(true); load(); }}>
                  <Text style={styles.primaryButtonText}>{t('errorBoundary.retry')}</Text>
                </TouchableOpacity>
              </View>
            ) : (
              <>
                {view.unreadable && <View style={styles.card}><Text style={[styles.muted, { color: COLORS.danger }]}>{t('myMoney.unreadable')}</Text></View>}
                {hero()}
                {!!view.summary.base_income && (
                  <View style={styles.quickRow}>
                    {([
                      ['spend', 'remove', t('myMoney.spend')],
                      ['income', 'add', t('myMoney.addIncome')],
                      ['save', 'shield-checkmark-outline', t('myMoney.addSave')],
                    ] as [MyMoneyEntryKind, IconName, string][]).map(([kind, icon, label]) => (
                      <TouchableOpacity key={kind} style={styles.quickButton} onPress={() => setSheet(kind)} accessibilityRole="button" accessibilityLabel={label}>
                        <Ionicons name={icon} size={20} color="white" />
                        <Text style={styles.quickText}>{label}</Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                )}
                {workCard()}
                {envelopesCard()}
                {goalsCard()}
                {yearlyCard()}
                {lessonCard()}
                {entriesCard()}
                {reviewCard()}
                {dataCard()}
              </>
            )}
          </ScrollView>
        </SafeAreaView>
      </View>

      <BottomSheet visible={!!sheet} onClose={closeSheet}>
        <Text style={styles.sheetTitle}>{sheetTitle}</Text>
        <TextInput
          value={amountText}
          onChangeText={setAmountText}
          placeholder={t('myMoney.amount')}
          placeholderTextColor={COLORS.textMuted}
          keyboardType="decimal-pad"
          style={[styles.input, styles.amountInput]}
          accessibilityLabel={t('myMoney.amount')}
          autoFocus
        />
        <TextInput
          value={note}
          onChangeText={setNote}
          placeholder={t('myMoney.notePlaceholder')}
          placeholderTextColor={COLORS.textMuted}
          style={styles.input}
          maxLength={120}
          accessibilityLabel={t('myMoney.notePlaceholder')}
        />
        {sheet === 'spend' && view && (
          <>
            <Text style={styles.muted}>{t('myMoney.pickEnvelope')}</Text>
            <View style={styles.chips}>
              {view.plan.envelopes.map((e) => (
                <TouchableOpacity key={e.key} style={styles.chip} disabled={busy} onPress={() => addEntry('spend', { envelope: e.key })} accessibilityRole="button">
                  <Text style={styles.chipText}>{envelopeName(e.key, e.name)}</Text>
                </TouchableOpacity>
              ))}
              <TouchableOpacity style={styles.chip} disabled={busy} onPress={() => addEntry('spend', { envelope: null })} accessibilityRole="button">
                <Text style={styles.chipText}>{t('myMoney.env.other')}</Text>
              </TouchableOpacity>
            </View>
          </>
        )}
        {sheet === 'income' && (
          <>
            <Text style={styles.muted}>{t('myMoney.incomeHint')}</Text>
            <TouchableOpacity style={styles.primaryButton} disabled={busy} onPress={() => addEntry('income', {})} accessibilityRole="button">
              <Text style={styles.primaryButtonText}>{t('myMoney.addIncomeButton')}</Text>
            </TouchableOpacity>
          </>
        )}
        {sheet === 'save' && view && (
          <>
            <Text style={styles.muted}>{t('myMoney.pickGoal')}</Text>
            <View style={styles.chips}>
              {view.goals.map((goal) => (
                <TouchableOpacity key={goal.id} style={styles.chip} disabled={busy} onPress={() => addEntry('save', { goal: goal.id })} accessibilityRole="button">
                  <Text style={styles.chipText}>{goalName(goal)}</Text>
                </TouchableOpacity>
              ))}
            </View>
          </>
        )}
      </BottomSheet>

      <BottomSheet visible={pinSheet} onClose={() => { setPinSheet(false); setNewPin(''); }}>
        <Text style={styles.sheetTitle}>{t('myMoney.pinTitle')}</Text>
        <Text style={styles.muted}>{t('myMoney.pinHint')}</Text>
        <TextInput
          value={newPin}
          onChangeText={(text) => setNewPin(text.replace(/\D/g, '').slice(0, 8))}
          keyboardType="number-pad"
          secureTextEntry
          style={[styles.input, styles.pinInput]}
          accessibilityLabel={t('myMoney.pinTitle')}
        />
        <TouchableOpacity style={styles.primaryButton} onPress={() => savePin(newPin)} accessibilityRole="button">
          <Text style={styles.primaryButtonText}>{view?.pin ? t('myMoney.pinChange') : t('myMoney.pinSet')}</Text>
        </TouchableOpacity>
        {view?.pin && (
          <TouchableOpacity style={styles.secondaryButton} onPress={() => savePin(null)} accessibilityRole="button">
            <Text style={styles.secondaryButtonText}>{t('myMoney.pinRemove')}</Text>
          </TouchableOpacity>
        )}
      </BottomSheet>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: COLORS.background },
  container: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  iconButton: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(255,255,255,0.1)',
  },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  content: { flex: 1, paddingHorizontal: 16 },
  private: { color: COLORS.textSecondary, fontSize: 12, lineHeight: 17, marginBottom: 12 },
  card: {
    backgroundColor: withAlpha(COLORS.surface, 0.92),
    borderRadius: 16,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    marginBottom: 12,
    gap: 8,
  },
  cardHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  cardTitle: { color: 'white', fontSize: 17, fontWeight: '800' },
  sectionTitle: { color: 'white', fontSize: 15, fontWeight: '800' },
  muted: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 18 },
  link: { color: COLORS.primaryLight, fontSize: 13, fontWeight: '700' },
  input: {
    backgroundColor: withAlpha(COLORS.background, 0.8),
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    color: 'white',
    fontSize: 15,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  amountInput: { fontSize: 22, fontWeight: '800' },
  pinInput: { fontSize: 22, letterSpacing: 8, textAlign: 'center' },
  primaryButton: { backgroundColor: COLORS.primary, borderRadius: 12, paddingVertical: 12, alignItems: 'center' },
  primaryButtonText: { color: 'white', fontSize: 15, fontWeight: '800' },
  secondaryButton: {
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.primaryLight,
    paddingVertical: 10,
    alignItems: 'center',
  },
  secondaryButtonText: { color: COLORS.primaryLight, fontSize: 14, fontWeight: '700' },
  hero: { borderRadius: 20, padding: 18, marginBottom: 12, gap: 4 },
  heroDays: { color: 'rgba(255,255,255,0.9)', fontSize: 14, fontWeight: '700' },
  heroLabel: { color: 'rgba(255,255,255,0.8)', fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.6, marginTop: 8 },
  heroAmount: { color: 'white', fontSize: 36, fontWeight: '900' },
  heroPerDay: { color: 'white', fontSize: 16, fontWeight: '700' },
  heroOver: { color: COLORS.warningLight, fontSize: 22, fontWeight: '900', marginTop: 8 },
  heroSmall: { color: 'rgba(255,255,255,0.8)', fontSize: 12, lineHeight: 17, marginTop: 4 },
  paceChip: {
    alignSelf: 'flex-start',
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 10,
    paddingVertical: 4,
    marginTop: 8,
    backgroundColor: 'rgba(0,0,0,0.18)',
  },
  paceText: { fontSize: 12, fontWeight: '800' },
  quickRow: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  quickButton: {
    flex: 1,
    alignItems: 'center',
    gap: 4,
    paddingVertical: 12,
    borderRadius: 14,
    backgroundColor: withAlpha(COLORS.primary, 0.35),
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primaryLight, 0.4),
  },
  quickText: { color: 'white', fontSize: 13, fontWeight: '700' },
  line: { flexDirection: 'row', alignItems: 'flex-start', gap: 8 },
  lineText: { color: COLORS.textLight, fontSize: 13, lineHeight: 18, flex: 1 },
  lineMuted: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17, flexShrink: 1 },
  envelope: { gap: 4, paddingVertical: 4 },
  envelopeTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 },
  envelopeName: { color: 'white', fontSize: 14, fontWeight: '700', flexShrink: 1 },
  envelopeLeft: { color: COLORS.textLight, fontSize: 13, fontWeight: '600', textAlign: 'right', flexShrink: 1 },
  barTrack: { height: 8, borderRadius: 4, backgroundColor: withAlpha(COLORS.textMuted, 0.3), overflow: 'hidden' },
  barFill: { height: 8, borderRadius: 4 },
  yearRow: { flexDirection: 'row', justifyContent: 'space-between', gap: 8 },
  yearName: { color: COLORS.textLight, fontSize: 13, flexShrink: 1 },
  lesson: {
    backgroundColor: withAlpha(COLORS.primary, 0.14),
    borderRadius: 12,
    padding: 12,
    gap: 6,
  },
  lessonListItem: { gap: 4, paddingVertical: 6 },
  lessonTitle: { color: 'white', fontSize: 14, fontWeight: '800' },
  lessonBody: { color: COLORS.textLight, fontSize: 13, lineHeight: 19 },
  entry: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 6 },
  entryText: { flex: 1, minWidth: 0 },
  entryLabel: { color: 'white', fontSize: 14, fontWeight: '600' },
  entryAmount: { color: 'white', fontSize: 14, fontWeight: '800' },
  entryDelete: { padding: 6 },
  dataRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8 },
  dataText: { color: COLORS.textLight, fontSize: 14, fontWeight: '600' },
  sheetTitle: { color: 'white', fontSize: 18, fontWeight: '800', marginBottom: 10 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 8 },
  chip: {
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.primaryLight,
    paddingHorizontal: 14,
    paddingVertical: 9,
    backgroundColor: withAlpha(COLORS.primary, 0.18),
  },
  chipText: { color: 'white', fontSize: 14, fontWeight: '700' },
});
