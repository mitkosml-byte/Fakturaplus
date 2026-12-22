// A person's day in the schedule, tapped: their shift(s) that day with
// everything to do with each - change, the hours actually worked, copy to
// other days, remove - and another shift for the same day.
import React from 'react';
import { View, Text, TouchableOpacity, StyleSheet, ScrollView } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { format } from 'date-fns/format';
import { BottomSheet } from '../BottomSheet';
import { sheetStyles as s } from './sheetStyles';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { formatMoney } from '../../utils/money';
import { hoursNumber, rangeText } from '../../utils/clock';
import type { ClockFormat, ShiftOccurrence } from '../../types';

type Props = {
  visible: boolean;
  onClose: () => void;
  personName: string;
  day: string | null;
  occurrences: ShiftOccurrence[];
  clockFormat: ClockFormat;
  // "бруто" / "на ръка" when the pay is shown to this viewer; null: no money.
  moneyLabel?: string | null;
  // A shift's pay as the schedule's cell adds it up (utils/pay shiftPayShares).
  payOf?: (occ: ShiftOccurrence) => number | null;
  onEdit: (occ: ShiftOccurrence) => void;
  onAdjust: (occ: ShiftOccurrence) => void;
  onCopy: (occ: ShiftOccurrence) => void;
  onDelete: (occ: ShiftOccurrence) => void;
  onRevert: (occ: ShiftOccurrence) => void;
  onAddAnother: () => void;
};

export function ShiftDaySheet({
  visible, onClose, personName, day, occurrences, clockFormat, moneyLabel, payOf,
  onEdit, onAdjust, onCopy, onDelete, onRevert, onAddAnother,
}: Props) {
  const { t, dateLocale } = useTranslation();
  const action = (icon: any, label: string, onPress: () => void, color: string = COLORS.primaryLight) => (
    <TouchableOpacity style={styles.action} onPress={onPress} accessibilityRole="button" accessibilityLabel={label}>
      <Ionicons name={icon} size={18} color={color} />
      <Text style={[styles.actionText, { color }]}>{label}</Text>
    </TouchableOpacity>
  );

  return (
    <BottomSheet visible={visible} onClose={onClose}>
      <View style={s.content}>
        <ScrollView showsVerticalScrollIndicator={false}>
          <Text style={s.title}>{personName}</Text>
          {day && (
            <Text style={s.subtitle}>
              {format(new Date(`${day}T00:00:00`), 'EEEE, d MMMM yyyy', { locale: dateLocale }).replace(/^./, (c) => c.toUpperCase())}
            </Text>
          )}
          {occurrences.map((occ) => (
            <View key={`${occ.shift_id}-${occ.date}`} style={styles.card}>
              <Text style={styles.time}>{rangeText(occ.start_time, occ.end_time, clockFormat)}</Text>
              <Text style={styles.meta}>
                {occ.adjusted
                  ? t('schedule.hoursAdjusted').replace('{planned}', hoursNumber(occ.scheduled_hours)).replace('{hours}', hoursNumber(occ.hours))
                  : t('schedule.lengthHours').replace('{hours}', hoursNumber(occ.hours))}
                {moneyLabel && occ.hourly_rate != null ? ` · ${t('payroll.perHour').replace('{amount}', formatMoney(occ.hourly_rate))}` : ''}
              </Text>
              {moneyLabel && occ.hourly_rate != null && occ.payable !== false && (
                <Text style={styles.pay}>{formatMoney(payOf?.(occ) ?? occ.hours * occ.hourly_rate)} {moneyLabel}</Text>
              )}
              {occ.repeat_pattern !== 'none' && (
                <View style={styles.badgeRow}>
                  <Ionicons name="repeat" size={13} color={COLORS.primaryLight} />
                  <Text style={styles.badgeText}>
                    {t(`schedule.repeat_${occ.repeat_pattern}`)}
                    {occ.repeat_until ? ` · ${t('schedule.until')} ${format(new Date(`${occ.repeat_until}T00:00:00`), 'd MMM yyyy', { locale: dateLocale })}` : ''}
                  </Text>
                </View>
              )}
              {occ.adjusted && (
                <View style={styles.badgeRow}>
                  <Ionicons name="calculator-outline" size={13} color={COLORS.warning} />
                  <Text style={[styles.badgeText, { color: COLORS.warning, flex: 1 }]}>
                    {t('schedule.adjustedBy').replace('{name}', occ.adjusted_by_name || '?')}
                    {occ.adjustment_reason ? `: ${occ.adjustment_reason}` : ''}
                  </Text>
                  <TouchableOpacity onPress={() => onRevert(occ)} hitSlop={8}>
                    <Text style={styles.revert}>{t('schedule.revert')}</Text>
                  </TouchableOpacity>
                </View>
              )}
              {occ.leave_conflict && (
                <View style={styles.badgeRow}>
                  <Ionicons name="alert-circle" size={13} color={COLORS.danger} />
                  <Text style={[styles.badgeText, { color: COLORS.danger }]}>{t('schedule.leaveConflict')}</Text>
                </View>
              )}
              {occ.note ? <Text style={styles.note}>{occ.note}</Text> : null}
              <View style={styles.actions}>
                {action('create-outline', t('schedule.change'), () => onEdit(occ))}
                {action('calculator-outline', t('schedule.workedHours'), () => onAdjust(occ), COLORS.warning)}
                {action('copy-outline', t('schedule.copyShort'), () => onCopy(occ))}
                {action('trash-outline', t('common.delete'), () => onDelete(occ), COLORS.danger)}
              </View>
            </View>
          ))}
          <TouchableOpacity style={styles.addAnother} onPress={onAddAnother} accessibilityRole="button">
            <Ionicons name="add-circle-outline" size={18} color={COLORS.primaryLight} />
            <Text style={s.linkText}>{t('schedule.addAnother')}</Text>
          </TouchableOpacity>
        </ScrollView>
        <TouchableOpacity style={s.cancelButton} onPress={onClose}>
          <Text style={s.cancelButtonText}>{t('common.close')}</Text>
        </TouchableOpacity>
      </View>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: withAlpha(COLORS.background, 0.7),
    borderRadius: 14,
    padding: 14,
    marginTop: 14,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  time: { color: 'white', fontSize: 22, fontWeight: '700' },
  meta: { color: COLORS.textSecondary, fontSize: 13, marginTop: 2 },
  pay: { color: COLORS.success, fontSize: 15, fontWeight: '700', marginTop: 4 },
  badgeRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8 },
  badgeText: { color: COLORS.primaryLight, fontSize: 12, fontWeight: '600' },
  revert: { color: COLORS.primary, fontSize: 12, fontWeight: '700', textDecorationLine: 'underline' },
  note: { color: COLORS.textSecondary, fontSize: 13, marginTop: 8, fontStyle: 'italic' },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 12 },
  action: {
    flexDirection: 'row', alignItems: 'center', gap: 6,
    paddingHorizontal: 12, paddingVertical: 8, borderRadius: 10,
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
  },
  actionText: { fontSize: 13, fontWeight: '600' },
  addAnother: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 16, alignSelf: 'flex-start' },
});
