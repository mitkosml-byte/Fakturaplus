// „Часове и заплащане“: the hours worked and the pay for any period - the
// whole team for whoever plans the schedule (the sums for whoever keeps the
// payroll), one's own for everyone else. Each person: hours, rate, sum and
// whether it is paid; tapped, their days with the corrections, "paid"
// marked or undone, and their period sent to them.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { View, Text, StyleSheet, ScrollView, TouchableOpacity, ActivityIndicator } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { format } from 'date-fns/format';
import { addDays } from 'date-fns/addDays';
import { api } from '../../services/api';
import type { ClockFormat, SchedulePayment, ScheduleLeaveEntry, ShiftNoticeResult, ShiftOccurrence } from '../../types';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { PeriodNavigator } from '../PeriodNavigator';
import { BottomSheet } from '../BottomSheet';
import { Avatar } from '../Avatar';
import { RefreshControl } from '../RefreshControl';
import { usePullRefresh } from '../../hooks/usePullRefresh';
import { useSharedPeriod } from '../../utils/sharedPeriod';
import { formatPeriodLabel, getPeriodBounds } from '../../utils/periodRange';
import { formatMoney, roundCents } from '../../utils/money';
import { hoursNumber, rangeText } from '../../utils/clock';
import { shiftPayKey, shiftPayShares } from '../../utils/pay';
import { periodMessage } from '../../utils/periodMessage';
import { shareOrCopy } from '../../utils/share';
import { Alert } from '../../utils/alert';
import { Toast } from '../../utils/toast';
import { Haptics } from '../../utils/haptics';
import { sheetStyles as s } from './sheetStyles';
import type { SchedulePerson } from './ShiftEditor';

// Paid, partly, still to pay, paid through the payroll, or nothing to pay
// (no rate for the hours).
type Status = 'paid' | 'partial' | 'due' | 'payroll' | 'none';

type Row = {
  key: string;
  name: string;
  picture: string | null;
  hours: number;
  shifts: number;
  pay: number;
  paid: number;
  due: number;
  rates: number[];
  status: Status;
  occs: ShiftOccurrence[];
  payments: SchedulePayment[];
  shares: Map<string, number>;
};

const isoDay = (d: Date) => format(d, 'yyyy-MM-dd');
const dayDate = (day: string) => new Date(`${day}T00:00:00`);
const firstUpper = (text: string) => text.replace(/^./, (c) => c.toUpperCase());

type Props = {
  // Plans the schedule: sees the whole team.
  canManage: boolean;
  // Keeps the payroll: sees the sums and marks them paid.
  canPay: boolean;
  people: SchedulePerson[];
  basisByKey: Record<string, 'gross' | 'net'>;
  clockFormat: ClockFormat;
  ownName: string;
};

