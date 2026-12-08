import React, { useEffect, useState } from 'react';
import { ActivityIndicator, StyleSheet, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { format } from 'date-fns/format';
import { api } from '../../services/api';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { formatMoney } from '../../utils/money';
import { Alert } from '../../utils/alert';
import type { PilotAnswer, PilotStatus } from '../../types';

const ANSWERS: PilotAnswer[] = ['yes', 'maybe', 'no'];

// The closed pilot's early signal: from the sixth week its owner is asked
// whether they will go on at the founders' price. On Home until answered;
// the thanks stays for this visit. The answer binds no one.
export function PilotQuestionCard() {
  const { hasPermission, user } = useAuth();
  const { t, dateLocale } = useTranslation();
  const canAnswer = hasPermission('manage_billing');
  const [status, setStatus] = useState<PilotStatus | null>(null);
  const [note, setNote] = useState('');
  const [sending, setSending] = useState<PilotAnswer | null>(null);
  const [thanked, setThanked] = useState(false);

  useEffect(() => {
    if (!canAnswer) return undefined;
    let alive = true;
    api.getPilotStatus()
      .then((next) => { if (alive) setStatus(next); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, [canAnswer, user?.company_id]);

  if (thanked) {
    return (
      <View style={styles.card}>
        <View style={styles.header}>
          <Ionicons name="heart" size={18} color={COLORS.primary} />
          <Text style={styles.title}>{t('pilot.question.thanksTitle')}</Text>
        </View>
        <Text style={styles.text}>{t('pilot.question.thanks')}</Text>
      </View>
    );
  }
  if (!status?.in_pilot || !status.ask || !status.until) return null;

  const answer = async (value: PilotAnswer) => {
    setSending(value);
    try {
      setStatus(await api.answerPilot(value, note.trim() || undefined));
      setThanked(true);
    } catch (error: any) {
      Alert.alert(t('common.error'), error?.message || '');
    } finally {
      setSending(null);
    }
  };

  const body = t('pilot.question.body')
    .replace('{date}', format(new Date(status.until), 'd MMMM', { locale: dateLocale }))
    .replace('{price}', formatMoney(status.price_eur ?? 0))
    .replace('{months}', String(status.months ?? 12));

  return (
    <View style={styles.card}>
      <View style={styles.header}>
        <Ionicons name="rocket-outline" size={20} color={COLORS.primary} />
        <Text style={styles.title}>{t('pilot.question.title')}</Text>
      </View>
      <Text style={styles.text}>{body}</Text>
      <TextInput
        style={styles.note}
        value={note}
        onChangeText={setNote}
        placeholder={t('pilot.question.notePlaceholder')}
        placeholderTextColor={COLORS.textMuted}
        maxLength={500}
        multiline
      />
      <View style={styles.answers}>
        {ANSWERS.map((value) => (
          <TouchableOpacity
            key={value}
            style={[styles.answer, value === 'yes' && styles.answerYes]}
            onPress={() => answer(value)}
            disabled={sending !== null}
            accessibilityRole="button"
          >
            {sending === value
              ? <ActivityIndicator size="small" color="white" />
              : <Text style={styles.answerText}>{t(`pilot.answer.${value}`)}</Text>}
          </TouchableOpacity>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.45),
    paddingHorizontal: 16,
    paddingVertical: 14,
    marginBottom: 16,
    gap: 10,
  },
  header: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { flex: 1, color: 'white', fontSize: 16, fontWeight: '700' },
  text: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 19 },
  note: {
    backgroundColor: withAlpha(COLORS.background, 0.6),
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: 'white',
    fontSize: 14,
    minHeight: 44,
    maxHeight: 100,
  },
  answers: { flexDirection: 'row', gap: 8 },
  answer: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 42,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.5),
    paddingHorizontal: 8,
  },
  answerYes: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  answerText: { color: 'white', fontSize: 14, fontWeight: '700' },
});
