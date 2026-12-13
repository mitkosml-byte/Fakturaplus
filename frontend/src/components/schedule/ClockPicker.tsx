// A time picked by taps - the hour, then the minutes - the same on every
// phone and computer. The browser's own time field followed the phone's
// settings: on many phones it asked in AM/PM while the schedule showed 24
// hours. Here the person chooses: 24 hours (as in Bulgaria) or 12 with
// AM/PM, kept with their account.
//
// A new hour starts at :00 - a round hour is ready as it is, nothing more
// to tap; the minutes are the next step, only when needed. Before, a new
// hour kept the minutes of the time before it (08:45, then 12 - 12:45).
import React, { useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet } from 'react-native';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import type { ClockFormat } from '../../types';
import { clockText, fromTwelveHour, parseClock, toClock, twelveHour } from '../../utils/clock';

type Props = {
  value: string; // "HH:MM", 24 hours
  format: ClockFormat;
  onChange: (value: string) => void;
  onFormatChange: (format: ClockFormat) => void;
  // An hour was picked: the minutes are the next step (to be brought into view).
  onHourPicked?: () => void;
  // Which time this is ("Начало") - shown with its value at the top, where
  // the field itself may be scrolled out of sight on a small phone.
  label?: string;
};

const MINUTES = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55];
const HOURS_24 = Array.from({ length: 24 }, (_, i) => i);
const HOURS_12 = [12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];

export function ClockPicker({ value, format, onChange, onFormatChange, onHourPicked, label }: Props) {
  const { t } = useTranslation();
  const [hour, minute] = parseClock(value) || [9, 0];
  const { hour12, pm } = twelveHour(hour);
  // The hour picked: the minutes are offered next.
  const [minutesNext, setMinutesNext] = useState(false);

  const pickHour = (next: number) => {
    onChange(toClock(next, 0));
    setMinutesNext(true);
    onHourPicked?.();
  };
  // Morning or afternoon changes the hour, not the minutes.
  const pickHalf = (afternoon: boolean) => onChange(toClock(fromTwelveHour(hour12, afternoon), minute));
  const pickMinute = (next: number) => {
    onChange(toClock(hour, next));
    setMinutesNext(false);
  };

  return (
    <View style={styles.wrap}>
      <View style={styles.formatRow}>
        {label ? (
          <Text style={styles.valueLabel}>{label}: {clockText(value, format)}</Text>
        ) : (
          <Text style={styles.sectionLabel}>{t('schedule.clockHour')}</Text>
        )}
        <View style={styles.segment}>
          {(['24h', '12h'] as ClockFormat[]).map((f) => (
            <TouchableOpacity
              key={f}
              style={[styles.segmentItem, format === f && styles.segmentItemActive]}
              onPress={() => onFormatChange(f)}
              accessibilityRole="button"
              accessibilityState={{ selected: format === f }}
              accessibilityLabel={t(f === '24h' ? 'schedule.clock24' : 'schedule.clock12')}
            >
              <Text style={[styles.segmentText, format === f && styles.segmentTextActive]}>
                {t(f === '24h' ? 'schedule.clock24' : 'schedule.clock12')}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      </View>

      {format === '12h' && (
        <View style={styles.ampmRow}>
          {[false, true].map((afternoon) => (
            <TouchableOpacity
              key={afternoon ? 'pm' : 'am'}
              style={[styles.ampm, pm === afternoon && styles.cellActive]}
              onPress={() => pickHalf(afternoon)}
              accessibilityRole="button"
              accessibilityState={{ selected: pm === afternoon }}
              accessibilityLabel={afternoon ? 'PM' : 'AM'}
            >
              <Text style={[styles.cellText, pm === afternoon && styles.cellTextActive]}>
                {afternoon ? t('schedule.clockPm') : t('schedule.clockAm')}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      )}

      <View style={styles.grid}>
        {(format === '24h' ? HOURS_24 : HOURS_12).map((h) => {
          const active = format === '24h' ? h === hour : h === hour12;
          const label = format === '24h' ? String(h).padStart(2, '0') : String(h);
          return (
            <TouchableOpacity
              key={h}
              style={[styles.cell, active && styles.cellActive]}
              onPress={() => pickHour(format === '24h' ? h : fromTwelveHour(h, pm))}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              accessibilityLabel={`${t('schedule.clockHour')} ${label}`}
            >
              <Text style={[styles.cellText, active && styles.cellTextActive]}>{label}</Text>
            </TouchableOpacity>
          );
        })}
      </View>

      {/* The minutes: the next step once an hour is picked - :00 is already set. */}
      <View style={[styles.minutesBox, minutesNext && styles.minutesBoxNext]}>
        <Text style={[styles.sectionLabel, minutesNext && styles.sectionLabelNext]}>
          {minutesNext ? t('schedule.clockMinutesNext') : t('schedule.clockMinutes')}
        </Text>
        <View style={[styles.grid, { marginTop: 8 }]}>
          {MINUTES.map((m) => {
            const active = m === minute;
            const label = `:${String(m).padStart(2, '0')}`;
            return (
              <TouchableOpacity
                key={m}
                style={[styles.cell, active && styles.cellActive]}
                onPress={() => pickMinute(m)}
                accessibilityRole="button"
                accessibilityState={{ selected: active }}
                accessibilityLabel={`${t('schedule.clockMinutes')} ${String(m).padStart(2, '0')}`}
              >
                <Text style={[styles.cellText, active && styles.cellTextActive]}>{label}</Text>
              </TouchableOpacity>
            );
          })}
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    backgroundColor: withAlpha(COLORS.background, 0.6),
    borderRadius: 14,
    padding: 12,
    marginTop: 8,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  formatRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 },
  sectionLabel: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '600' },
  sectionLabelNext: { color: COLORS.primaryLight },
  valueLabel: { color: 'white', fontSize: 15, fontWeight: '700' },
  segment: { flexDirection: 'row', backgroundColor: COLORS.surface, borderRadius: 10, padding: 2 },
  segmentItem: { paddingVertical: 5, paddingHorizontal: 10, borderRadius: 8 },
  segmentItemActive: { backgroundColor: COLORS.primary },
  segmentText: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '600' },
  segmentTextActive: { color: 'white' },
  ampmRow: { flexDirection: 'row', gap: 8, marginBottom: 8 },
  ampm: {
    flex: 1, paddingVertical: 8, borderRadius: 10, alignItems: 'center',
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
  },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  minutesBox: {
    marginTop: 10,
    marginHorizontal: -6,
    paddingHorizontal: 6,
    paddingVertical: 6,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: 'transparent',
  },
  minutesBoxNext: { borderColor: withAlpha(COLORS.primary, 0.7), backgroundColor: withAlpha(COLORS.primary, 0.08) },
  cell: {
    flexBasis: '14.5%', flexGrow: 1, paddingVertical: 9, borderRadius: 10, alignItems: 'center',
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
  },
  cellActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  cellText: { color: 'white', fontSize: 15, fontWeight: '600' },
  cellTextActive: { color: 'white' },
});
