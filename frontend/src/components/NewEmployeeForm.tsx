import React, { useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { api } from '../services/api';
import { useTranslation } from '../i18n';
import { COLORS, withAlpha } from '../theme/colors';
import { Alert } from '../utils/alert';
import { parseAmount } from '../utils/money';
import type { Employee, PayrollAgreementType } from '../types';

type Props = {
  onCreated: (employee: Employee) => void;
  onCancel: () => void;
};

// A new employee right where one is needed - in the leave, sick-leave and
// holiday-work forms - so such a form never ends in "no employees yet".
// The fields payroll needs to count them (name, how the pay is agreed, the
// pay); the rest (vouchers, location, the person's account) stays in
// Payroll, where the same card opens.
export function NewEmployeeForm({ onCreated, onCancel }: Props) {
  const { t } = useTranslation();
  const [name, setName] = useState('');
  const [position, setPosition] = useState('');
  const [agreement, setAgreement] = useState<PayrollAgreementType>('gross');
  const [salary, setSalary] = useState('');
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!name.trim() || !salary.trim()) {
      Alert.alert(t('common.error'), t('msg.fillRequired'));
      return;
    }
    setSaving(true);
    try {
      const employee = await api.createEmployee({
        name: name.trim(),
        position: position.trim() || undefined,
        base_salary: parseAmount(salary),
        agreement_type: agreement,
      });
      onCreated(employee);
    } catch (error: any) {
      Alert.alert(t('common.error'), error?.message || '');
    } finally {
      setSaving(false);
    }
  };

  return (
    <View style={styles.box}>
      <View style={styles.header}>
        <Ionicons name="person-add" size={16} color={COLORS.primary} />
        <Text style={styles.title}>{t('payroll.newEmployee')}</Text>
      </View>

      <Text style={styles.label}>{t('payroll.name')} *</Text>
      <TextInput
        style={styles.input}
        value={name}
        onChangeText={setName}
        placeholder={t('payroll.namePlaceholder')}
        placeholderTextColor={COLORS.textMuted}
        autoFocus
      />

      <Text style={styles.label}>{t('payroll.position')}</Text>
      <TextInput
        style={styles.input}
        value={position}
        onChangeText={setPosition}
        placeholder={t('payroll.positionPlaceholder')}
        placeholderTextColor={COLORS.textMuted}
      />

      <Text style={styles.label}>{t('payroll.agreementType')}</Text>
      <View style={styles.chips}>
        {(['gross', 'net'] as PayrollAgreementType[]).map((kind) => (
          <TouchableOpacity
            key={kind}
            style={[styles.chip, agreement === kind && styles.chipActive]}
            onPress={() => setAgreement(kind)}
          >
            <Text style={[styles.chipText, agreement === kind && styles.chipTextActive]}>
              {t(kind === 'gross' ? 'payroll.grossAgreement' : 'payroll.netAgreement')}
            </Text>
          </TouchableOpacity>
        ))}
      </View>

      <Text style={styles.label}>{t(agreement === 'net' ? 'payroll.netSalary' : 'payroll.grossSalary')} *</Text>
      <TextInput
        style={styles.input}
        value={salary}
        onChangeText={setSalary}
        keyboardType="decimal-pad"
        placeholder="0.00"
        placeholderTextColor={COLORS.textMuted}
      />
      <Text style={styles.hint}>{t('employees.quickAddHint')}</Text>

      <View style={styles.buttons}>
        <TouchableOpacity style={styles.cancel} onPress={onCancel} disabled={saving}>
          <Text style={styles.cancelText}>{t('common.cancel')}</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.save} onPress={save} disabled={saving}>
          {saving ? <ActivityIndicator color="white" /> : <Text style={styles.saveText}>{t('employees.quickAddSave')}</Text>}
        </TouchableOpacity>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  box: {
    marginTop: 8,
    padding: 14,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.45),
    backgroundColor: withAlpha(COLORS.primary, 0.06),
  },
  header: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 4 },
  title: { color: 'white', fontSize: 15, fontWeight: '700' },
  label: { color: COLORS.textSecondary, fontSize: 13, marginTop: 10, marginBottom: 6 },
  input: {
    backgroundColor: COLORS.background,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: COLORS.border,
    color: 'white',
    fontSize: 15,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: COLORS.border,
    backgroundColor: COLORS.background,
  },
  chipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  chipText: { color: COLORS.textSecondary, fontSize: 13 },
  chipTextActive: { color: 'white', fontWeight: '600' },
  hint: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17, marginTop: 8 },
  buttons: { flexDirection: 'row', gap: 10, marginTop: 14 },
  cancel: {
    flex: 1, alignItems: 'center', justifyContent: 'center', paddingVertical: 11, borderRadius: 10,
    borderWidth: 1, borderColor: COLORS.border,
  },
  cancelText: { color: COLORS.textSecondary, fontSize: 14, fontWeight: '600' },
  save: { flex: 1.4, alignItems: 'center', justifyContent: 'center', paddingVertical: 11, borderRadius: 10, backgroundColor: COLORS.primary },
  saveText: { color: 'white', fontSize: 14, fontWeight: '700' },
});
