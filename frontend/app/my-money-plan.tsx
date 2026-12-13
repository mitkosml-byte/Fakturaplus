// „Моите пари“ → the person's plan: their income and pay day (or the work's),
// the envelopes' monthly limits, the yearly costs and the goals.
import React, { useCallback, useState } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  ActivityIndicator,
  TextInput,
  Switch,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { usePullRefresh } from '../src/hooks/usePullRefresh';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect, useRouter } from 'expo-router';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { ScreenEnter } from '../src/components';
import { api } from '../src/services/api';
import type { MyMoneyEnvelopeKind, MyMoneyGoal, MyMoneyView } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatMoney, readAmount } from '../src/utils/money';
import { myMoneyPin } from '../src/utils/myMoneyPin';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';

type EnvelopeRow = { key: string; name: string | null; kind: MyMoneyEnvelopeKind; limit: string };
type YearlyRow = { key: string; name: string | null; amount: string; month: string; own: boolean };
type GoalRow = { id: string | null; kind: MyMoneyGoal['kind']; name: string; target: string; monthly: string };

function text(value: number | null | undefined): string {
  return value ? String(value).replace('.', ',') : '';
}

function amount(value: string): number {
  const read = readAmount(value);
  return Number.isFinite(read) && read > 0 ? Math.round(read * 100) / 100 : 0;
}

// A key for the person's own envelope or yearly cost (letters, digits, dashes).
function ownKey(): string {
  return `own-${Math.random().toString(36).slice(2, 10)}`;
}

