import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  TextInput,
  Modal,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import * as ImagePicker from 'expo-image-picker';
import { Alert } from '../src/utils/alert';
import { api } from '../src/services/api';
import { Employee, HourlyBasis, PayrollAgreementType, PayrollRates, PayrollBreakdown, PayrollEntry } from '../src/types';
import { format } from 'date-fns/format';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, LocationPicker } from '../src/components';
import ExcelImportModal from '../src/components/ExcelImportModal';
import PayrollPdfImportModal from '../src/components/PayrollPdfImportModal';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, parseAmount, readAmount } from '../src/utils/money';
import { hasPay, payLine } from '../src/utils/pay';
import { hoursNumber, readHours } from '../src/utils/clock';

// Hours as typed: "32", "7,5".
// Exactly: 5 h 10 min is "5:10", not a rounded 5,17.
const hoursText = hoursNumber;

const emptyEmployeeForm = () => ({
  name: '',
  position: '',
  base_salary: '',
  agreement_type: 'gross' as PayrollAgreementType,
  // By the hour: the rate on the card, gross or in hand.
  hourly_rate: '',
  hourly_basis: 'gross' as HourlyBasis,
  food_vouchers: '',
  additional_insurance: '',
  // Where they work (Н11): their payroll goes to that location.
  location_id: null as string | null,
});

