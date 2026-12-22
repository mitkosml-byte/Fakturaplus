import React from 'react';
import { View, Text, StyleSheet } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { COLORS, withAlpha } from '../theme/colors';
import { useLanguageStore, useTranslation } from '../i18n';
import { getRoleName } from '../utils/roles';
import type { InvitationPreview } from '../types';

/** Whose invitation a link is - the company, the role, the person it is
 * for - said before anything is typed, with what to do next. */
export function InvitationCard({ invitation, hint, warning }: {
  invitation: InvitationPreview;
  hint?: string;
  warning?: boolean;
}) {
  const { t } = useTranslation();
  const { language } = useLanguageStore();
  const role = t('invite.role').replace('{role}', getRoleName(invitation.role, language));
  return (
    <View style={styles.card} testID="invitation-card">
      <View style={styles.icon}>
        <Ionicons name="mail-open-outline" size={22} color={COLORS.primary} />
      </View>
      <View style={styles.body}>
        <Text style={styles.title}>{t('invite.from').replace('{company}', invitation.company_name)}</Text>
        <Text style={styles.line}>{invitation.name ? `${invitation.name} · ${role}` : role}</Text>
        {hint ? <Text style={[styles.hint, warning && styles.warning]}>{hint}</Text> : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    flexDirection: 'row',
    gap: 12,
    padding: 14,
    marginBottom: 16,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.35),
    backgroundColor: withAlpha(COLORS.primary, 0.12),
  },
  icon: {
    width: 38,
    height: 38,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: withAlpha(COLORS.primary, 0.15),
  },
  body: { flex: 1, minWidth: 0 },
  title: { color: 'white', fontSize: 16, fontWeight: '700' },
  line: { color: COLORS.textSecondary, fontSize: 13, marginTop: 2 },
  hint: { color: COLORS.textLight, fontSize: 13, lineHeight: 19, marginTop: 8 },
  warning: { color: COLORS.warning },
});
