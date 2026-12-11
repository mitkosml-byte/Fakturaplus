import React, { useEffect, useState } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  TextInput,
  ScrollView,
  ActivityIndicator,
  ImageBackground,
  KeyboardAvoidingView,
  Platform,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { codeFrom, isInvitationCode, isPilotCode } from '../src/utils/codes';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { InvitationCard, ScreenEnter } from '../src/components';
import type { InvitationPreview } from '../src/types';
import { COLORS, withAlpha } from '../src/theme/colors';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function JoinCompanyScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const { user, refreshUser, logout } = useAuth();
  // From an invitation's link opened while signed in (the root layout
  // sends it here): the code is already in.
  const params = useLocalSearchParams<{ code?: string }>();

  const [code, setCode] = useState(() => (typeof params.code === 'string' ? codeFrom(params.code) : ''));
  const [joining, setJoining] = useState(false);
  const [invite, setInvite] = useState<InvitationPreview | null>(null);
  const [inviteProblem, setInviteProblem] = useState<string | null>(null);

  useEffect(() => {
    setInvite(null);
    setInviteProblem(null);
    if (!isInvitationCode(code)) return;
    let current = true;
    api.lookupInvitation(code)
      .then((found) => current && setInvite(found))
      .catch((error: any) => current && setInviteProblem(error.message));
    return () => {
      current = false;
    };
  }, [code]);

  // The owner trying the link on their own phone, or a phone signed in to
  // someone else's account: said here, before anything is pressed.
  const ownCompany = !!invite && invite.company_id === user?.company_id;
  const otherEmail = !!invite?.email && !!user?.email && invite.email !== user.email.toLowerCase();
  const blocked = ownCompany || otherEmail;

  const leave = () => (router.canGoBack() ? router.back() : router.replace('/(tabs)'));

  // Signed in as someone else: out - the root layout takes the code back to
  // the login screen, which opens the sign-up or sign-in for the invited
  // email.
  const switchAccount = async () => {
    await logout();
  };

  const handleJoin = async () => {
    const trimmed = code.trim().toUpperCase();
    if (!trimmed) {
      Alert.alert(t('common.error'), t('joinCompany.enterCode'));
      return;
    }

    setJoining(true);
    try {
      const result = await api.acceptInvitation(trimmed);
      await refreshUser();
      Haptics.success();
      Toast.success(result.message);
      router.replace('/(tabs)');
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setJoining(false);
    }
  };

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={leave} style={styles.backButton}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title}>{t('joinCompany.title')}</Text>
            <View style={{ width: 40 }} />
          </View>

          <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : 'height'} style={{ flex: 1 }}>
            <ScrollView style={styles.content} keyboardShouldPersistTaps="handled">
              {invite ? (
                <InvitationCard
                  invitation={invite}
                  warning={blocked}
                  hint={ownCompany
                    ? t('invite.ownCompany')
                    : otherEmail
                      ? t('invite.otherEmail').replace('{email}', invite.email || '').replace('{current}', user?.email || '')
                      : t('invite.joinHint')}
                />
              ) : inviteProblem ? (
                <View style={styles.problem} testID="invitation-problem">
                  <Ionicons name="alert-circle-outline" size={20} color={COLORS.warning} />
                  <Text style={styles.problemText}>{t('invite.problem').replace('{problem}', inviteProblem)}</Text>
                </View>
              ) : null}
              {otherEmail && (
                <TouchableOpacity style={styles.otherAccount} onPress={switchAccount}>
                  <Ionicons name="log-out-outline" size={18} color={COLORS.primary} />
                  <Text style={styles.otherAccountText}>{t('invite.signOutToJoin')}</Text>
                </TouchableOpacity>
              )}

              <View style={styles.section}>
                <View style={styles.sectionHeader}>
                  <View style={[styles.sectionIcon, { backgroundColor: withAlpha(COLORS.primary, 0.15) }]}>
                    <Ionicons name="key" size={24} color={COLORS.primary} />
                  </View>
                  <View style={styles.sectionTitleContainer}>
                    <Text style={styles.sectionTitle}>{t('joinCompany.invitationCode')}</Text>
                    <Text style={styles.sectionSubtitle}>
                      {t('joinCompany.receiveCodeHint')}
                    </Text>
                  </View>
                </View>

                <TextInput
                  style={styles.codeInput}
                  value={code}
                  // Typed on a Bulgarian keyboard, with a space, or the whole
                  // message pasted: the code in it (utils/codes).
                  onChangeText={(v) => setCode(codeFrom(v))}
                  placeholder="ABCD1234"
                  placeholderTextColor={COLORS.textMuted}
                  autoCapitalize="characters"
                  autoCorrect={false}
                />
                {/* A pilot code brings the company into the pilot, under its agreement. */}
                {isPilotCode(code) && (
                  <Text style={styles.pilotNote}>
                    {t('joinCompany.pilotNote')}
                    <Text style={styles.pilotLink} onPress={() => router.push('/pilot-agreement')}>{t('joinCompany.pilotLink')}</Text>
                    .
                  </Text>
                )}
              </View>

              <View style={styles.infoCard}>
                <Ionicons name="information-circle" size={24} color={COLORS.textMuted} />
                <Text style={styles.infoText}>
                  {t('joinCompany.codeValidityHint')}
                </Text>
              </View>
            </ScrollView>

            <View style={styles.footer}>
              <TouchableOpacity
                style={[styles.joinButton, (joining || blocked) && styles.joinButtonDisabled]}
                onPress={handleJoin}
                disabled={joining || blocked}
              >
                {joining ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <Text style={styles.joinButtonText}>{t('joinCompany.join')}</Text>
                )}
              </TouchableOpacity>
            </View>
          </KeyboardAvoidingView>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  problem: {
    flexDirection: 'row',
    gap: 10,
    alignItems: 'flex-start',
    padding: 12,
    marginBottom: 16,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: withAlpha(COLORS.warning, 0.4),
    backgroundColor: withAlpha(COLORS.warning, 0.12),
  },
  problemText: { flex: 1, color: COLORS.textLight, fontSize: 13, lineHeight: 19 },
  otherAccount: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    alignSelf: 'flex-start',
    paddingVertical: 10,
    paddingHorizontal: 14,
    marginBottom: 16,
    borderRadius: 12,
    backgroundColor: withAlpha(COLORS.primary, 0.12),
  },
  otherAccountText: { color: COLORS.primary, fontSize: 14, fontWeight: '600' },
  pilotNote: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 19, marginTop: 10 },
  pilotLink: { color: COLORS.primary, textDecorationLine: 'underline' },
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: withAlpha(COLORS.background, 0.85) },
  container: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: 16,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.surface,
  },
  backButton: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: COLORS.surface,
    justifyContent: 'center',
    alignItems: 'center',
  },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  content: { flex: 1, padding: 16 },
  section: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 16,
    marginBottom: 16,
  },
  sectionHeader: { flexDirection: 'row', alignItems: 'center', marginBottom: 16 },
  sectionIcon: {
    width: 48,
    height: 48,
    borderRadius: 12,
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 12,
  },
  sectionTitleContainer: { flex: 1 },
  sectionTitle: { fontSize: 16, fontWeight: '600', color: 'white' },
  sectionSubtitle: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  codeInput: {
    backgroundColor: COLORS.background,
    borderRadius: 12,
    padding: 16,
    color: 'white',
    fontSize: 24,
    fontWeight: '700',
    letterSpacing: 4,
    textAlign: 'center',
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  infoCard: {
    flexDirection: 'row',
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 16,
    gap: 12,
    marginBottom: 16,
  },
  infoText: { flex: 1, fontSize: 13, color: COLORS.textMuted, lineHeight: 20 },
  footer: { padding: 16, borderTopWidth: 1, borderTopColor: COLORS.surface },
  joinButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    padding: 16,
    alignItems: 'center',
  },
  joinButtonDisabled: { opacity: 0.6 },
  joinButtonText: { color: 'white', fontSize: 16, fontWeight: '600' },
});
