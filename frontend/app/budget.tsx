import React, { useState, useEffect, useCallback } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  TextInput,
  Modal,
  ActivityIndicator,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, PressableScale, CountUp, Skeleton, SkeletonRow, AnimatedEmptyIcon } from '../src/components';
import ExcelImportModal from '../src/components/ExcelImportModal';
import { RecurringExpensesSection } from '../src/components/RecurringExpensesSection';
import type { RecurringOverview } from '../src/types';
import { COLORS } from '../src/theme/colors';
import { toApiMonth } from '../src/utils/periodRange';
import { format } from 'date-fns/format';
import { parseISO } from 'date-fns/parseISO';
import { formatAmount, formatMoney, readAmount } from '../src/utils/money';

export default function BudgetScreen() {
  const { t, dateLocale } = useTranslation();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const [budgetStatus, setBudgetStatus] = useState<any>(null);
  const [recurring, setRecurring] = useState<RecurringOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [showBudgetModal, setShowBudgetModal] = useState(false);
  const [importModalVisible, setImportModalVisible] = useState(false);
  const [savingBudget, setSavingBudget] = useState(false);

  // Budget form
  const [budgetLimit, setBudgetLimit] = useState('');
  const [alertThreshold, setAlertThreshold] = useState('80');


  const loadData = useCallback(async () => {
    try {
      const [status, recurringOverview] = await Promise.all([
        api.getBudgetStatus(),
        api.getRecurringExpenses()
      ]);
      setBudgetStatus(status);
      setRecurring(recurringOverview);
    } catch (error) {
      console.error('Error loading budget data:', error);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const onRefresh = async () => {
    setRefreshing(true);
    await loadData();
    setRefreshing(false);
  };

  // Pre-fills the form with the current month's already-saved budget (if
  // any) before opening it, so adjusting just the alert threshold - or
  // anything else - doesn't require re-typing the limit from memory, and
  // doesn't risk overwriting it with a blank/wrong value.
  const openBudgetModal = () => {
    if (budgetStatus?.has_budget) {
      setBudgetLimit(budgetStatus.expense_limit.toString());
      setAlertThreshold(budgetStatus.alert_threshold.toString());
    } else {
      setBudgetLimit('');
      setAlertThreshold('80');
    }
    setShowBudgetModal(true);
  };

  const saveBudget = async () => {
    if (!(readAmount(budgetLimit) > 0)) {
      Alert.alert(t('common.error'), t('budget.invalidAmount'));
      return;
    }

    setSavingBudget(true);
    try {
      const currentMonth = toApiMonth(new Date());
      await api.createBudget({
        month: currentMonth,
        expense_limit: readAmount(budgetLimit),
        alert_threshold: readAmount(alertThreshold)
      });
      Haptics.success();
      Toast.success(t('budget.saved'));
      setShowBudgetModal(false);
      loadData();
    } catch (error) {
      Alert.alert(t('common.error'), t('budget.saveError'));
    } finally {
      setSavingBudget(false);
    }
  };

  const getProgressColor = (percent: number) => {
    if (percent >= 100) return COLORS.danger;
    if (percent >= 80) return COLORS.warning;
    return COLORS.success;
  };

  if (!hasPermission('manage_budget')) {
    return <AccessDenied />;
  }

  if (loading) {
    // Mirrors the real header + budget-card + recurring-expenses shape
    // below, so the screen doesn't jump layout once data arrives - just a
    // centered "Loading..." text used to tell the user nothing about what
    // was coming.
    return (
      <View style={styles.container}>
        <SafeAreaView style={styles.safeArea} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>{t('budget.title')}</Text>
            <View style={styles.backButton} />
          </View>
          <View style={styles.content}>
            <Skeleton width="50%" height={14} style={{ marginBottom: 16 }} />
            <Skeleton height={140} borderRadius={16} style={{ marginBottom: 24 }} />
            <Skeleton width="60%" height={14} style={{ marginBottom: 12 }} />
            <SkeletonRow />
            <SkeletonRow />
            <SkeletonRow />
          </View>
        </SafeAreaView>
      </View>
    );
  }

  return (
    <ScreenEnter>
    <View style={styles.container}>
      <SafeAreaView style={styles.safeArea} edges={['top']}>
        {/* Header */}
        <View style={styles.header}>
          <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
            <Ionicons name="arrow-back" size={24} color="white" />
          </TouchableOpacity>
          <Text style={styles.headerTitle}>{t('budget.title')}</Text>
          <TouchableOpacity onPress={() => setImportModalVisible(true)} style={styles.backButton} accessibilityLabel={t('import.button')}>
            <Ionicons name="cloud-upload-outline" size={22} color="white" />
          </TouchableOpacity>
        </View>

        <ScrollView
          style={styles.content}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.primary} />}
        >
          {/* Current Month Budget */}
          <View style={styles.section}>
            <View style={styles.sectionHeader}>
              <Ionicons name="wallet" size={24} color={COLORS.primary} />
              <Text style={styles.sectionTitle}>{t('budget.monthlyBudget')}</Text>
            </View>

            {budgetStatus?.has_budget ? (
              <View style={styles.budgetCard}>
                <View style={styles.budgetHeader}>
                  <Text style={styles.budgetMonth}>
                    {new Date().toLocaleDateString('bg-BG', { month: 'long', year: 'numeric' })}
                  </Text>
                  <TouchableOpacity onPress={openBudgetModal}>
                    <Ionicons name="settings-outline" size={20} color={COLORS.textMuted} />
                  </TouchableOpacity>
                </View>
                
                <View style={styles.progressContainer}>
                  <View style={styles.progressBar}>
                    <View 
                      style={[
                        styles.progressFill, 
                        { 
                          width: `${Math.min(budgetStatus.percent_used, 100)}%`,
                          backgroundColor: getProgressColor(budgetStatus.percent_used)
                        }
                      ]} 
                    />
                  </View>
                  <Text style={[styles.percentText, { color: getProgressColor(budgetStatus.percent_used) }]}>
                    {budgetStatus.percent_used.toFixed(0)}%
                  </Text>
                </View>
                
                <View style={styles.budgetStats}>
                  <View style={styles.budgetStat}>
                    <Text style={styles.budgetStatLabel}>{t('budget.spent')}</Text>
                    <CountUp
                      value={budgetStatus.total_spent}
                      formatter={(n) => `${formatMoney(n)}`}
                      style={[styles.budgetStatValue, { color: COLORS.danger }]}
                    />
                  </View>
                  <View style={styles.budgetStat}>
                    <Text style={styles.budgetStatLabel}>{t('budget.remaining')}</Text>
                    <CountUp
                      value={budgetStatus.remaining}
                      formatter={(n) => `${formatMoney(n)}`}
                      style={[styles.budgetStatValue, { color: COLORS.success }]}
                    />
                  </View>
                  <View style={styles.budgetStat}>
                    <Text style={styles.budgetStatLabel}>{t('budget.limit')}</Text>
                    <CountUp
                      value={budgetStatus.expense_limit}
                      formatter={(n) => `${formatMoney(n)}`}
                      style={styles.budgetStatValue}
                    />
                  </View>
                </View>
                
                {budgetStatus.is_running && budgetStatus.expected_month_end != null && (
                  <View style={styles.projectionRow}>
                    <Ionicons name="trending-up-outline" size={16} color={COLORS.textMuted} />
                    <Text style={styles.projectionText}>
                      {t('budget.soFarNote').replace('{date}', format(parseISO(budgetStatus.counted_through), 'd MMM', { locale: dateLocale }))}
                      {' '}
                      <Text style={{ color: (budgetStatus.expected_percent ?? 0) >= 100 ? COLORS.danger : COLORS.textSecondary, fontWeight: '600' }}>
                        {t('budget.expectedMonthEnd').replace('{amount}', formatAmount(budgetStatus.expected_month_end))}
                        {budgetStatus.expected_percent != null ? ` (${budgetStatus.expected_percent.toFixed(0)}%)` : ''}
                      </Text>
                    </Text>
                  </View>
                )}

                {budgetStatus.is_exceeded && (
                  <View style={styles.alertBanner}>
                    <Ionicons name="warning" size={20} color={COLORS.danger} />
                    <Text style={styles.alertText}>{t('budget.exceeded')}</Text>
                  </View>
                )}
                
                {budgetStatus.is_alert && !budgetStatus.is_exceeded && (
                  <View style={[styles.alertBanner, { backgroundColor: '#F59E0B20' }]}>
                    <Ionicons name="alert-circle" size={20} color={COLORS.warning} />
                    <Text style={[styles.alertText, { color: COLORS.warning }]}>{t('budget.nearLimit')}</Text>
                  </View>
                )}
              </View>
            ) : (
              <TouchableOpacity style={styles.noBudgetCard} onPress={openBudgetModal}>
                <AnimatedEmptyIcon name="add-circle-outline" size={48} />
                <Text style={styles.noBudgetText}>{t('budget.noBudget')}</Text>
                <Text style={styles.noBudgetHint}>{t('budget.tapToCreate')}</Text>
              </TouchableOpacity>
            )}
          </View>

          {/* Recurring Expenses */}
          <RecurringExpensesSection overview={recurring} onChanged={loadData} />

          <View style={{ height: 40 }} />
        </ScrollView>
      </SafeAreaView>

      {/* Budget Modal */}
      <Modal visible={showBudgetModal} transparent animationType="fade">
        <View style={styles.modalOverlay}>
          <View style={styles.modalContent}>
            <Text style={styles.modalTitle}>{t('budget.setBudget')}</Text>
            
            <Text style={styles.inputLabel}>{t('budget.monthlyLimit')}</Text>
            <TextInput
              style={styles.input}
              value={budgetLimit}
              onChangeText={setBudgetLimit}
              keyboardType="decimal-pad"
              placeholder="0.00"
              placeholderTextColor={COLORS.textMuted}
            />
            
            <Text style={styles.inputLabel}>{t('budget.alertAt')}</Text>
            <TextInput
              style={styles.input}
              value={alertThreshold}
              onChangeText={setAlertThreshold}
              keyboardType="number-pad"
              placeholder="80"
              placeholderTextColor={COLORS.textMuted}
            />
            
            <View style={styles.modalButtons}>
              <TouchableOpacity 
                style={styles.modalCancelBtn}
                onPress={() => setShowBudgetModal(false)}
              >
                <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
              <PressableScale style={styles.modalSaveBtn} onPress={saveBudget} disabled={savingBudget}>
                {savingBudget ? <ActivityIndicator color="white" /> : <Text style={styles.modalSaveText}>{t('common.save')}</Text>}
              </PressableScale>
            </View>
          </View>
        </View>
      </Modal>

      <ExcelImportModal
        visible={importModalVisible}
        onClose={() => setImportModalVisible(false)}
        entity="budget"
        title={t('import.button')}
        fields={[
          { key: 'month', label: t('budget.month') },
          { key: 'expense_limit', label: t('budget.limit'), format: (v) => `${formatMoney(Number(v))}` },
        ]}
        onImported={loadData}
      />
    </View>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  safeArea: {
    flex: 1,
  },
  loadingContainer: {
    flex: 1,
    backgroundColor: COLORS.background,
    justifyContent: 'center',
    alignItems: 'center',
  },
  loadingText: {
    color: COLORS.textMuted,
    fontSize: 16,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    backgroundColor: COLORS.surface,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: 'white',
  },
  content: {
    flex: 1,
    padding: 16,
  },
  section: {
    marginBottom: 24,
  },
  sectionHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    marginBottom: 16,
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: 'white',
    flex: 1,
  },
  addButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 20,
    padding: 6,
  },
  budgetCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
  },
  budgetHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 16,
  },
  budgetMonth: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
    textTransform: 'capitalize',
  },
  progressContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    marginBottom: 20,
  },
  progressBar: {
    flex: 1,
    height: 12,
    backgroundColor: COLORS.background,
    borderRadius: 6,
    overflow: 'hidden',
  },
  progressFill: {
    height: '100%',
    borderRadius: 6,
  },
  percentText: {
    fontSize: 16,
    fontWeight: 'bold',
    width: 50,
    textAlign: 'right',
  },
  budgetStats: {
    flexDirection: 'row',
    justifyContent: 'space-between',
  },
  budgetStat: {
    alignItems: 'center',
  },
  budgetStatLabel: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginBottom: 4,
  },
  budgetStatValue: {
    fontSize: 16,
    fontWeight: 'bold',
    color: 'white',
  },
  projectionRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 6,
    marginTop: 12,
  },
  projectionText: {
    flex: 1,
    fontSize: 12,
    color: COLORS.textMuted,
    lineHeight: 18,
  },
  alertBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: '#EF444420',
    padding: 12,
    borderRadius: 8,
    marginTop: 16,
  },
  alertText: {
    color: COLORS.danger,
    fontSize: 14,
    fontWeight: '500',
  },
  noBudgetCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 40,
    alignItems: 'center',
    borderWidth: 2,
    borderColor: COLORS.border,
    borderStyle: 'dashed',
  },
  noBudgetText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
    marginTop: 12,
  },
  noBudgetHint: {
    color: COLORS.textMuted,
    fontSize: 14,
    marginTop: 4,
  },
  modalOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.7)',
    justifyContent: 'center',
    alignItems: 'center',
  },
  modalContent: {
    backgroundColor: COLORS.surface,
    borderRadius: 20,
    padding: 24,
    width: '85%',
    maxWidth: 340,
  },
  modalTitle: {
    fontSize: 20,
    fontWeight: 'bold',
    color: 'white',
    textAlign: 'center',
    marginBottom: 20,
  },
  inputLabel: {
    color: COLORS.textSecondary,
    fontSize: 14,
    marginBottom: 8,
  },
  input: {
    backgroundColor: COLORS.background,
    borderRadius: 10,
    padding: 14,
    color: 'white',
    fontSize: 16,
    marginBottom: 16,
  },
  modalButtons: {
    flexDirection: 'row',
    gap: 12,
    marginTop: 8,
  },
  modalCancelBtn: {
    flex: 1,
    padding: 14,
    borderRadius: 10,
    backgroundColor: COLORS.border,
    alignItems: 'center',
  },
  modalCancelText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '500',
  },
  modalSaveBtn: {
    flex: 1,
    padding: 14,
    borderRadius: 10,
    backgroundColor: COLORS.primary,
    alignItems: 'center',
  },
  modalSaveText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
  },
});