export default function MyMoneyPlanScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const [view, setView] = useState<MyMoneyView | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [income, setIncome] = useState('');
  const [payDay, setPayDay] = useState('');
  const [envelopes, setEnvelopes] = useState<EnvelopeRow[]>([]);
  const [yearly, setYearly] = useState<YearlyRow[]>([]);
  const [goals, setGoals] = useState<GoalRow[]>([]);
  const [newEnvelope, setNewEnvelope] = useState('');
  const [newEnvelopeBills, setNewEnvelopeBills] = useState(false);
  const [newYearly, setNewYearly] = useState('');
  const [newGoal, setNewGoal] = useState('');

  const load = useCallback(async () => {
    try {
      const data = await api.getMyMoney(myMoneyPin.get());
      setView(data);
      const plan = data.plan;
      setIncome(text(plan.income));
      setPayDay(plan.pay_day ? String(plan.pay_day) : '');
      setEnvelopes(plan.envelopes.map((e) => ({ key: e.key, name: e.name ?? null, kind: e.kind, limit: text(e.limit) })));
      const saved = new Map(plan.yearly.map((y) => [y.key, y]));
      const known = new Set(data.yearly_keys.map((k) => k.key));
      setYearly([
        ...data.yearly_keys.map(({ key, month }) => {
          const item = saved.get(key);
          return { key, name: null, amount: text(item?.amount), month: item?.month ? String(item.month) : month ? String(month) : '', own: false };
        }),
        ...plan.yearly.filter((y) => !known.has(y.key)).map((y) => ({
          key: y.key, name: y.name ?? '', amount: text(y.amount), month: y.month ? String(y.month) : '', own: true,
        })),
      ]);
      setGoals(plan.goals.map((g) => ({ id: g.id, kind: g.kind, name: g.name ?? '', target: text(g.target), monthly: text(g.monthly) })));
    } catch (error) {
      // Past the PIN (or anything else): the main screen asks again.
      Alert.alert(t('common.error'), (error as Error).message);
      router.back();
    } finally {
      setLoading(false);
    }
  }, [router, t]);
  // Pulled down: the plan again.
  const pull = usePullRefresh(load);

  useFocusEffect(useCallback(() => { load(); }, [load]));

  const save = async () => {
    const day = parseInt(payDay, 10);
    setSaving(true);
    try {
      await api.saveMyMoneyPlan({
        income: income.trim() ? amount(income) : null,
        pay_day: day >= 1 && day <= 31 ? day : null,
        envelopes: envelopes.map((e) => ({ key: e.key, name: e.name, kind: e.kind, limit: amount(e.limit) })),
        yearly: yearly
          .filter((y) => amount(y.amount) > 0)
          .map((y) => {
            const month = parseInt(y.month, 10);
            return { key: y.key, name: y.own ? y.name : null, amount: amount(y.amount), month: month >= 1 && month <= 12 ? month : null };
          }),
        goals: goals
          .filter((g) => g.kind === 'cushion' || g.name.trim())
          .map((g) => ({
            ...(g.id ? { id: g.id } : {}),
            kind: g.kind, name: g.kind === 'own' ? g.name.trim() : null, target: amount(g.target), monthly: amount(g.monthly),
          })),
      }, myMoneyPin.get());
      Toast.success(t('myMoney.planSaved'));
      router.back();
    } catch (error) {
      Alert.alert(t('common.error'), (error as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const envelopeName = (row: EnvelopeRow) => row.name || t(`myMoney.env.${row.key}`);
  const workIncome = view ? (view.work.pay?.net ?? view.work.shifts?.estimated_pay ?? null) : null;

  return (
    <ScreenEnter>
      <View style={styles.screen}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.iconButton} accessibilityLabel={t('common.back')}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title}>{t('myMoney.plan')}</Text>
            <View style={{ width: 40 }} />
          </View>
          {loading || !view ? (
            <ActivityIndicator size="large" color={COLORS.primary} style={{ marginTop: 40 }} />
          ) : (
            <ScrollView style={styles.content} contentContainerStyle={{ paddingBottom: 48 }} keyboardShouldPersistTaps="handled" refreshControl={<RefreshControl refreshing={pull.refreshing} onRefresh={pull.onRefresh} />}>
              <View style={styles.card}>
                <Text style={styles.label}>{t('myMoney.planIncome')}</Text>
                <TextInput
                  value={income}
                  onChangeText={setIncome}
                  keyboardType="decimal-pad"
                  style={styles.input}
                  placeholder={workIncome ? t('myMoney.planIncomeWork').replace('{amount}', formatMoney(workIncome)) : ''}
                  placeholderTextColor={COLORS.textMuted}
                  accessibilityLabel={t('myMoney.planIncome')}
                />
                <Text style={styles.label}>{t('myMoney.planPayDay')}</Text>
                <TextInput
                  value={payDay}
                  onChangeText={(value) => setPayDay(value.replace(/\D/g, '').slice(0, 2))}
                  keyboardType="number-pad"
                  style={styles.input}
                  placeholder={view.work.pay_day ? t('myMoney.planPayDayWork').replace('{day}', String(view.work.pay_day)) : ''}
                  placeholderTextColor={COLORS.textMuted}
                  accessibilityLabel={t('myMoney.planPayDay')}
                />
              </View>

              <View style={styles.card}>
                <Text style={styles.sectionTitle}>{t('myMoney.planEnvelopes')}</Text>
                {envelopes.map((row, index) => (
                  <View key={row.key} style={styles.row}>
                    <Text style={styles.rowName}>{envelopeName(row)}</Text>
                    <TextInput
                      value={row.limit}
                      onChangeText={(value) => setEnvelopes((all) => all.map((e, i) => (i === index ? { ...e, limit: value } : e)))}
                      keyboardType="decimal-pad"
                      style={[styles.input, styles.amountField]}
                      placeholder="0"
                      placeholderTextColor={COLORS.textMuted}
                      accessibilityLabel={`${t('myMoney.planEnvelopes')}: ${envelopeName(row)}`}
                    />
                    {row.name ? (
                      <TouchableOpacity onPress={() => setEnvelopes((all) => all.filter((_, i) => i !== index))} accessibilityLabel={`${t('myMoney.remove')}: ${envelopeName(row)}`}>
                        <Ionicons name="close" size={18} color={COLORS.textMuted} />
                      </TouchableOpacity>
                    ) : <View style={{ width: 18 }} />}
                  </View>
                ))}
                <Text style={styles.muted}>{t('myMoney.billsNote')}</Text>
                <View style={styles.addBox}>
                  <TextInput
                    value={newEnvelope}
                    onChangeText={setNewEnvelope}
                    style={styles.input}
                    placeholder={t('myMoney.envelopeName')}
                    placeholderTextColor={COLORS.textMuted}
                    maxLength={40}
                    accessibilityLabel={t('myMoney.envelopeName')}
                  />
                  <View style={styles.switchRow}>
                    <Text style={styles.muted}>{t('myMoney.envelopeBills')}</Text>
                    <Switch value={newEnvelopeBills} onValueChange={setNewEnvelopeBills} />
                  </View>
                  <TouchableOpacity
                    style={styles.secondaryButton}
                    onPress={() => {
                      const name = newEnvelope.trim();
                      if (!name) return;
                      setEnvelopes((all) => [...all, { key: ownKey(), name, kind: newEnvelopeBills ? 'bills' : 'daily', limit: '' }]);
                      setNewEnvelope('');
                      setNewEnvelopeBills(false);
                    }}
                    accessibilityRole="button"
                  >
                    <Text style={styles.secondaryButtonText}>+ {t('myMoney.addEnvelope')}</Text>
                  </TouchableOpacity>
                </View>
              </View>

              <View style={styles.card}>
                <Text style={styles.sectionTitle}>{t('myMoney.yearly')}</Text>
                <Text style={styles.muted}>{t('myMoney.yearlyEmpty')}</Text>
                {yearly.map((row, index) => {
                  const name = row.own ? row.name || '' : t(`myMoney.year.${row.key}`);
                  return (
                    <View key={row.key} style={styles.row}>
                      <Text style={styles.rowName}>{name}</Text>
                      <TextInput
                        value={row.amount}
                        onChangeText={(value) => setYearly((all) => all.map((y, i) => (i === index ? { ...y, amount: value } : y)))}
                        keyboardType="decimal-pad"
                        style={[styles.input, styles.amountField]}
                        placeholder="€"
                        placeholderTextColor={COLORS.textMuted}
                        accessibilityLabel={`${t('myMoney.yearAmount')}: ${name}`}
                      />
                      <TextInput
                        value={row.month}
                        onChangeText={(value) => setYearly((all) => all.map((y, i) => (i === index ? { ...y, month: value.replace(/\D/g, '').slice(0, 2) } : y)))}
                        keyboardType="number-pad"
                        style={[styles.input, styles.monthField]}
                        placeholder={t('myMoney.yearMonth')}
                        placeholderTextColor={COLORS.textMuted}
                        accessibilityLabel={`${t('myMoney.yearMonth')}: ${name}`}
                      />
                    </View>
                  );
                })}
                <View style={styles.addBox}>
                  <TextInput
                    value={newYearly}
                    onChangeText={setNewYearly}
                    style={styles.input}
                    placeholder={t('myMoney.yearlyName')}
                    placeholderTextColor={COLORS.textMuted}
                    maxLength={60}
                    accessibilityLabel={t('myMoney.yearlyName')}
                  />
                  <TouchableOpacity
                    style={styles.secondaryButton}
                    onPress={() => {
                      const name = newYearly.trim();
                      if (!name) return;
                      setYearly((all) => [...all, { key: ownKey(), name, amount: '', month: '', own: true }]);
                      setNewYearly('');
                    }}
                    accessibilityRole="button"
                  >
                    <Text style={styles.secondaryButtonText}>+ {t('myMoney.addYearly')}</Text>
                  </TouchableOpacity>
                </View>
              </View>

              <View style={styles.card}>
                <Text style={styles.sectionTitle}>{t('myMoney.goals')}</Text>
                {goals.map((row, index) => (
                  <View key={row.id ?? `new-${index}`} style={styles.goal}>
                    <View style={styles.row}>
                      <Text style={styles.rowName}>{row.kind === 'cushion' ? t('myMoney.cushion') : row.name}</Text>
                      {row.kind === 'own' && (
                        <TouchableOpacity onPress={() => setGoals((all) => all.filter((_, i) => i !== index))} accessibilityLabel={`${t('myMoney.remove')}: ${row.name}`}>
                          <Ionicons name="close" size={18} color={COLORS.textMuted} />
                        </TouchableOpacity>
                      )}
                    </View>
                    {row.kind === 'cushion' && view.cushion_steps[0] > 0 && (
                      <Text style={styles.muted}>
                        {t('myMoney.cushionSteps')
                          .replace('{one}', formatMoney(view.cushion_steps[0], 0))
                          .replace('{three}', formatMoney(view.cushion_steps[1], 0))}
                      </Text>
                    )}
                    <View style={styles.row}>
                      <TextInput
                        value={row.target}
                        onChangeText={(value) => setGoals((all) => all.map((g, i) => (i === index ? { ...g, target: value } : g)))}
                        keyboardType="decimal-pad"
                        style={[styles.input, { flex: 1 }]}
                        placeholder={t('myMoney.goalTarget')}
                        placeholderTextColor={COLORS.textMuted}
                        accessibilityLabel={`${t('myMoney.goalTarget')}: ${row.kind === 'cushion' ? t('myMoney.cushion') : row.name}`}
                      />
                      <TextInput
                        value={row.monthly}
                        onChangeText={(value) => setGoals((all) => all.map((g, i) => (i === index ? { ...g, monthly: value } : g)))}
                        keyboardType="decimal-pad"
                        style={[styles.input, { flex: 1 }]}
                        placeholder={t('myMoney.goalMonthlyLabel')}
                        placeholderTextColor={COLORS.textMuted}
                        accessibilityLabel={`${t('myMoney.goalMonthlyLabel')}: ${row.kind === 'cushion' ? t('myMoney.cushion') : row.name}`}
                      />
                    </View>
                  </View>
                ))}
                <View style={styles.addBox}>
                  <TextInput
                    value={newGoal}
                    onChangeText={setNewGoal}
                    style={styles.input}
                    placeholder={t('myMoney.goalName')}
                    placeholderTextColor={COLORS.textMuted}
                    maxLength={60}
                    accessibilityLabel={t('myMoney.goalName')}
                  />
                  <TouchableOpacity
                    style={styles.secondaryButton}
                    onPress={() => {
                      const name = newGoal.trim();
                      if (!name) return;
                      setGoals((all) => [...all, { id: null, kind: 'own', name, target: '', monthly: '' }]);
                      setNewGoal('');
                    }}
                    accessibilityRole="button"
                  >
                    <Text style={styles.secondaryButtonText}>+ {t('myMoney.addGoal')}</Text>
                  </TouchableOpacity>
                </View>
              </View>

              <TouchableOpacity style={styles.primaryButton} onPress={save} disabled={saving} accessibilityRole="button">
                {saving ? <ActivityIndicator color="white" /> : <Text style={styles.primaryButtonText}>{t('myMoney.save')}</Text>}
              </TouchableOpacity>
            </ScrollView>
          )}
        </SafeAreaView>
      </View>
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
  card: {
    backgroundColor: withAlpha(COLORS.surface, 0.92),
    borderRadius: 16,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    marginBottom: 12,
    gap: 8,
  },
  sectionTitle: { color: 'white', fontSize: 15, fontWeight: '800' },
  label: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '700' },
  muted: { color: COLORS.textSecondary, fontSize: 12, lineHeight: 17, flexShrink: 1 },
  input: {
    backgroundColor: withAlpha(COLORS.background, 0.8),
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    color: 'white',
    fontSize: 15,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  rowName: { color: 'white', fontSize: 14, fontWeight: '600', flex: 1, minWidth: 0 },
  amountField: { width: 96, textAlign: 'right' },
  monthField: { width: 72, textAlign: 'center' },
  goal: { gap: 6, paddingVertical: 4 },
  addBox: { gap: 8, marginTop: 4 },
  switchRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  primaryButton: { backgroundColor: COLORS.primary, borderRadius: 12, paddingVertical: 13, alignItems: 'center', marginTop: 4 },
  primaryButtonText: { color: 'white', fontSize: 15, fontWeight: '800' },
  secondaryButton: { borderRadius: 12, borderWidth: 1, borderColor: COLORS.primaryLight, paddingVertical: 9, alignItems: 'center' },
  secondaryButtonText: { color: COLORS.primaryLight, fontSize: 14, fontWeight: '700' },
});
