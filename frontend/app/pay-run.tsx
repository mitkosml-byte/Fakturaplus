import React, { useState, useCallback } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  ImageBackground,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { usePullRefresh } from '../src/hooks/usePullRefresh';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter, useFocusEffect } from 'expo-router';
import { format } from 'date-fns/format';
import { Alert } from '../src/utils/alert';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { BatchPayResultItem, HourlyBasis } from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, Avatar } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney } from '../src/utils/money';
import { hasPay, paidByTheHour } from '../src/utils/pay';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

function toDateStr(d: Date): string {
  return format(d, 'yyyy-MM-dd');
}

// One row for each person of the team (server: services/people): their
// salary not yet paid for the month and their hours from the schedule not
// yet paid - one tick pays both. Before, the same person could stand twice,
// once on each list. One paid by the hour on the payroll is paid through
// it: their hours make the month's salary, never a schedule payment too.
type PayRow = {
  key: string;
  name: string;
  picture: string | null;
  employeeId: string | null;
  salary: number | null;
  agreement: string | null;
  // By the hour on the payroll: the month's hours, and whether their rate
  // is gross or in hand.
  payrollHours: number;
  basis: HourlyBasis | null;
  hours: number;
  hourlyPay: number;
};

export default function PayRunScreen() {
  const router = useRouter();
  const { t, dateLocale } = useTranslation();
  const { hasPermission } = useAuth();
  const canManage = hasPermission('manage_payroll');

  const [selectedMonth, setSelectedMonth] = useState(new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  const [loading, setLoading] = useState(true);
  const [rows, setRows] = useState<PayRow[]>([]);
  // Whether there is anyone to pay at all this month - with no one, "everyone
  // is paid" would not be true.
  const [anyoneToPay, setAnyoneToPay] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [processing, setProcessing] = useState(false);
  const [results, setResults] = useState<BatchPayResultItem[] | null>(null);

  const periodMonth = selectedMonth.getMonth() + 1;
  const periodYear = selectedMonth.getFullYear();
  const monthStart = toDateStr(new Date(periodYear, periodMonth - 1, 1));
  const monthEnd = toDateStr(new Date(periodYear, periodMonth, 0));

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [employees, entries, occData, paymentsData] = await Promise.all([
        api.getEmployees(true),
        api.getPayrollEntries({ month: periodMonth, year: periodYear }),
        api.getShiftOccurrences(monthStart, monthEnd),
        api.getSchedulePayments(monthStart, monthEnd),
      ]);

      const paidEmployeeIds = new Set(entries.map((e) => e.employee_id));
      const totalsByKey: Record<string, { hours: number; pay: number; name: string }> = {};
      // The hours of whoever is paid by the hour on the payroll: their salary.
      const payrollTotals: Record<string, { hours: number; pay: number; name: string }> = {};
      // The same rule the server pays by: a day of the person's leave is
      // not paid unless a manager recorded the hours actually worked.
      occData.occurrences.filter((o) => o.payable !== false).forEach((o) => {
        const totals = o.on_payroll ? payrollTotals : totalsByKey;
        const cur = totals[o.user_id] || { hours: 0, pay: 0, name: o.user_name };
        cur.hours += o.hours;
        cur.pay += o.hours * (o.hourly_rate || 0);
        totals[o.user_id] = cur;
      });
      const paidKeys = new Set(paymentsData.payments.map((p) => p.user_id));

      const byKey = new Map<string, PayRow>();
      employees.forEach((e) => {
        const key = e.key || e.linked_user_id || `person:${e.id}`;
        const hourly = paidByTheHour(e);
        const month = payrollTotals[key] || { hours: 0, pay: 0 };
        const salary = hourly ? (month.pay > 0 ? Math.round(month.pay * 100) / 100 : null) : e.base_salary;
        byKey.set(key, {
          key, name: e.name, picture: e.picture || null, employeeId: e.id,
          salary: hasPay(e) && !paidEmployeeIds.has(e.id) ? salary : null,
          agreement: e.agreement_type, payrollHours: hourly ? Math.round(month.hours * 100) / 100 : 0,
          basis: hourly ? e.hourly_basis || 'gross' : null, hours: 0, hourlyPay: 0,
        });
      });
      Object.entries(totalsByKey).forEach(([key, totals]) => {
        if (totals.pay <= 0 || paidKeys.has(key)) return;
        const row = byKey.get(key) || {
          key, name: totals.name || '?', picture: null, employeeId: null, salary: null, agreement: null,
          payrollHours: 0, basis: null, hours: 0, hourlyPay: 0,
        };
        row.hours = Math.round(totals.hours * 100) / 100;
        row.hourlyPay = Math.round(totals.pay * 100) / 100;
        byKey.set(key, row);
      });
      setRows(Array.from(byKey.values()).filter((r) => r.salary !== null || r.hourlyPay > 0));
      setAnyoneToPay(
        employees.some((e) => hasPay(e)) || Object.values(totalsByKey).some((totals) => totals.pay > 0),
      );

      // Selections from a previous period aren't meaningful once the
      // underlying pending list changes.
      setSelected(new Set());
      setResults(null);
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodMonth, periodYear]);
  // Pulled down: the month again.
  const pull = usePullRefresh(loadData);

  useFocusEffect(useCallback(() => { loadData(); }, [loadData]));

  const changeMonth = (delta: number) => {
    setSelectedMonth((prev) => new Date(prev.getFullYear(), prev.getMonth() + delta, 1));
  };

  const toggle = (key: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  const handleProcess = async () => {
    const picked = rows.filter((r) => selected.has(r.key));
    if (picked.length === 0) {
      Alert.alert(t('common.error'), t('payRun.pickAtLeastOne'));
      return;
    }
    setProcessing(true);
    try {
      const response = await api.batchPay({
        payroll_entries: picked.filter((r) => r.salary !== null && r.employeeId).map((r) => ({
          employee_id: r.employeeId as string, period_month: periodMonth, period_year: periodYear,
        })),
        schedule_payments: picked.filter((r) => r.hourlyPay > 0).map((r) => ({
          user_id: r.key, period_start: monthStart, period_end: monthEnd,
        })),
      });
      setResults(response.results);
      if (response.results.every((r) => r.success)) Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('payRun.processError'));
    } finally {
      setProcessing(false);
    }
  };

  // People already paid for the month the other way (payroll vs schedule)
  // are paid only after an explicit yes.
  const toConfirm = (results || []).filter((r) => r.needs_confirmation && r.ref);
  const handleConfirmDoublePay = async () => {
    setProcessing(true);
    try {
      const response = await api.batchPay({
        payroll_entries: toConfirm.filter((r) => r.kind === 'payroll').map((r) => ({
          employee_id: r.ref as string, period_month: periodMonth, period_year: periodYear, confirm_double_pay: true,
        })),
        schedule_payments: toConfirm.filter((r) => r.kind === 'schedule').map((r) => ({
          user_id: r.ref as string, period_start: monthStart, period_end: monthEnd, confirm_double_pay: true,
        })),
      });
      const confirmed = new Set(toConfirm.map((r) => `${r.kind}:${r.ref}`));
      setResults((prev) => [
        ...(prev || []).filter((r) => !confirmed.has(`${r.kind}:${r.ref}`)),
        ...response.results,
      ]);
      if (response.results.every((r) => r.success)) Haptics.success();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('payRun.processError'));
    } finally {
      setProcessing(false);
    }
  };

  if (!canManage) return <AccessDenied />;

  const totalSelectedAmount = rows
    .filter((r) => selected.has(r.key))
    .reduce((sum, r) => sum + (r.salary || 0) + r.hourlyPay, 0);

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
            <Text style={styles.title}>{t('payRun.title')}</Text>
            <View style={{ width: 40 }} />
          </View>

          <View style={styles.monthSelector}>
            <TouchableOpacity onPress={() => changeMonth(-1)} style={styles.monthArrow}>
              <Ionicons name="chevron-back" size={22} color={COLORS.primary} />
            </TouchableOpacity>
            <Text style={styles.monthLabel}>{format(selectedMonth, 'LLLL yyyy', { locale: dateLocale })}</Text>
            <TouchableOpacity onPress={() => changeMonth(1)} style={styles.monthArrow}>
              <Ionicons name="chevron-forward" size={22} color={COLORS.primary} />
            </TouchableOpacity>
          </View>

          {loading ? (
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color={COLORS.primary} />
            </View>
          ) : (
            <ScrollView style={styles.content} contentContainerStyle={{ paddingBottom: 32 }} refreshControl={<RefreshControl refreshing={pull.refreshing} onRefresh={pull.onRefresh} />}>
              {results && (
                <View style={styles.resultsCard}>
                  <Text style={styles.resultsTitle}>{t('payRun.resultsTitle')}</Text>
                  {results.map((r, i) => (
                    <View key={i} style={styles.resultRow}>
                      <Ionicons
                        name={r.success ? 'checkmark-circle' : 'close-circle'}
                        size={18}
                        color={r.success ? COLORS.success : COLORS.danger}
                      />
                      <Text style={styles.resultLabel}>{r.label}</Text>
                      {r.success ? (
                        <Text style={styles.resultAmount}>{formatMoney((r.amount || 0))}</Text>
                      ) : (
                        <Text style={styles.resultError}>{r.error}</Text>
                      )}
                    </View>
                  ))}
                  {toConfirm.length > 0 && (
                    <TouchableOpacity style={styles.confirmDoubleButton} onPress={handleConfirmDoublePay} disabled={processing}>
                      <Ionicons name="alert-circle-outline" size={16} color={COLORS.warning} />
                      <Text style={styles.confirmDoubleText}>
                        {t('payRun.payAnywayCount').replace('{count}', String(toConfirm.length))}
                      </Text>
                    </TouchableOpacity>
                  )}
                </View>
              )}

              {rows.length === 0 ? (
                anyoneToPay ? (
                  <View style={styles.emptyContainer}>
                    <Ionicons name="checkmark-done-circle-outline" size={64} color={COLORS.border} />
                    <Text style={styles.emptyText}>{t('payRun.allPaid')}</Text>
                  </View>
                ) : (
                  <View style={styles.emptyContainer}>
                    <Ionicons name="people-outline" size={64} color={COLORS.border} />
                    <Text style={styles.emptyText}>{t('payRun.noOne')}</Text>
                    <Text style={styles.emptyHintText}>{t('payRun.noOneHint')}</Text>
                    <TouchableOpacity style={styles.emptyAddButton} onPress={() => router.push('/payroll')} accessibilityRole="button">
                      <Ionicons name="wallet-outline" size={16} color="white" />
                      <Text style={styles.emptyAddText}>{t('payRun.toPayroll')}</Text>
                    </TouchableOpacity>
                  </View>
                )
              ) : (
                <View style={styles.section}>
                  {rows.map((r) => (
                    <TouchableOpacity key={r.key} style={styles.row} onPress={() => toggle(r.key)}>
                      <Ionicons name={selected.has(r.key) ? 'checkbox' : 'square-outline'} size={22} color={COLORS.primary} />
                      <Avatar uri={r.picture} name={r.name} size={28} />
                      <View style={{ flex: 1, marginLeft: 10 }}>
                        <Text style={styles.rowName}>{r.name}</Text>
                        {r.salary !== null && (
                          <Text style={styles.rowMeta}>
                            {r.agreement === 'hourly'
                              ? `${t('payRun.hourlyPart').replace('{hours}', String(r.payrollHours))} · ${formatMoney(r.salary)} ${r.basis === 'net' ? t('payroll.inHandShort') : t('payroll.grossShort')}`
                              : `${t('payRun.salaryPart')}: ${formatMoney(r.salary)} ${r.agreement === 'net' ? t('payroll.netShort') : t('payroll.grossShort')}`}
                          </Text>
                        )}
                        {r.hourlyPay > 0 && (
                          <Text style={styles.rowMeta}>
                            {t('payRun.hoursPart').replace('{hours}', String(r.hours))} · {formatMoney(r.hourlyPay)}
                          </Text>
                        )}
                      </View>
                    </TouchableOpacity>
                  ))}
                </View>
              )}
            </ScrollView>
          )}

          {selected.size > 0 && (
            <View style={styles.footer}>
              <TouchableOpacity style={[styles.processButton, processing && { opacity: 0.6 }]} onPress={handleProcess} disabled={processing}>
                {processing ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <Text style={styles.processButtonText}>
                    {t('payRun.processSelected').replace('{count}', String(selected.size)).replace('{amount}', formatAmount(totalSelectedAmount))}
                  </Text>
                )}
              </TouchableOpacity>
            </View>
          )}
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
  monthSelector: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 16, paddingVertical: 12 },
  monthArrow: { padding: 6 },
  monthLabel: { fontSize: 16, fontWeight: '600', color: 'white', textTransform: 'capitalize', minWidth: 140, textAlign: 'center' },
  content: { flex: 1, padding: 16 },
  emptyContainer: { alignItems: 'center', paddingVertical: 60 },
  emptyText: { fontSize: 16, color: COLORS.textMuted, marginTop: 16, textAlign: 'center' },
  emptyHintText: { fontSize: 13, color: COLORS.textMuted, marginTop: 6, textAlign: 'center', paddingHorizontal: 24, lineHeight: 19 },
  emptyAddButton: {
    flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 16,
    backgroundColor: COLORS.primary, borderRadius: 12, paddingHorizontal: 18, paddingVertical: 11,
  },
  emptyAddText: { color: 'white', fontSize: 14, fontWeight: '700' },
  section: { marginBottom: 20 },
  sectionTitle: { fontSize: 14, fontWeight: '700', color: COLORS.primaryLight, marginBottom: 10 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 12,
    marginBottom: 8,
    gap: 4,
  },
  rowName: { fontSize: 14, fontWeight: '600', color: 'white' },
  rowMeta: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  confirmDoubleButton: {
    flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start',
    marginTop: 10, paddingVertical: 8, paddingHorizontal: 12, borderRadius: 10,
    borderWidth: 1, borderColor: COLORS.warning,
  },
  confirmDoubleText: { color: COLORS.warning, fontSize: 13, fontWeight: '600' },
  resultsCard: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14, marginBottom: 16 },
  resultsTitle: { fontSize: 14, fontWeight: '700', color: 'white', marginBottom: 10 },
  resultRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 8 },
  resultLabel: { flex: 1, fontSize: 13, color: 'white' },
  resultAmount: { fontSize: 13, color: COLORS.success, fontWeight: '600' },
  resultError: { fontSize: 12, color: COLORS.danger, flexShrink: 1, textAlign: 'right' },
  footer: { padding: 16, borderTopWidth: 1, borderTopColor: COLORS.surface },
  processButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: 'center',
  },
  processButtonText: { color: 'white', fontWeight: 'bold', fontSize: 15 },
});