export function HoursAndPay({ canManage, canPay, people, basisByKey, clockFormat, ownName }: Props) {
  const { t, dateLocale } = useTranslation();
  // The period every report screen shares (Home, Statistics...).
  const [period, setPeriod] = useSharedPeriod();
  const bounds = getPeriodBounds(period);
  const start = isoDay(bounds.start);
  const end = isoDay(bounds.end);
  const periodLabel = firstUpper(formatPeriodLabel(period, bounds, dateLocale));
  // Inside a sentence the month is written small: „за декември 2026“.
  const periodInText = periodLabel.charAt(0).toLocaleLowerCase() + periodLabel.slice(1);
  // One's own sums are one's own to see; the team's, the payroll's.
  const showMoney = canPay || !canManage;

  const [loading, setLoading] = useState(true);
  const [occurrences, setOccurrences] = useState<ShiftOccurrence[]>([]);
  const [payments, setPayments] = useState<SchedulePayment[]>([]);
  const [leave, setLeave] = useState<ScheduleLeaveEntry[]>([]);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const loadSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    try {
      const [occ, paid, away] = await Promise.all([
        api.getShiftOccurrences(start, end),
        showMoney ? api.getSchedulePayments(start, end) : Promise.resolve({ payments: [] as SchedulePayment[] }),
        canManage ? api.getScheduleLeave(start, end).catch(() => ({ leave: [] as ScheduleLeaveEntry[] })) : Promise.resolve({ leave: [] as ScheduleLeaveEntry[] }),
      ]);
      if (seq !== loadSeq.current) return;
      setOccurrences(occ.occurrences);
      setPayments(paid.payments);
      setLeave(away.leave);
    } catch (error: any) {
      if (seq === loadSeq.current) Alert.alert(t('common.error'), error.message);
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [start, end, showMoney, canManage]);
  useEffect(() => {
    setLoading(true);
    load();
  }, [load]);
  const pull = usePullRefresh(load);

  // Each person: their hours, the pay of each shift to the cent (the days
  // add up to the total - utils/pay), and what of it is paid.
  const rows = useMemo<Row[]>(() => {
    const shares = shiftPayShares(occurrences);
    const byKey = new Map<string, ShiftOccurrence[]>();
    occurrences.forEach((o) => byKey.set(o.user_id, [...(byKey.get(o.user_id) || []), o]));
    return Array.from(byKey.entries()).map(([key, occs]) => {
      const sorted = [...occs].sort((a, b) => a.date.localeCompare(b.date) || a.start_time.localeCompare(b.start_time));
      const mine = payments.filter((p) => p.user_id === key);
      const covered = (day: string) => mine.some((p) => p.period_start <= day && day <= p.period_end);
      let hours = 0;
      let pay = 0;
      let paid = 0;
      let due = 0;
      let onPayroll = false;
      const rates = new Set<number>();
      sorted.forEach((o) => {
        if (o.on_payroll) onPayroll = true;
        if (o.payable === false) return;
        hours += o.hours;
        if (o.hourly_rate == null) return;
        rates.add(o.hourly_rate);
        const share = shares.get(shiftPayKey(o)) ?? 0;
        pay += share;
        if (covered(o.date)) paid += share;
        else due += share;
      });
      pay = roundCents(pay);
      paid = roundCents(paid);
      due = roundCents(due);
      const status: Status = onPayroll ? 'payroll' : pay <= 0 ? 'none' : due <= 0 ? 'paid' : paid <= 0 ? 'due' : 'partial';
      const person = people.find((p) => p.user_id === key);
      return {
        key,
        name: person?.name || sorted[0]?.user_name || ownName,
        picture: person?.picture || null,
        hours,
        shifts: sorted.length,
        pay,
        paid,
        due,
        rates: Array.from(rates),
        status,
        occs: sorted,
        payments: mine,
        shares,
      };
    }).sort((a, b) => a.name.localeCompare(b.name, 'bg'));
  }, [occurrences, payments, people, ownName]);

  const totals = useMemo(() => {
    const sum = rows.reduce((acc, r) => ({
      hours: acc.hours + r.hours,
      pay: acc.pay + r.pay,
      paid: acc.paid + (r.status === 'payroll' ? 0 : r.paid),
      due: acc.due + (r.status === 'payroll' ? 0 : r.due),
    }), { hours: 0, pay: 0, paid: 0, due: 0 });
    return { hours: sum.hours, pay: roundCents(sum.pay), paid: roundCents(sum.paid), due: roundCents(sum.due) };
  }, [rows]);

  const hoursText = (h: number) => t('schedule.lengthHours').replace('{hours}', hoursNumber(h));
  const basisOf = (key: string) => t(basisByKey[key] === 'net' ? 'schedule.inHand' : 'schedule.gross');
  const rateText = (row: Row) => (row.rates.length === 1
    ? t('payroll.perHour').replace('{amount}', formatMoney(row.rates[0]))
    : row.rates.length > 1 ? t('hoursPay.manyRates') : '');
  const statusLook: Record<Status, { label: string; color: string; icon: keyof typeof Ionicons.glyphMap }> = {
    paid: { label: t('hoursPay.paid'), color: COLORS.success, icon: 'checkmark-circle' },
    partial: { label: t('hoursPay.partial'), color: COLORS.warning, icon: 'hourglass-outline' },
    due: { label: t('hoursPay.due'), color: COLORS.warning, icon: 'hourglass-outline' },
    payroll: { label: t('hoursPay.payroll'), color: COLORS.info, icon: 'document-text-outline' },
    none: { label: t('hoursPay.noRate'), color: COLORS.textMuted, icon: 'remove-circle-outline' },
  };
  const openRow = rows.find((r) => r.key === openKey) || null;

  // The period less what is paid already, in ranges - those with something
  // to pay: each marked paid on its own (the server pays a range at a time).
  const unpaidRanges = (row: Row): [string, string][] => {
    const paidRanges = row.payments
      .map((p) => [p.period_start < start ? start : p.period_start, p.period_end > end ? end : p.period_end] as [string, string])
      .filter(([a, b]) => a <= b)
      .sort((a, b) => a[0].localeCompare(b[0]));
    const gaps: [string, string][] = [];
    let cursor = start;
    paidRanges.forEach(([a, b]) => {
      if (a > cursor) gaps.push([cursor, isoDay(addDays(dayDate(a), -1))]);
      if (b >= cursor) cursor = isoDay(addDays(dayDate(b), 1));
    });
    if (cursor <= end) gaps.push([cursor, end]);
    return gaps.filter(([a, b]) => row.occs.some((o) => o.date >= a && o.date <= b && o.payable !== false
      && (row.shares.get(shiftPayKey(o)) ?? 0) > 0));
  };

  const markPaid = (row: Row) => {
    const ranges = unpaidRanges(row);
    if (ranges.length === 0) return;
    Alert.alert(
      t('schedule.markPaidTitle'),
      t('hoursPay.markPaidConfirm').replace('{name}', row.name).replace('{amount}', formatMoney(row.due)).replace('{period}', periodInText),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('schedule.markPaid'),
          onPress: async () => {
            // The parts still to pay - after a question, only those not paid yet.
            const pay = async (confirmDoublePay: boolean, todo: [string, string][]) => {
              setBusy(true);
              let left = todo;
              let told: ShiftNoticeResult | undefined;
              try {
                for (const [a, b] of todo) {
                  const made = await api.createSchedulePayment({ user_id: row.key, period_start: a, period_end: b, confirm_double_pay: confirmDoublePay });
                  told = made.notice ?? told;
                  left = left.slice(1);
                }
                Haptics.success();
                // And whether the person is told of it.
                const first = row.name.split(' ')[0];
                const line = told === 'sent' ? t('hoursPay.noticeSent').replace('{name}', first)
                  : told === 'no_account' ? t('schedule.noticeNoAccount').replace('{name}', first) : '';
                const done = t('hoursPay.paidDone').replace('{name}', row.name);
                Toast.success(line ? `${done}. ${line}` : done);
              } catch (error: any) {
                if (error.status === 428 && !confirmDoublePay) {
                  Alert.alert(t('payRun.doublePayTitle'), error.message, [
                    { text: t('common.cancel'), style: 'cancel' },
                    { text: t('payRun.payAnyway'), style: 'destructive', onPress: () => { pay(true, left); } },
                  ]);
                } else {
                  Alert.alert(t('common.error'), error.message || t('schedule.markPaidError'));
                }
              } finally {
                setBusy(false);
                await load();
              }
            };
            await pay(false, ranges);
          },
        },
      ],
    );
  };

  const undoPayment = (payment: SchedulePayment) => {
    Alert.alert(t('schedule.undoPaidTitle'), t('schedule.undoPaidConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('schedule.undoPaid'),
        style: 'destructive',
        onPress: async () => {
          setBusy(true);
          try {
            await api.deleteSchedulePayment(payment.id);
            Haptics.success();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          } finally {
            setBusy(false);
            await load();
          }
        },
      },
    ]);
  };

  // The person's period as a message to them - their days, hours and (when
  // shown) the sums; the same words as from their card.
  const sendTo = async (row: Row) => {
    const message = periodMessage({
      name: row.name,
      start: bounds.start,
      end: bounds.end,
      occurrences: row.occs,
      leave: leave.filter((entry) => entry.user_id === row.key),
      includePay: showMoney,
      payName: basisOf(row.key),
      clock: clockFormat,
      locale: dateLocale,
      t,
    });
    if (!message) {
      Toast.info(t('teamProfile.shareNothing'));
      return;
    }
    if (await shareOrCopy(message) === 'copied') Toast.success(t('schedule.shareCopied'));
  };

  // The period's report: each person's hours, sum and whether it is paid.
  const shareReport = async () => {
    if (rows.length === 0) return;
    const lines = [t('hoursPay.reportTitle').replace('{period}', periodLabel), ''];
    rows.forEach((r) => {
      const parts = [hoursText(r.hours)];
      if (showMoney && r.pay > 0) parts.push(formatMoney(r.pay));
      if (showMoney && r.status !== 'none') parts.push(statusLook[r.status].label.toLowerCase());
      lines.push(`${r.name}: ${parts.join(' · ')}`);
    });
    lines.push('', t('hoursPay.reportTotal').replace('{hours}', hoursText(totals.hours))
      + (showMoney && totals.pay > 0 ? ` · ${formatMoney(totals.pay)}` : ''));
    if (await shareOrCopy(lines.join('\n')) === 'copied') Toast.success(t('schedule.shareCopied'));
  };

  const statusPill = (status: Status) => {
    const look = statusLook[status];
    return (
      <View style={[styles.pill, { backgroundColor: withAlpha(look.color, 0.15) }]}>
        <Ionicons name={look.icon} size={11} color={look.color} />
        <Text style={[styles.pillText, { color: look.color }]}>{look.label}</Text>
      </View>
    );
  };

  // A person's period: the sums, the days, what is paid, and what to do.
  // In their own view the sums are the card above it - not twice.
  const personPeriod = (row: Row, inSheet: boolean) => (
    <View>
      {inSheet && <View style={styles.personTotals}>
        <View style={styles.totalsCol}>
          <Text style={styles.totalsBigSmall}>{hoursText(row.hours)}</Text>
          <Text style={styles.totalsSub}>{t('hoursPay.worked')}</Text>
        </View>
        {showMoney && row.pay > 0 && (
          <View style={styles.totalsCol}>
            <Text style={styles.totalsBigSmall}>{formatMoney(row.pay)}</Text>
            <Text style={styles.totalsSub}>{basisOf(row.key)}</Text>
          </View>
        )}
      </View>}
      {inSheet && showMoney && row.status !== 'none' && <View style={styles.personStatus}>{statusPill(row.status)}</View>}
      {inSheet && showMoney && row.paid > 0 && row.due > 0 && (
        <View style={styles.personSplit}>
          <Text style={[styles.splitText, { color: COLORS.success }]}>{t('hoursPay.paid')} {formatMoney(row.paid)}</Text>
          <Text style={[styles.splitText, { color: COLORS.warning }]}>{t('hoursPay.due')} {formatMoney(row.due)}</Text>
        </View>
      )}
      {row.occs.map((o) => {
        const share = row.shares.get(shiftPayKey(o)) ?? 0;
        return (
          <View key={`${o.shift_id}-${o.date}-${o.start_time}`} style={styles.dayRow}>
            <Text style={styles.dayLabel}>{firstUpper(format(dayDate(o.date), 'EEEEEE d.MM', { locale: dateLocale }))}</Text>
            <View style={{ flex: 1 }}>
              <Text style={styles.dayTimes}>{rangeText(o.start_time, o.end_time, clockFormat)}</Text>
              {o.adjusted && (
                <Text style={styles.dayFix}>{t('hoursPay.corrected').replace('{hours}', hoursNumber(o.scheduled_hours))}</Text>
              )}
              {o.payable === false && <Text style={styles.dayLeave}>{t('hoursPay.leaveDay')}</Text>}
            </View>
            <Text style={styles.dayHours}>{o.payable === false ? '—' : hoursText(o.hours)}</Text>
            {showMoney && (
              <Text style={styles.dayPay}>{o.payable !== false && share > 0 ? formatMoney(share) : ''}</Text>
            )}
          </View>
        );
      })}
      {showMoney && row.payments.map((p) => (
        <View key={p.id} style={styles.paidLine}>
          <Ionicons name="checkmark-circle" size={16} color={COLORS.success} />
          <Text style={styles.paidText}>
            {t('hoursPay.paidRecord')
              .replace('{period}', `${format(dayDate(p.period_start), 'd.MM', { locale: dateLocale })} – ${format(dayDate(p.period_end), 'd.MM', { locale: dateLocale })}`)
              .replace('{amount}', formatMoney(p.amount))
              .replace('{date}', format(new Date(p.created_at), 'd.MM.yyyy', { locale: dateLocale }))}
          </Text>
          {canPay && (
            <TouchableOpacity onPress={() => undoPayment(p)} disabled={busy} hitSlop={8} accessibilityRole="button">
              <Text style={styles.undoText}>{t('schedule.undoPaid')}</Text>
            </TouchableOpacity>
          )}
        </View>
      ))}
      {row.status === 'payroll' && <Text style={styles.hint}>{t('hoursPay.payrollHint')}</Text>}
      <View style={styles.actions}>
        {canPay && (row.status === 'due' || row.status === 'partial') && (
          <TouchableOpacity style={[styles.actionPrimary, busy && { opacity: 0.6 }]} onPress={() => markPaid(row)} disabled={busy} accessibilityRole="button">
            {busy ? <ActivityIndicator color="white" size="small" /> : (
              <>
                <Ionicons name="cash-outline" size={18} color="white" />
                <Text style={styles.actionPrimaryText}>{t('schedule.markPaid')}</Text>
              </>
            )}
          </TouchableOpacity>
        )}
        <TouchableOpacity style={styles.actionSecondary} onPress={() => sendTo(row)} accessibilityRole="button">
          <Ionicons name="send-outline" size={17} color="white" />
          <Text style={styles.actionSecondaryText}>
            {canManage && inSheet ? t('hoursPay.sendTo').replace('{name}', row.name.split(' ')[0]) : t('hoursPay.share')}
          </Text>
        </TouchableOpacity>
      </View>
    </View>
  );

  return (
    <>
      <ScrollView
        style={styles.content}
        contentContainerStyle={{ paddingBottom: 40 }}
        refreshControl={<RefreshControl refreshing={pull.refreshing} onRefresh={pull.onRefresh} />}
      >
        <PeriodNavigator state={period} onChange={setPeriod} />
        {loading ? (
          <ActivityIndicator size="large" color={COLORS.primary} style={{ marginTop: 40 }} />
        ) : rows.length === 0 ? (
          <View style={styles.empty}>
            <Ionicons name="time-outline" size={56} color={COLORS.border} />
            <Text style={styles.emptyText}>{t('hoursPay.empty')}</Text>
          </View>
        ) : (
          <>
            <View style={styles.totalsCard} testID="hours-totals">
              <View style={styles.totalsHead}>
                <Text style={styles.totalsTitle}>{t('hoursPay.total')}</Text>
                {canManage && (
                  <TouchableOpacity onPress={shareReport} hitSlop={8} accessibilityRole="button" accessibilityLabel={t('hoursPay.shareReport')}>
                    <Ionicons name="share-social-outline" size={19} color={COLORS.primaryLight} />
                  </TouchableOpacity>
                )}
              </View>
              <View style={styles.totalsCols}>
                <View style={styles.totalsCol}>
                  <Text style={styles.totalsBig}>{hoursText(totals.hours)}</Text>
                  <Text style={styles.totalsSub}>{t('hoursPay.worked')}</Text>
                </View>
                {showMoney && totals.pay > 0 && (
                  <View style={styles.totalsCol}>
                    <Text style={styles.totalsBig}>{formatMoney(totals.pay)}</Text>
                    <Text style={styles.totalsSub}>{t('hoursPay.payTotal')}</Text>
                  </View>
                )}
              </View>
              {showMoney && (totals.paid > 0 || totals.due > 0) && (
                <View style={styles.split}>
                  <Text style={[styles.splitText, { color: COLORS.success }]}>
                    {t('hoursPay.paid')} {formatMoney(totals.paid)}
                  </Text>
                  <Text style={[styles.splitText, { color: COLORS.warning }]}>
                    {t('hoursPay.due')} {formatMoney(totals.due)}
                  </Text>
                </View>
              )}
              {!showMoney && <Text style={styles.hint}>{t('hoursPay.sumsForPayroll')}</Text>}
            </View>

            {canManage ? (
              <>
                <Text style={styles.section}>{t('hoursPay.people')}</Text>
                {rows.map((r) => (
                  <TouchableOpacity
                    key={r.key}
                    style={styles.row}
                    onPress={() => setOpenKey(r.key)}
                    accessibilityRole="button"
                    accessibilityLabel={`${r.name}, ${hoursText(r.hours)}${showMoney && r.pay > 0 ? `, ${formatMoney(r.pay)}` : ''}`}
                  >
                    <Avatar uri={r.picture} name={r.name} size={34} />
                    <View style={styles.rowWho}>
                      <Text style={styles.rowName} numberOfLines={1}>{r.name}</Text>
                      <Text style={styles.rowMeta} numberOfLines={1}>
                        {[hoursText(r.hours), showMoney ? rateText(r) : ''].filter(Boolean).join(' · ')}
                      </Text>
                    </View>
                    <View style={styles.rowRight}>
                      {showMoney && r.pay > 0 && <Text style={styles.rowAmount}>{formatMoney(r.pay)}</Text>}
                      {showMoney && r.status !== 'none' && statusPill(r.status)}
                    </View>
                  </TouchableOpacity>
                ))}
              </>
            ) : (
              rows[0] && <View style={styles.ownCard}>{personPeriod(rows[0], false)}</View>
            )}
          </>
        )}
      </ScrollView>

      {/* One person's period: their days, the corrections, paid or not. */}
      <BottomSheet visible={!!openRow} onClose={() => setOpenKey(null)}>
        {openRow && (
          <View style={s.content}>
            <View style={styles.sheetHead}>
              <Avatar uri={openRow.picture} name={openRow.name} size={40} />
              <View style={{ flex: 1 }}>
                <Text style={styles.sheetName} numberOfLines={1}>{openRow.name}</Text>
                <Text style={styles.sheetSub} numberOfLines={1}>
                  {[periodLabel, showMoney ? rateText(openRow) : '', showMoney && openRow.pay > 0 ? basisOf(openRow.key) : ''].filter(Boolean).join(' · ')}
                </Text>
              </View>
              <TouchableOpacity onPress={() => setOpenKey(null)} accessibilityLabel={t('common.close')} hitSlop={8}>
                <Ionicons name="close" size={26} color={COLORS.textSecondary} />
              </TouchableOpacity>
            </View>
            <ScrollView>{personPeriod(openRow, true)}</ScrollView>
          </View>
        )}
      </BottomSheet>
    </>
  );
}

