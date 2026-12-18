import React from 'react';
import { StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { formatMoney } from '../../utils/money';
import { usePlanStatus } from '../../queries/usePlanStatus';

const ENDING_DAYS = 14;

// The pilot's end on Home: read-only, for everyone in the company, once the
// owner of the program has switched it on; and for the owner, in the last
// two weeks and after, the founders' offer - only while it can be paid.
export function PlanCard() {
  const { user } = useAuth();
  const router = useRouter();
  const { t } = useTranslation();
  const { data: status } = usePlanStatus(user?.company_id);
  if (!status?.in_pilot) return null;

  const offer = status.founder;
  const unpaid = !status.paid_until;
  const showOffer = !status.read_only && status.can_buy && status.billing && offer.open && unpaid
    && (status.lapsed || status.pilot_days_left <= ENDING_DAYS);
  if (!status.read_only && !showOffer) return null;

  const days = status.pilot_days_left;
  const title = status.read_only
    ? t('plans.home.readOnlyTitle')
    : status.lapsed
      ? t('plans.home.endedTitle')
      : days <= 0
        ? t('plans.home.endingTitleToday')
        : days === 1
          ? t('plans.home.endingTitleOne')
          : t('plans.home.endingTitle').replace('{days}', String(days));
  const text = status.read_only
    ? `${t('plans.home.readOnlyText')}${status.can_buy ? '' : ` ${t('plans.home.askOwner')}`}`
    : t('plans.home.offer')
        .replace('{credits}', String(offer.credits))
        .replace('{price}', formatMoney(offer.price_eur));
  const tone = status.read_only ? COLORS.warning : COLORS.primary;

  return (
    <View style={[styles.card, { borderColor: withAlpha(tone, 0.55) }]} accessibilityRole={status.read_only ? 'alert' : undefined}>
      <View style={styles.header}>
        <Ionicons name={status.read_only ? 'lock-closed' : 'ribbon'} size={18} color={tone} />
        <Text style={styles.title}>{title}</Text>
      </View>
      <Text style={styles.text}>{text}</Text>
      <TouchableOpacity style={[styles.button, { backgroundColor: tone }]} onPress={() => router.push('/plans')}>
        <Text style={styles.buttonText}>{t('plans.home.button')}</Text>
      </TouchableOpacity>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    borderWidth: 1,
    paddingHorizontal: 16,
    paddingVertical: 14,
    marginBottom: 16,
    gap: 8,
  },
  header: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { flex: 1, color: 'white', fontSize: 16, fontWeight: '700' },
  text: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 19 },
  button: { alignSelf: 'flex-start', borderRadius: 10, paddingHorizontal: 14, paddingVertical: 9, marginTop: 2 },
  buttonText: { color: 'white', fontSize: 13, fontWeight: '700' },
});