export default function PayrollScreen() {
  const { t, dateLocale } = useTranslation();
  const { hasPermission } = useAuth();
  const router = useRouter();
  // From Екип: ?person=<id> opens that person's pay to set it.
  const params = useLocalSearchParams<{ person?: string }>();
  const openedFromLink = useRef(false);

  const [employees, setEmployees] = useState<Employee[]>([]);
  const [entries, setEntries] = useState<PayrollEntry[]>([]);
  const [rates, setRates] = useState<PayrollRates | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [selectedMonth, setSelectedMonth] = useState(new Date(new Date().getFullYear(), new Date().getMonth(), 1));

  const [employeeModalVisible, setEmployeeModalVisible] = useState(false);
  const [importModalVisible, setImportModalVisible] = useState(false);
  const [pdfImportModalVisible, setPdfImportModalVisible] = useState(false);
  const [editingEmployee, setEditingEmployee] = useState<Employee | null>(null);
  const [employeeForm, setEmployeeForm] = useState(emptyEmployeeForm());

  const [payrollModalVisible, setPayrollModalVisible] = useState(false);
  const [payrollEmployee, setPayrollEmployee] = useState<Employee | null>(null);
  const [overrideAmount, setOverrideAmount] = useState('');
  // By the hour: the month's hours - the schedule's until changed by hand.
  const [overrideHours, setOverrideHours] = useState('');
  const [hoursTouched, setHoursTouched] = useState(false);
  const [bonusAmount, setBonusAmount] = useState('0');
  const [payrollNotes, setPayrollNotes] = useState('');
  const [payrollImage, setPayrollImage] = useState<string | null>(null);
  const [preview, setPreview] = useState<PayrollBreakdown | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [ratesModalVisible, setRatesModalVisible] = useState(false);
  const [ratesForm, setRatesForm] = useState({
    employee_rate_percent: '',
    employer_rate_percent: '',
    income_tax_percent: '',
    min_insurance_income: '',
    max_insurance_income: '',
  });
  // From which month the rates apply ("YYYY-MM"): a payroll of an earlier
  // month keeps the rates of its own time.
  const [ratesFrom, setRatesFrom] = useState('');

  const periodMonth = selectedMonth.getMonth() + 1;
  const periodYear = selectedMonth.getFullYear();

  const loadData = useCallback(async () => {
    try {
      const [employeesData, entriesData, ratesData] = await Promise.all([
        api.getEmployees(),
        api.getPayrollEntries({ month: periodMonth, year: periodYear }),
        api.getPayrollRates(),
      ]);
      setEmployees(employeesData);
      setEntries(entriesData);
      setRates(ratesData);
    } catch (error) {
      console.error('Error loading payroll data:', error);
    } finally {
      setLoading(false);
    }
  }, [periodMonth, periodYear]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const onRefresh = async () => {
    setRefreshing(true);
    await loadData();
    setRefreshing(false);
  };

  const changeMonth = (delta: number) => {
    setSelectedMonth((prev) => new Date(prev.getFullYear(), prev.getMonth() + delta, 1));
  };

  const entryForEmployee = (employeeId: string) => entries.find((e) => e.employee_id === employeeId);
  // Matches the backend's own get_payroll_cost_for_period filter - an
  // entry switched off here must disappear from this total too, or the
  // screen would show a number that contradicts what actually counts
  // toward business expenses elsewhere in the app.
  const totalCostThisMonth = entries
    .filter((e) => e.counted_in_expenses !== false)
    .reduce((sum, e) => sum + e.total_employer_cost, 0);

  // ---- Employee CRUD ----
  const openEditEmployee = (emp: Employee) => {
    setEditingEmployee(emp);
    setEmployeeForm({
      name: emp.name,
      position: emp.position || '',
      base_salary: emp.base_salary ? String(emp.base_salary) : '',
      agreement_type: emp.agreement_type,
      hourly_rate: emp.hourly_rate ? String(emp.hourly_rate) : '',
      hourly_basis: emp.hourly_basis || 'gross',
      food_vouchers: emp.food_vouchers ? String(emp.food_vouchers) : '',
      additional_insurance: emp.additional_insurance ? String(emp.additional_insurance) : '',
      location_id: emp.location_id || null,
    });
    setEmployeeModalVisible(true);
  };

  useEffect(() => {
    if (loading || openedFromLink.current || !params.person) return;
    const person = employees.find((e) => e.id === params.person);
    if (person) {
      openedFromLink.current = true;
      openEditEmployee(person);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, params.person]);

  // Payroll is the team's pay: who has a salary or a rate per hour here,
  // and who of the team has none yet - one tap gives them one. People are
  // added in Екип only.
  const salaried = employees.filter((e) => hasPay(e));
  const withoutSalary = employees.filter((e) => e.active && !hasPay(e));

  const saveEmployee = async () => {
    const hourly = employeeForm.agreement_type === 'hourly';
    const amount = parseAmount(hourly ? employeeForm.hourly_rate : employeeForm.base_salary);
    if (!employeeForm.name.trim() || !(amount > 0)) {
      Alert.alert(t('common.error'), t('msg.fillRequired'));
      return;
    }
    const payload = {
      name: employeeForm.name.trim(),
      position: employeeForm.position.trim() || undefined,
      agreement_type: employeeForm.agreement_type,
      // By the hour: the rate on the card (the server keeps no salary then).
      ...(hourly ? { hourly_rate: amount, hourly_basis: employeeForm.hourly_basis } : { base_salary: amount }),
      food_vouchers: parseAmount(employeeForm.food_vouchers),
      additional_insurance: parseAmount(employeeForm.additional_insurance),
    };
    try {
      if (editingEmployee) {
        // "" takes them off a location.
        await api.updateEmployee(editingEmployee.id, { ...payload, location_id: employeeForm.location_id ?? '' });
      } else {
        await api.createEmployee({ ...payload, location_id: employeeForm.location_id });
      }
      setEmployeeModalVisible(false);
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    }
  };

  // Off the payroll, still in the team: their salary here is taken away;
  // the person stays (removed from the team only in Екип).
  const removeSalary = (emp: Employee) => {
    Alert.alert(
      t('payroll.removeSalary'),
      t('payroll.removeSalaryConfirm').replace('{name}', emp.name),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('payroll.removeSalary'),
          style: 'destructive',
          onPress: async () => {
            try {
              // Back to monthly with none: a rate per hour goes too.
              await api.updateEmployee(emp.id, { base_salary: 0, agreement_type: 'gross', food_vouchers: 0, additional_insurance: 0 });
              setEmployeeModalVisible(false);
              await loadData();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            }
          },
        },
      ]
    );
  };

  // ---- Payroll entry ----
  const openPayrollEntry = (emp: Employee) => {
    setPayrollEmployee(emp);
    setOverrideAmount(String(emp.base_salary));
    setOverrideHours('');
    setHoursTouched(false);
    setBonusAmount('0');
    setPayrollNotes('');
    setPayrollImage(null);
    setPreview(null);
    setPayrollModalVisible(true);
  };

  const runPreview = useCallback(async () => {
    if (!payrollEmployee) return;
    setPreviewLoading(true);
    try {
      const amount = parseAmount(overrideAmount) || payrollEmployee.base_salary;
      const params: any = {
        employee_id: payrollEmployee.id,
        period_month: periodMonth,
        period_year: periodYear,
        bonus_amount: parseAmount(bonusAmount),
      };
      const hourly = payrollEmployee.agreement_type === 'hourly';
      if (hourly) {
        // The schedule's hours until they are changed here - "77,5" or "77:10".
        if (hoursTouched && Number.isFinite(readHours(overrideHours))) params.hours = readHours(overrideHours);
      } else if (payrollEmployee.agreement_type === 'net') {
        params.net_target = amount;
      } else {
        params.gross_amount = amount;
      }
      const result = await api.previewPayroll(params);
      setPreview(result);
      if (hourly && !hoursTouched && typeof result.hours === 'number') setOverrideHours(hoursText(result.hours));
    } catch (error: any) {
      console.error('Preview error:', error);
    } finally {
      setPreviewLoading(false);
    }
  }, [payrollEmployee, overrideAmount, overrideHours, hoursTouched, bonusAmount, periodMonth, periodYear]);

  useEffect(() => {
    if (payrollModalVisible && payrollEmployee) {
      const timeout = setTimeout(runPreview, 400);
      return () => clearTimeout(timeout);
    }
  }, [payrollModalVisible, payrollEmployee, overrideAmount, overrideHours, bonusAmount, runPreview]);

  const pickPayrollImage = async () => {
    const result = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ImagePicker.MediaTypeOptions.Images,
      base64: true,
      quality: 0.7,
    });
    if (!result.canceled && result.assets[0].base64) {
      setPayrollImage(`data:image/jpeg;base64,${result.assets[0].base64}`);
    }
  };

  const savePayrollEntry = async (confirmDoublePay = false) => {
    if (!payrollEmployee) return;
    setSaving(true);
    try {
      const amount = parseAmount(overrideAmount) || payrollEmployee.base_salary;
      const params: any = {
        employee_id: payrollEmployee.id,
        period_month: periodMonth,
        period_year: periodYear,
        bonus_amount: parseAmount(bonusAmount),
        notes: payrollNotes || undefined,
        image_base64: payrollImage || undefined,
        confirm_double_pay: confirmDoublePay,
      };
      if (payrollEmployee.agreement_type === 'hourly') {
        if (hoursTouched && Number.isFinite(readHours(overrideHours))) params.hours = readHours(overrideHours);
      } else if (payrollEmployee.agreement_type === 'net') {
        params.net_target = amount;
      } else {
        params.gross_amount = amount;
      }
      await api.createPayrollEntry(params);
      setPayrollModalVisible(false);
      await loadData();
    } catch (error: any) {
      if (error.status === 428 && !confirmDoublePay) {
        // Already paid for days of this month through Work Schedule.
        Alert.alert(t('payRun.doublePayTitle'), error.message, [
          { text: t('common.cancel'), style: 'cancel' },
          { text: t('payRun.payAnyway'), style: 'destructive', onPress: () => { savePayrollEntry(true); } },
        ]);
      } else {
        Alert.alert(t('common.error'), error.message);
      }
    } finally {
      setSaving(false);
    }
  };

  const toggleCountedInExpenses = async (entry: PayrollEntry) => {
    const next = !(entry.counted_in_expenses !== false);
    try {
      await api.setPayrollEntryCountedInExpenses(entry.id, next);
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    }
  };

  const deletePayrollEntry = (entry: PayrollEntry) => {
    Alert.alert(
      t('common.confirm'),
      t('payroll.deleteEntryConfirm'),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('common.delete'),
          style: 'destructive',
          onPress: async () => {
            try {
              await api.deletePayrollEntry(entry.id);
              await loadData();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            }
          },
        },
      ]
    );
  };

  // ---- Rates ----
  const thisMonthKey = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
  };

  const openRates = () => {
    if (!rates) return;
    setRatesFrom(thisMonthKey());
    setRatesForm({
      employee_rate_percent: String(rates.employee_rate_percent),
      employer_rate_percent: String(rates.employer_rate_percent),
      income_tax_percent: String(rates.income_tax_percent),
      min_insurance_income: String(rates.min_insurance_income),
      max_insurance_income: String(rates.max_insurance_income),
    });
    setRatesModalVisible(true);
  };

  const saveRates = async () => {
    try {
      if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(ratesFrom.trim())) {
        Alert.alert(t('common.error'), t('payroll.ratesFromInvalid'));
        return;
      }
      const updated = await api.updatePayrollRates({
        effective_from: ratesFrom.trim(),
        employee_rate_percent: readAmount(ratesForm.employee_rate_percent),
        employer_rate_percent: readAmount(ratesForm.employer_rate_percent),
        income_tax_percent: readAmount(ratesForm.income_tax_percent),
        min_insurance_income: readAmount(ratesForm.min_insurance_income),
        max_insurance_income: readAmount(ratesForm.max_insurance_income),
      });
      setRates(updated);
      setRatesModalVisible(false);
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    }
  };

  const removeRatesVersion = (effectiveFrom: string) => {
    Alert.alert(t('common.confirm'), t('payroll.ratesDeleteConfirm').replace('{month}', effectiveFrom), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            setRates(await api.deletePayrollRatesVersion(effectiveFrom));
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  if (!hasPermission('manage_payroll')) {
    return <AccessDenied />;
  }

  return (
    <ScreenEnter>
    <View style={styles.container}>
      <SafeAreaView style={styles.safeArea} edges={['top']}>
        <View style={styles.header}>
          <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
            <Ionicons name="arrow-back" size={24} color="white" />
          </TouchableOpacity>
          <Text style={styles.headerTitle}>{t('payroll.title')}</Text>
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <TouchableOpacity onPress={() => router.push('/pay-run')} style={styles.backButton} accessibilityLabel={t('payroll.payTeam')}>
              <Ionicons name="cash-outline" size={22} color="white" />
            </TouchableOpacity>
            <TouchableOpacity onPress={() => setPdfImportModalVisible(true)} style={styles.backButton} accessibilityLabel={t('payroll.importPdfButton')}>
              <Ionicons name="document-attach-outline" size={22} color="white" />
            </TouchableOpacity>
            <TouchableOpacity onPress={() => setImportModalVisible(true)} style={styles.backButton} accessibilityLabel={t('import.button')}>
              <Ionicons name="cloud-upload-outline" size={22} color="white" />
            </TouchableOpacity>
            <TouchableOpacity onPress={openRates} style={styles.backButton}>
              <Ionicons name="settings-outline" size={22} color="white" />
            </TouchableOpacity>
          </View>
        </View>

        <View style={styles.monthSelector}>
          <TouchableOpacity onPress={() => changeMonth(-1)} style={styles.monthArrow}>
            <Ionicons name="chevron-back" size={22} color={COLORS.primary} />
          </TouchableOpacity>
          <Text style={styles.monthLabel}>
            {format(selectedMonth, 'LLLL yyyy', { locale: dateLocale })}
          </Text>
          <TouchableOpacity onPress={() => changeMonth(1)} style={styles.monthArrow}>
            <Ionicons name="chevron-forward" size={22} color={COLORS.primary} />
          </TouchableOpacity>
        </View>

        <View style={styles.totalCostCard}>
          <Text style={styles.totalCostLabel}>{t('payroll.totalCostThisMonth')}</Text>
          <Text style={styles.totalCostValue}>{formatMoney(totalCostThisMonth)}</Text>
        </View>

        <ScrollView
          style={styles.content}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.primary} />}
        >
          <View style={styles.sectionHeader}>
            <Text style={styles.sectionTitle}>{t('payroll.employees')}</Text>
            <TouchableOpacity
              style={styles.addButton}
              onPress={() => router.push('/users-management?add=1')}
              accessibilityLabel={t('team.addPerson')}
            >
              <Ionicons name="person-add" size={20} color="white" />
            </TouchableOpacity>
          </View>

          {loading ? (
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color={COLORS.primary} />
            </View>
          ) : salaried.length === 0 ? (
            <View style={styles.emptyContainer}>
              <Ionicons name="people-outline" size={56} color={COLORS.border} />
              <Text style={styles.emptyText}>{t('payroll.noEmployees')}</Text>
              <Text style={styles.emptyHint}>{t('payroll.noEmployeesHint')}</Text>
            </View>
          ) : (
            salaried.map((emp) => {
              const entry = entryForEmployee(emp.id);
              return (
                <View key={emp.id} style={styles.employeeCard}>
                  <TouchableOpacity style={styles.employeeCardMain} onPress={() => openEditEmployee(emp)}>
                    <View style={styles.employeeAvatar}>
                      <Ionicons name="person" size={20} color={COLORS.primary} />
                    </View>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.employeeName}>{emp.name}</Text>
                      <Text style={styles.employeePosition}>
                        {emp.position || t('payroll.noPosition')} · {payLine(emp, t)}
                      </Text>
                    </View>
                  </TouchableOpacity>

                  {entry ? (
                    <View style={styles.entrySummary}>
                      {entry.source === 'accountant_import' && (
                        <View style={styles.importedBadge}>
                          <Ionicons name="document-attach" size={11} color={COLORS.success} />
                          <Text style={styles.importedBadgeText}>{t('payroll.importedBadge')}</Text>
                        </View>
                      )}
                      <View style={styles.entrySummaryRow}>
                        <Text style={styles.entrySummaryLabel}>{t('payroll.netAmount')}</Text>
                        <Text style={styles.entrySummaryValue}>{formatMoney(entry.net_amount)}</Text>
                      </View>
                      <View style={styles.entrySummaryRow}>
                        <Text style={styles.entrySummaryLabel}>{t('payroll.totalEmployerCost')}</Text>
                        <Text style={[styles.entrySummaryValue, { color: COLORS.primary }]}>{formatMoney(entry.total_employer_cost)}</Text>
                      </View>
                      <TouchableOpacity style={styles.countedToggleRow} onPress={() => toggleCountedInExpenses(entry)}>
                        <Ionicons
                          name={entry.counted_in_expenses !== false ? 'checkbox' : 'square-outline'}
                          size={18}
                          color={COLORS.primary}
                        />
                        <Text style={styles.countedToggleText}>{t('payroll.countedInExpenses')}</Text>
                      </TouchableOpacity>
                      <TouchableOpacity style={styles.deleteEntryButton} onPress={() => deletePayrollEntry(entry)}>
                        <Ionicons name="trash-outline" size={14} color={COLORS.danger} />
                        <Text style={styles.deleteEntryText}>{t('payroll.removeEntry')}</Text>
                      </TouchableOpacity>
                    </View>
                  ) : (
                    <TouchableOpacity style={styles.processButton} onPress={() => openPayrollEntry(emp)}>
                      <Ionicons name="calculator-outline" size={16} color="white" />
                      <Text style={styles.processButtonText}>{t('payroll.process')}</Text>
                    </TouchableOpacity>
                  )}
                </View>
              );
            })
          )}

          {/* Who of the team has no salary here yet - one tap gives them one. */}
          {!loading && withoutSalary.length > 0 && (
            <View style={styles.noSalaryBox}>
              <Text style={styles.noSalaryTitle}>{t('payroll.withoutSalary')}</Text>
              <Text style={styles.noSalaryHint}>{t('payroll.withoutSalaryHint')}</Text>
              <View style={styles.noSalaryChips}>
                {withoutSalary.map((emp) => (
                  <TouchableOpacity key={emp.id} style={styles.noSalaryChip} onPress={() => openEditEmployee(emp)} accessibilityRole="button">
                    <Ionicons name="add" size={14} color={COLORS.primary} />
                    <Text style={styles.noSalaryChipText}>{emp.name}</Text>
                  </TouchableOpacity>
                ))}
              </View>
            </View>
          )}
          <View style={{ height: 40 }} />
        </ScrollView>
      </SafeAreaView>

      {/* Employee Modal */}
      <Modal visible={employeeModalVisible} transparent animationType="fade">
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : 'height'} style={styles.modalOverlay}>
          <ScrollView contentContainerStyle={{ flexGrow: 1, justifyContent: 'center' }} style={{ width: '100%' }}>
            <View style={styles.modalContent}>
              <Text style={styles.modalTitle}>{editingEmployee ? t('payroll.editEmployee') : t('payroll.newEmployee')}</Text>

              <Text style={styles.inputLabel}>{t('payroll.name')} *</Text>
              <TextInput
                style={styles.input}
                value={employeeForm.name}
                onChangeText={(v) => setEmployeeForm((p) => ({ ...p, name: v }))}
                placeholder={t('payroll.namePlaceholder')}
                placeholderTextColor={COLORS.textMuted}
              />

              <Text style={styles.inputLabel}>{t('payroll.position')}</Text>
              <TextInput
                style={styles.input}
                value={employeeForm.position}
                onChangeText={(v) => setEmployeeForm((p) => ({ ...p, position: v }))}
                placeholder={t('payroll.positionPlaceholder')}
                placeholderTextColor={COLORS.textMuted}
              />

              <Text style={styles.inputLabel}>{t('payroll.agreementType')}</Text>
              <View style={styles.agreementRow}>
                <TouchableOpacity
                  style={[styles.agreementChip, employeeForm.agreement_type === 'gross' && styles.agreementChipActive]}
                  onPress={() => setEmployeeForm((p) => ({ ...p, agreement_type: 'gross' }))}
                >
                  <Text style={[styles.agreementChipText, employeeForm.agreement_type === 'gross' && styles.agreementChipTextActive]}>
                    {t('payroll.grossAgreement')}
                  </Text>
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.agreementChip, employeeForm.agreement_type === 'net' && styles.agreementChipActive]}
                  onPress={() => setEmployeeForm((p) => ({ ...p, agreement_type: 'net' }))}
                >
                  <Text style={[styles.agreementChipText, employeeForm.agreement_type === 'net' && styles.agreementChipTextActive]}>
                    {t('payroll.netAgreement')}
                  </Text>
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.agreementChip, employeeForm.agreement_type === 'hourly' && styles.agreementChipActive]}
                  onPress={() => setEmployeeForm((p) => ({ ...p, agreement_type: 'hourly' }))}
                >
                  <Text style={[styles.agreementChipText, employeeForm.agreement_type === 'hourly' && styles.agreementChipTextActive]}>
                    {t('payroll.hourlyAgreement')}
                  </Text>
                </TouchableOpacity>
              </View>

              {employeeForm.agreement_type === 'hourly' ? (
                <>
                  <Text style={styles.inputLabel}>{t('payroll.hourlyRate')} *</Text>
                  <TextInput
                    style={styles.input}
                    value={employeeForm.hourly_rate}
                    onChangeText={(v) => setEmployeeForm((p) => ({ ...p, hourly_rate: v }))}
                    keyboardType="decimal-pad"
                    placeholder="0.00"
                    placeholderTextColor={COLORS.textMuted}
                    accessibilityLabel={t('payroll.hourlyRate')}
                  />
                  <Text style={styles.inputLabel}>{t('payroll.rateIs')}</Text>
                  <View style={styles.agreementRow}>
                    {(['gross', 'net'] as HourlyBasis[]).map((basis) => (
                      <TouchableOpacity
                        key={basis}
                        style={[styles.agreementChip, employeeForm.hourly_basis === basis && styles.agreementChipActive]}
                        onPress={() => setEmployeeForm((p) => ({ ...p, hourly_basis: basis }))}
                      >
                        <Text style={[styles.agreementChipText, employeeForm.hourly_basis === basis && styles.agreementChipTextActive]}>
                          {t(basis === 'gross' ? 'payroll.rateGross' : 'payroll.rateNet')}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                  <Text style={styles.hourlyHint}>{t('payroll.hourlyHint')}</Text>
                </>
              ) : (
                <>
                  <Text style={styles.inputLabel}>
                    {employeeForm.agreement_type === 'net' ? t('payroll.netSalary') : t('payroll.grossSalary')} *
                  </Text>
                  <TextInput
                    style={styles.input}
                    value={employeeForm.base_salary}
                    onChangeText={(v) => setEmployeeForm((p) => ({ ...p, base_salary: v }))}
                    keyboardType="decimal-pad"
                    placeholder="0.00"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </>
              )}

              <View style={styles.row2}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.inputLabel}>{t('payroll.foodVouchers')}</Text>
                  <TextInput
                    style={styles.input}
                    value={employeeForm.food_vouchers}
                    onChangeText={(v) => setEmployeeForm((p) => ({ ...p, food_vouchers: v }))}
                    keyboardType="decimal-pad"
                    placeholder="0.00"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.inputLabel}>{t('payroll.additionalInsurance')}</Text>
                  <TextInput
                    style={styles.input}
                    value={employeeForm.additional_insurance}
                    onChangeText={(v) => setEmployeeForm((p) => ({ ...p, additional_insurance: v }))}
                    keyboardType="decimal-pad"
                    placeholder="0.00"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>
              </View>

              <LocationPicker
                value={employeeForm.location_id}
                onChange={(id) => setEmployeeForm((p) => ({ ...p, location_id: id }))}
                label={t('locations.employeeLabel')}
                noneLabel={t('locations.noneTeam')}
              />

              <View style={styles.modalButtons}>
                <TouchableOpacity style={styles.modalCancelBtn} onPress={() => setEmployeeModalVisible(false)}>
                  <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.modalSaveBtn} onPress={saveEmployee}>
                  <Text style={styles.modalSaveText}>{t('common.save')}</Text>
                </TouchableOpacity>
              </View>

              {editingEmployee && hasPay(editingEmployee) && (
                <TouchableOpacity style={styles.deleteEmployeeButton} onPress={() => removeSalary(editingEmployee)}>
                  <Ionicons name="remove-circle-outline" size={16} color={COLORS.danger} />
                  <Text style={styles.deleteEmployeeText}>{t('payroll.removeSalary')}</Text>
                </TouchableOpacity>
              )}
            </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </Modal>

      {/* Payroll Entry Modal */}
      <Modal visible={payrollModalVisible} transparent animationType="fade">
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : 'height'} style={styles.modalOverlay}>
          <ScrollView contentContainerStyle={{ flexGrow: 1, justifyContent: 'center' }} style={{ width: '100%' }}>
            <View style={styles.modalContent}>
              <Text style={styles.modalTitle}>{payrollEmployee?.name}</Text>
              <Text style={styles.modalSubtitle}>{format(selectedMonth, 'LLLL yyyy', { locale: dateLocale })}</Text>

              {payrollEmployee?.agreement_type === 'hourly' ? (
                <>
                  {/* The month's hours: the schedule's, to be changed by hand. */}
                  <Text style={styles.inputLabel}>{t('payroll.hoursWorked')}</Text>
                  <TextInput
                    style={styles.input}
                    value={overrideHours}
                    onChangeText={(v) => { setOverrideHours(v); setHoursTouched(true); }}
                    keyboardType="decimal-pad"
                    placeholder={t('schedule.actualHoursHint')}
                    placeholderTextColor={COLORS.textMuted}
                    accessibilityLabel={t('payroll.hoursWorked')}
                  />
                  <Text style={styles.hourlyHint}>
                    {t(hoursTouched ? 'payroll.hoursByHand' : 'payroll.hoursFromSchedule').replace('{rate}', payLine(payrollEmployee, t))}
                  </Text>
                </>
              ) : (
                <>
                  <Text style={styles.inputLabel}>
                    {payrollEmployee?.agreement_type === 'net' ? t('payroll.netSalary') : t('payroll.grossSalary')}
                  </Text>
                  <TextInput
                    style={styles.input}
                    value={overrideAmount}
                    onChangeText={setOverrideAmount}
                    keyboardType="decimal-pad"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </>
              )}

              <Text style={styles.inputLabel}>{t('payroll.bonus')}</Text>
              <TextInput
                style={styles.input}
                value={bonusAmount}
                onChangeText={setBonusAmount}
                keyboardType="decimal-pad"
                placeholder="0.00"
                placeholderTextColor={COLORS.textMuted}
              />

              <TouchableOpacity style={styles.attachButton} onPress={pickPayrollImage}>
                <Ionicons name="image-outline" size={18} color={COLORS.primary} />
                <Text style={styles.attachButtonText}>
                  {payrollImage ? t('payroll.photoAttached') : t('payroll.attachPhoto')}
                </Text>
              </TouchableOpacity>

              <View style={styles.previewCard}>
                {previewLoading ? (
                  <ActivityIndicator color={COLORS.primary} />
                ) : preview ? (
                  <>
                    <View style={styles.previewRow}>
                      <Text style={styles.previewLabel}>{t('payroll.grossAmount')}</Text>
                      <Text style={styles.previewValue}>{formatMoney(preview.gross_amount)}</Text>
                    </View>
                    <View style={styles.previewRow}>
                      <Text style={styles.previewLabel}>{t('payroll.employeeContributions')}</Text>
                      <Text style={[styles.previewValue, { color: COLORS.danger }]}>-{formatMoney(preview.employee_contributions)}</Text>
                    </View>
                    <View style={styles.previewRow}>
                      <Text style={styles.previewLabel}>{t('payroll.incomeTax')}</Text>
                      <Text style={[styles.previewValue, { color: COLORS.danger }]}>-{formatMoney(preview.income_tax)}</Text>
                    </View>
                    <View style={[styles.previewRow, styles.previewRowHighlight]}>
                      <Text style={styles.previewLabelBold}>{t('payroll.netAmount')}</Text>
                      <Text style={styles.previewValueBold}>{formatMoney(preview.net_amount)}</Text>
                    </View>
                    <View style={styles.previewDivider} />
                    <View style={styles.previewRow}>
                      <Text style={styles.previewLabel}>{t('payroll.employerContributions')}</Text>
                      <Text style={styles.previewValue}>+{formatMoney(preview.employer_contributions)}</Text>
                    </View>
                    <View style={[styles.previewRow, styles.previewRowHighlight]}>
                      <Text style={styles.previewLabelBold}>{t('payroll.totalEmployerCost')}</Text>
                      <Text style={[styles.previewValueBold, { color: COLORS.primary }]}>{formatMoney(preview.total_employer_cost)}</Text>
                    </View>
                  </>
                ) : null}
              </View>

              <View style={styles.modalButtons}>
                <TouchableOpacity style={styles.modalCancelBtn} onPress={() => setPayrollModalVisible(false)}>
                  <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={styles.modalSaveBtn} onPress={() => savePayrollEntry()} disabled={saving}>
                  {saving ? <ActivityIndicator color="white" /> : <Text style={styles.modalSaveText}>{t('common.save')}</Text>}
                </TouchableOpacity>
              </View>
            </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </Modal>

      {/* Rates Modal */}
      <Modal visible={ratesModalVisible} transparent animationType="fade">
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : 'height'} style={styles.modalOverlay}>
          <View style={styles.modalContent}>
            <Text style={styles.modalTitle}>{t('payroll.rates')}</Text>
            <Text style={styles.ratesDisclaimer}>{t('payroll.ratesDisclaimer')}</Text>

            <Text style={styles.inputLabel}>{t('payroll.ratesFrom')}</Text>
            <TextInput
              style={styles.input}
              value={ratesFrom}
              onChangeText={setRatesFrom}
              placeholder="2027-01"
              placeholderTextColor={COLORS.textMuted}
              autoCapitalize="none"
            />
            <Text style={styles.ratesDisclaimer}>{t('payroll.ratesFromHint')}</Text>
            {(rates?.versions || []).length > 1 && (
              <View style={{ marginBottom: 8 }}>
                {(rates?.versions || []).map((version) => (
                  <View key={version.effective_from} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 4 }}>
                    <Text style={[styles.ratesDisclaimer, { flex: 1, marginBottom: 0 }]}>
                      {version.effective_from === '2000-01'
                        ? t('payroll.ratesFromStart')
                        : t('payroll.ratesVersion').replace('{month}', version.effective_from)}
                      {` · ${formatAmount(version.min_insurance_income)}–${formatMoney(version.max_insurance_income)}`}
                    </Text>
                    <TouchableOpacity onPress={() => removeRatesVersion(version.effective_from)} hitSlop={8}>
                      <Ionicons name="trash-outline" size={16} color={COLORS.danger} />
                    </TouchableOpacity>
                  </View>
                ))}
              </View>
            )}

            <Text style={styles.inputLabel}>{t('payroll.employeeRate')}</Text>
            <TextInput
              style={styles.input}
              value={ratesForm.employee_rate_percent}
              onChangeText={(v) => setRatesForm((p) => ({ ...p, employee_rate_percent: v }))}
              keyboardType="decimal-pad"
              placeholderTextColor={COLORS.textMuted}
            />

            <Text style={styles.inputLabel}>{t('payroll.employerRate')}</Text>
            <TextInput
              style={styles.input}
              value={ratesForm.employer_rate_percent}
              onChangeText={(v) => setRatesForm((p) => ({ ...p, employer_rate_percent: v }))}
              keyboardType="decimal-pad"
              placeholderTextColor={COLORS.textMuted}
            />

            <Text style={styles.inputLabel}>{t('payroll.incomeTaxRate')}</Text>
            <TextInput
              style={styles.input}
              value={ratesForm.income_tax_percent}
              onChangeText={(v) => setRatesForm((p) => ({ ...p, income_tax_percent: v }))}
              keyboardType="decimal-pad"
              placeholderTextColor={COLORS.textMuted}
            />

            <View style={styles.row2}>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>{t('payroll.minInsuranceIncome')}</Text>
                <TextInput
                  style={styles.input}
                  value={ratesForm.min_insurance_income}
                  onChangeText={(v) => setRatesForm((p) => ({ ...p, min_insurance_income: v }))}
                  keyboardType="decimal-pad"
                  placeholderTextColor={COLORS.textMuted}
                />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={styles.inputLabel}>{t('payroll.maxInsuranceIncome')}</Text>
                <TextInput
                  style={styles.input}
                  value={ratesForm.max_insurance_income}
                  onChangeText={(v) => setRatesForm((p) => ({ ...p, max_insurance_income: v }))}
                  keyboardType="decimal-pad"
                  placeholderTextColor={COLORS.textMuted}
                />
              </View>
            </View>

            <View style={styles.modalButtons}>
              <TouchableOpacity style={styles.modalCancelBtn} onPress={() => setRatesModalVisible(false)}>
                <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.modalSaveBtn} onPress={saveRates}>
                <Text style={styles.modalSaveText}>{t('common.save')}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>

      <ExcelImportModal
        visible={importModalVisible}
        onClose={() => setImportModalVisible(false)}
        entity="payroll"
        title={t('import.button')}
        fields={[
          { key: 'period_month', label: t('payroll.period'), format: (_v, row) => `${row.period_month}/${row.period_year}` },
          { key: 'gross_amount', label: t('payroll.grossAmount'), format: (v, row) => `${formatMoney(Number(v ?? row.net_target ?? 0))}` },
        ]}
        onImported={loadData}
      />

      <PayrollPdfImportModal
        visible={pdfImportModalVisible}
        onClose={() => setPdfImportModalVisible(false)}
        employees={employees}
        onImported={(importedMonth, importedYear) => {
          // Jumps the screen to the period that was just imported - loadData
          // re-runs automatically via the effect watching periodMonth/
          // periodYear below, so a successful import is immediately visible
          // instead of silently landing on whatever month happened to be
          // selected before the import.
          setSelectedMonth(new Date(importedYear, importedMonth - 1, 1));
        }}
      />
    </View>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.background },
  safeArea: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    backgroundColor: COLORS.surface,
  },
  backButton: { padding: 8 },
  headerTitle: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  monthSelector: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 20,
    paddingVertical: 12,
  },
  monthArrow: { padding: 8 },
  monthLabel: { fontSize: 16, fontWeight: '600', color: 'white', textTransform: 'capitalize', minWidth: 140, textAlign: 'center' },
  totalCostCard: {
    marginHorizontal: 16,
    marginBottom: 12,
    backgroundColor: COLORS.surface,
    borderRadius: 14,
    padding: 16,
    alignItems: 'center',
  },
  totalCostLabel: { fontSize: 12, color: COLORS.textSecondary },
  totalCostValue: { fontSize: 24, fontWeight: 'bold', color: COLORS.primary, marginTop: 4 },
  content: { flex: 1, paddingHorizontal: 16 },
  sectionHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 },
  sectionTitle: { fontSize: 16, fontWeight: 'bold', color: 'white' },
  addButton: { backgroundColor: COLORS.primary, borderRadius: 20, padding: 6 },
  loadingContainer: { paddingVertical: 40, alignItems: 'center' },
  emptyContainer: { alignItems: 'center', paddingVertical: 50 },
  emptyText: { fontSize: 16, color: COLORS.textMuted, marginTop: 14 },
  emptyHint: { fontSize: 13, color: COLORS.borderLight, marginTop: 6, textAlign: 'center', paddingHorizontal: 24 },
  employeeCard: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14, marginBottom: 12 },
  employeeCardMain: { flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 10 },
  employeeAvatar: {
    width: 40, height: 40, borderRadius: 20,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    alignItems: 'center', justifyContent: 'center',
  },
  employeeName: { fontSize: 16, fontWeight: '600', color: 'white' },
  employeePosition: { fontSize: 12, color: COLORS.textSecondary, marginTop: 2 },
  processButton: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6,
    backgroundColor: COLORS.primary, borderRadius: 10, paddingVertical: 10,
  },
  processButtonText: { color: 'white', fontSize: 13, fontWeight: '600' },
  entrySummary: { backgroundColor: COLORS.background, borderRadius: 10, padding: 12 },
  importedBadge: { flexDirection: 'row', alignItems: 'center', gap: 4, alignSelf: 'flex-start', marginBottom: 6 },
  importedBadgeText: { fontSize: 10, color: COLORS.success, fontWeight: '600' },
  entrySummaryRow: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 4 },
  entrySummaryLabel: { fontSize: 12, color: COLORS.textSecondary },
  entrySummaryValue: { fontSize: 13, fontWeight: '600', color: 'white' },
  deleteEntryButton: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 6, alignSelf: 'flex-start' },
  deleteEntryText: { fontSize: 12, color: COLORS.danger },
  countedToggleRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8 },
  countedToggleText: { fontSize: 12, color: COLORS.textSecondary },
  modalOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.7)', justifyContent: 'center', padding: 20 },
  modalContent: { backgroundColor: COLORS.surface, borderRadius: 20, padding: 22 },
  modalTitle: { fontSize: 18, fontWeight: 'bold', color: 'white', textAlign: 'center' },
  modalSubtitle: { fontSize: 13, color: COLORS.textSecondary, textAlign: 'center', marginTop: 2, marginBottom: 12, textTransform: 'capitalize' },
  inputLabel: { fontSize: 13, color: COLORS.textSecondary, marginBottom: 6, marginTop: 12 },
  input: { backgroundColor: COLORS.background, borderRadius: 10, padding: 12, color: 'white', fontSize: 15 },
  row2: { flexDirection: 'row', gap: 12 },
  agreementRow: { flexDirection: 'row', gap: 10 },
  // minWidth: 0 overrides flex items' web default of min-width: auto, which
  // refuses to shrink a chip below its text's natural width and overflows
  // a longer label past its border instead of wrapping (same fix as
  // ChipTabs' chip style and users-management's roleOption).
  agreementChip: { flex: 1, minWidth: 0, paddingVertical: 10, borderRadius: 10, backgroundColor: COLORS.background, alignItems: 'center' },
  agreementChipActive: { backgroundColor: COLORS.primary },
  agreementChipText: { fontSize: 13, color: COLORS.textSecondary, fontWeight: '500', textAlign: 'center' },
  noSalaryBox: {
    marginTop: 14, padding: 14, borderRadius: 14, borderWidth: 1, borderColor: COLORS.border,
    backgroundColor: COLORS.surface,
  },
  noSalaryTitle: { color: 'white', fontSize: 14, fontWeight: '700' },
  noSalaryHint: { color: COLORS.textMuted, fontSize: 12.5, lineHeight: 18, marginTop: 4 },
  noSalaryChips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 10 },
  noSalaryChip: {
    flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 12, paddingVertical: 8,
    borderRadius: 999, borderWidth: 1, borderColor: withAlpha(COLORS.primary, 0.6),
  },
  noSalaryChipText: { color: COLORS.primary, fontSize: 13, fontWeight: '600' },
  agreementChipTextActive: { color: 'white' },
  hourlyHint: { fontSize: 12, color: COLORS.textMuted, marginTop: 6, lineHeight: 17 },
  attachButton: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 14, alignSelf: 'flex-start' },
  attachButtonText: { fontSize: 13, color: COLORS.primary, fontWeight: '500' },
  previewCard: { backgroundColor: COLORS.background, borderRadius: 12, padding: 14, marginTop: 16, minHeight: 60 },
  previewRow: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 6 },
  previewRowHighlight: { borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: 8, marginTop: 4 },
  previewLabel: { fontSize: 12, color: COLORS.textSecondary },
  previewValue: { fontSize: 13, color: 'white', fontWeight: '500' },
  previewLabelBold: { fontSize: 13, color: 'white', fontWeight: '700' },
  previewValueBold: { fontSize: 15, color: 'white', fontWeight: '700' },
  previewDivider: { height: 10 },
  modalButtons: { flexDirection: 'row', gap: 12, marginTop: 20 },
  modalCancelBtn: { flex: 1, padding: 14, borderRadius: 10, backgroundColor: COLORS.border, alignItems: 'center' },
  modalCancelText: { color: 'white', fontSize: 15, fontWeight: '500' },
  modalSaveBtn: { flex: 1, padding: 14, borderRadius: 10, backgroundColor: COLORS.primary, alignItems: 'center' },
  modalSaveText: { color: 'white', fontSize: 15, fontWeight: '600' },
  deleteEmployeeButton: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, marginTop: 14, padding: 10 },
  deleteEmployeeText: { color: COLORS.danger, fontSize: 13, fontWeight: '500' },
  ratesDisclaimer: { fontSize: 12, color: COLORS.warning, textAlign: 'center', marginTop: 8, lineHeight: 17 },
});
