import React from 'react';
import { View, Text, StyleSheet, TouchableOpacity, ScrollView, KeyboardAvoidingView, Platform } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { EmailVerifyCard } from '../src/components/home/EmailVerifyCard';
import { useAuth } from '../src/contexts/AuthContext';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';

// One who signed up with a team's invitation while the program sends email:
// in no company until the code sent to their email is in (backend
// register_user) - so this is all they see (the root layout keeps them
// here), and with the code they are in the team.
export default function ConfirmEmailScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const { user, logout, refreshUser } = useAuth();
  // With email switched off meanwhile there is no code to type: asking who
  // is signed in takes the invitation up (backend get_me).
  const noCodeToType = !!user && user.email_verified !== false;

  return (
    <View style={styles.background}>
      <AmbientGlow />
      <SafeAreaView style={styles.container} edges={['top', 'bottom']}>
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : 'height'} style={{ flex: 1 }}>
          <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
            <View style={styles.icon}>
              <Ionicons name="mail-open-outline" size={34} color={COLORS.primary} />
            </View>
            <Text style={styles.title}>{t('confirmEmail.title')}</Text>
            <Text style={styles.text}>{t('confirmEmail.text')}</Text>
            {user ? <EmailVerifyCard onJoined={() => router.replace('/(tabs)')} /> : null}
            {noCodeToType && (
              <TouchableOpacity style={styles.continueButton} onPress={() => refreshUser()} accessibilityRole="button">
                <Text style={styles.continueText}>{t('confirmEmail.continue')}</Text>
              </TouchableOpacity>
            )}
            <TouchableOpacity style={styles.signOut} onPress={() => logout()} accessibilityRole="button">
              <Ionicons name="log-out-outline" size={18} color={COLORS.textSecondary} />
              <Text style={styles.signOutText}>{t('confirmEmail.signOut')}</Text>
            </TouchableOpacity>
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>
    </View>
  );
}

const styles = StyleSheet.create({
  background: { flex: 1, backgroundColor: COLORS.background },
  container: { flex: 1 },
  content: { flexGrow: 1, justifyContent: 'center', padding: 20, gap: 14 },
  icon: {
    alignSelf: 'center',
    width: 68,
    height: 68,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: withAlpha(COLORS.primary, 0.15),
  },
  title: { color: 'white', fontSize: 22, fontWeight: '700', textAlign: 'center' },
  text: { color: COLORS.textSecondary, fontSize: 15, lineHeight: 22, textAlign: 'center', marginBottom: 6 },
  continueButton: { backgroundColor: COLORS.primary, borderRadius: 14, paddingVertical: 14, alignItems: 'center' },
  continueText: { color: 'white', fontSize: 16, fontWeight: '600' },
  signOut: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, paddingVertical: 12 },
  signOutText: { color: COLORS.textSecondary, fontSize: 14 },
});
