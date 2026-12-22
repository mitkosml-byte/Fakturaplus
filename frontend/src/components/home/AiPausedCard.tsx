import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useAuth } from '../../contexts/AuthContext';
import { useTranslation } from '../../i18n';
import { COLORS, withAlpha } from '../../theme/colors';
import { usePilotStatus } from '../../queries/usePilotStatus';

// While the owner of the program has the pilot's AI paused, its companies
// learn it on Home - not only by trying a scan.
export function AiPausedCard() {
  const { user } = useAuth();
  const { t } = useTranslation();
  const { data: status } = usePilotStatus(user?.company_id);
  if (!status?.in_pilot || !status.ai_paused) return null;

  return (
    <View style={styles.card} accessibilityRole="alert">
      <View style={styles.header}>
        <Ionicons name="pause-circle" size={20} color={COLORS.warning} />
        <Text style={styles.title}>{t('pilot.paused.title')}</Text>
      </View>
      <Text style={styles.text}>{t('pilot.paused.text')}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.warning, 0.55),
    paddingHorizontal: 16,
    paddingVertical: 14,
    marginBottom: 16,
    gap: 8,
  },
  header: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  title: { flex: 1, color: 'white', fontSize: 16, fontWeight: '700' },
  text: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 19 },
});