const styles = StyleSheet.create({
  content: { flex: 1, padding: 16 },
  empty: { alignItems: 'center', marginTop: 48, gap: 12 },
  emptyText: { fontSize: 15, color: COLORS.textSecondary, textAlign: 'center' },
  totalsCard: {
    backgroundColor: COLORS.surface, borderRadius: 14, padding: 14, marginTop: 12, marginBottom: 14,
    borderWidth: 1, borderColor: withAlpha(COLORS.border, 0.6),
  },
  totalsHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 },
  totalsTitle: { fontSize: 13, fontWeight: '700', color: COLORS.textSecondary },
  totalsCols: { flexDirection: 'row' },
  totalsCol: { flex: 1, alignItems: 'center' },
  totalsBig: { fontSize: 24, fontWeight: '800', color: 'white' },
  totalsBigSmall: { fontSize: 20, fontWeight: '800', color: 'white' },
  totalsSub: { fontSize: 12, color: COLORS.textSecondary, marginTop: 2 },
  split: {
    flexDirection: 'row', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6,
    marginTop: 12, paddingTop: 10, borderTopWidth: 1, borderTopColor: COLORS.border,
  },
  splitText: { fontSize: 13, fontWeight: '700' },
  hint: { fontSize: 12.5, color: COLORS.textSecondary, marginTop: 10, lineHeight: 17 },
  section: {
    fontSize: 12, fontWeight: '700', color: COLORS.textSecondary, textTransform: 'uppercase',
    letterSpacing: 0.6, marginBottom: 8, marginLeft: 2,
  },
  row: {
    flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, marginBottom: 8, borderRadius: 12,
    backgroundColor: withAlpha(COLORS.surface, 0.85), borderWidth: 1, borderColor: withAlpha(COLORS.border, 0.6),
  },
  rowWho: { flex: 1, minWidth: 0 },
  rowName: { fontSize: 14.5, fontWeight: '700', color: 'white' },
  rowMeta: { fontSize: 12.5, color: COLORS.textSecondary, marginTop: 2 },
  rowRight: { alignItems: 'flex-end', gap: 4 },
  rowAmount: { fontSize: 14.5, fontWeight: '700', color: 'white' },
  pill: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 7, paddingVertical: 2, borderRadius: 8 },
  pillText: { fontSize: 11, fontWeight: '700' },
  personSplit: { flexDirection: 'row', justifyContent: 'center', gap: 16, marginBottom: 6 },
  ownCard: {
    backgroundColor: withAlpha(COLORS.surface, 0.85), borderRadius: 14, padding: 14,
    borderWidth: 1, borderColor: withAlpha(COLORS.border, 0.6),
  },
  personTotals: { flexDirection: 'row', marginTop: 4 },
  personStatus: { alignItems: 'center', marginTop: 8, marginBottom: 4 },
  dayRow: {
    flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 9,
    borderBottomWidth: 1, borderBottomColor: withAlpha(COLORS.border, 0.6),
  },
  dayLabel: { width: 62, fontSize: 13, fontWeight: '600', color: COLORS.textSecondary },
  dayTimes: { fontSize: 13.5, color: 'white' },
  dayFix: { fontSize: 11, fontWeight: '700', color: COLORS.warning, marginTop: 1 },
  dayLeave: { fontSize: 11, fontWeight: '600', color: COLORS.info, marginTop: 1 },
  dayHours: { width: 56, textAlign: 'right', fontSize: 13, color: COLORS.textSecondary },
  dayPay: { width: 62, textAlign: 'right', fontSize: 13.5, fontWeight: '700', color: 'white' },
  paidLine: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 10 },
  paidText: { flex: 1, fontSize: 12.5, color: COLORS.textSecondary },
  undoText: { fontSize: 13, fontWeight: '700', color: COLORS.primaryLight },
  actions: { gap: 8, marginTop: 14 },
  actionPrimary: {
    height: 46, borderRadius: 12, backgroundColor: COLORS.primary,
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
  },
  actionPrimaryText: { fontSize: 15, fontWeight: '700', color: 'white' },
  actionSecondary: {
    height: 44, borderRadius: 12, backgroundColor: withAlpha(COLORS.background, 0.5), borderWidth: 1, borderColor: COLORS.border,
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8,
  },
  actionSecondaryText: { fontSize: 14, fontWeight: '700', color: 'white' },
  sheetHead: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 6 },
  sheetName: { fontSize: 18, fontWeight: '800', color: 'white' },
  sheetSub: { fontSize: 12.5, color: COLORS.textSecondary, marginTop: 2 },
});
