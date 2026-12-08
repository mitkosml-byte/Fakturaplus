import React, { useEffect, useState } from 'react';
import {
  View, Text, StyleSheet, ActivityIndicator, TouchableOpacity, Platform,
  ImageBackground, Image, TextInput, KeyboardAvoidingView, ScrollView
} from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { format } from 'date-fns/format';
import { useAuth } from '../src/contexts/AuthContext';
import { Ionicons } from '@expo/vector-icons';
import { Alert } from '../src/utils/alert';
import { LinearGradient } from 'expo-linear-gradient';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { useLanguageStore, useTranslation } from '../src/i18n';
import { api } from '../src/services/api';
import { setStoredToken, cookieOnlySession, keepTokenSession } from '../src/utils/tokenStorage';
import { COLORS, withAlpha } from '../src/theme/colors';
import type { LoginChallenge, LoginSession } from '../src/types';
import { isPilotCode } from '../src/utils/pilot';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function LoginScreen() {
  const { isLoading, isAuthenticated, setUser } = useAuth();
  const router = useRouter();
  const [isProcessing, setIsProcessing] = useState(false);
  const { language, setLanguage, loadLanguage } = useLanguageStore();
  const { t, dateLocale } = useTranslation();
  // A code from a shared link (/login?code=...) opens the sign-up with it.
  const params = useLocalSearchParams<{ code?: string }>();

  // Email/Password form state
  const [authMode, setAuthMode] = useState<'login' | 'register'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  // Optional invitation code, shown only on registration - lets someone
  // who was invited to a company join it directly on signup instead of
  // landing in their own auto-created company with no obvious way back
  // (the only other entry point is buried in Профил > Фирма > "Присъедини
  // се по покана").
  const [showInviteCode, setShowInviteCode] = useState(false);
  const [inviteCode, setInviteCode] = useState('');
  // While the pilot is closed, a new account needs a code: said before
  // anything is typed, with the code's field open.
  const [inviteOnly, setInviteOnly] = useState(false);
  // The second step at login, for an account that turned it on: the
  // password was right and the login now waits for the code.
  const [challenge, setChallenge] = useState<LoginChallenge | null>(null);
  const [code, setCode] = useState('');
  const [useRecoveryCode, setUseRecoveryCode] = useState(false);

  useEffect(() => {
    loadLanguage();
    api.getSignUpMode().then((mode) => setInviteOnly(mode.invite_only)).catch(() => undefined);
  }, []);

  useEffect(() => {
    const fromLink = typeof params.code === 'string' ? params.code.toUpperCase().replace(/\s/g, '').slice(0, 8) : '';
    if (!fromLink) return;
    setAuthMode('register');
    setShowInviteCode(true);
    setInviteCode(fromLink);
  }, [params.code]);

  const handleEmailAuth = async () => {
    if (!email.trim()) {
      Alert.alert(t('common.error'), t('login.enterEmail'));
      return;
    }
    if (!password.trim()) {
      Alert.alert(t('common.error'), t('login.enterPassword'));
      return;
    }
    if (authMode === 'register' && !name.trim()) {
      Alert.alert(t('common.error'), t('login.enterName'));
      return;
    }

    setIsProcessing(true);
    try {
      if (authMode === 'register') {
        const result = await api.register(email.trim(), password, name.trim(), inviteCode.trim() || undefined);
        await keepSession(result);
        // The account already exists and is logged in at this point - an
        // invalid/expired code (invite_error) doesn't undo that, it just
        // means they landed in their own new company instead of the
        // inviter's. Say so, but don't block sign-up over it.
        if (inviteCode.trim() && result.invite_error) {
          Alert.alert(
            t('login.codeDidntWork'),
            result.invite_error + '\n\n' + t('login.accountCreatedTryAgain')
          );
        } else if (result.user.invite_pending) {
          // A good invitation waits for the email's code (P1-7).
          Alert.alert(t('verifyEmail.title'), t('login.confirmEmailFirst').replace('{email}', result.user.email));
        } else if (result.pilot_until) {
          Alert.alert(
            t('login.pilotWelcomeTitle'),
            t('login.pilotWelcomeBody').replace('{date}', format(new Date(result.pilot_until), 'd MMMM yyyy', { locale: dateLocale })),
          );
        }
        setUser(result.user);
      } else {
        const result = await api.login(email.trim(), password);
        if ('two_factor_required' in result) {
          setChallenge(result);
          setCode('');
          setUseRecoveryCode(result.method === 'email' && result.code_sent === false);
          return;
        }
        await keepSession(result);
        setUser(result.user);
      }
      // The root layout's auth guard navigates to /(tabs) once
      // isAuthenticated flips true - no manual navigation needed here.
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setIsProcessing(false);
    }
  };

  const keepSession = async (session: LoginSession) => {
    if (cookieOnlySession()) {
      // The session should now be in the server's cookie; where it is not
      // (something in between dropped the cookie), the token is used.
      try {
        await api.getMe();
        return;
      } catch {
        keepTokenSession();
      }
    }
    api.setToken(session.session_token);
    // Persist the token so the session survives a reload/app restart -
    // checkAuth() on the next app boot reads it back to restore login.
    await setStoredToken(session.session_token);
  };

  const handleSecondStep = async () => {
    if (!challenge) return;
    if (!code.trim()) {
      Alert.alert(t('common.error'), t('login.enterCode'));
      return;
    }
    setIsProcessing(true);
    try {
      const session = await api.loginSecondStep(challenge.challenge_token, code.trim());
      await keepSession(session);
      setChallenge(null);
      setUser(session.user);
    } catch (error: any) {
      setCode('');
      Alert.alert(t('common.error'), error.message);
    } finally {
      setIsProcessing(false);
    }
  };

  const backToLogin = () => {
    setChallenge(null);
    setCode('');
    setUseRecoveryCode(false);
  };

  if (isLoading || isProcessing) {
    return (
      <View style={styles.loadingContainer}>
        <ActivityIndicator size="large" color={COLORS.primary} />
        <Text style={styles.loadingText}>{t('common.loading')}</Text>
      </View>
    );
  }

  return (
    <ImageBackground 
      source={{ uri: BACKGROUND_IMAGE }} 
      style={styles.container}
      resizeMode="cover"
    >
      <LinearGradient
        colors={[withAlpha(COLORS.background, 0.85), withAlpha(COLORS.surface, 0.75), withAlpha(COLORS.background, 0.9)]}
        style={styles.gradient}
      >
        <AmbientGlow />
        <KeyboardAvoidingView 
          behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
          style={{ flex: 1 }}
        >
          <ScrollView contentContainerStyle={styles.scrollContent} keyboardShouldPersistTaps="handled">
            {/* Language Selector */}
            <View style={styles.languageSelector}>
              <TouchableOpacity 
                style={[styles.langButton, language === 'bg' && styles.langButtonActive]}
                onPress={() => setLanguage('bg')}
              >
                <Text style={[styles.langButtonText, language === 'bg' && styles.langButtonTextActive]}>🇧🇬 BG</Text>
              </TouchableOpacity>
              <TouchableOpacity 
                style={[styles.langButton, language === 'en' && styles.langButtonActive]}
                onPress={() => setLanguage('en')}
              >
                <Text style={[styles.langButtonText, language === 'en' && styles.langButtonTextActive]}>🇬🇧 EN</Text>
              </TouchableOpacity>
            </View>

            <View style={styles.content}>
              <View style={styles.logoContainer}>
                <Image 
                  source={require('../assets/images/logo.png')} 
                  style={styles.logo}
                  resizeMode="contain"
                />
                <Text style={styles.title}>Фактура+</Text>
                <Text style={styles.subtitle}>{t('login.title')}</Text>
              </View>

              {challenge ? (
                <View style={styles.formContainer}>
                  <View style={styles.secondStepHeader}>
                    <Ionicons name="shield-checkmark-outline" size={26} color={COLORS.primary} />
                    <Text style={styles.secondStepTitle}>{t('login.twoFactorTitle')}</Text>
                  </View>
                  <Text style={styles.secondStepText}>
                    {challenge.method === 'totp'
                      ? t('login.twoFactorApp')
                      : challenge.code_sent === false
                        ? t('login.twoFactorEmailFailed')
                        : t('login.twoFactorEmail')}
                  </Text>
                  <View style={styles.inputContainer}>
                    <Ionicons name={useRecoveryCode ? 'key-outline' : 'keypad-outline'} size={20} color={COLORS.textMuted} style={styles.inputIcon} />
                    <TextInput
                      key={useRecoveryCode ? 'recovery' : 'code'}
                      style={[styles.input, !!code && styles.codeInput]}
                      placeholder={useRecoveryCode ? 'XXXX-XXXX' : t('login.twoFactorPlaceholder')}
                      placeholderTextColor={COLORS.textMuted}
                      value={code}
                      onChangeText={(v) => setCode(useRecoveryCode ? v.toUpperCase() : v.replace(/\D/g, ''))}
                      keyboardType={useRecoveryCode ? 'default' : 'number-pad'}
                      autoCapitalize="characters"
                      autoCorrect={false}
                      textContentType="oneTimeCode"
                      autoComplete="one-time-code"
                      maxLength={useRecoveryCode ? 9 : 6}
                      autoFocus
                      onSubmitEditing={handleSecondStep}
                    />
                  </View>
                  {!useRecoveryCode && (
                    <TouchableOpacity onPress={() => { setUseRecoveryCode(true); setCode(''); }} style={styles.inviteCodeToggle}>
                      <Ionicons name="key-outline" size={16} color={COLORS.primary} />
                      <Text style={styles.inviteCodeToggleText}>{t('login.twoFactorRecoveryHint')}</Text>
                    </TouchableOpacity>
                  )}
                  <TouchableOpacity style={styles.emailButton} onPress={handleSecondStep}>
                    <Text style={styles.emailButtonText}>{t('login.confirmCode')}</Text>
                  </TouchableOpacity>
                  <TouchableOpacity onPress={backToLogin} style={styles.backToLogin}>
                    <Text style={styles.forgotPasswordText}>{t('login.backToLogin')}</Text>
                  </TouchableOpacity>
                </View>
              ) : (<>
              {/* Auth Mode Toggle */}
              <View style={styles.authToggle}>
                <TouchableOpacity 
                  style={[styles.authToggleButton, authMode === 'login' && styles.authToggleButtonActive]}
                  onPress={() => setAuthMode('login')}
                >
                  <Text style={[styles.authToggleText, authMode === 'login' && styles.authToggleTextActive]}>
                    {t('login.loginTab')}
                  </Text>
                </TouchableOpacity>
                <TouchableOpacity 
                  style={[styles.authToggleButton, authMode === 'register' && styles.authToggleButtonActive]}
                  onPress={() => setAuthMode('register')}
                >
                  <Text style={[styles.authToggleText, authMode === 'register' && styles.authToggleTextActive]}>
                    {t('login.registerTab')}
                  </Text>
                </TouchableOpacity>
              </View>

              {/* Email/Password Form */}
              <View style={styles.formContainer}>
                {authMode === 'register' && (
                  <View style={styles.inputContainer}>
                    <Ionicons name="person-outline" size={20} color={COLORS.textMuted} style={styles.inputIcon} />
                    <TextInput
                      style={styles.input}
                      placeholder={t('login.namePlaceholder')}
                      placeholderTextColor={COLORS.textMuted}
                      value={name}
                      onChangeText={setName}
                      autoCapitalize="words"
                      textContentType="name"
                      autoComplete="name"
                    />
                  </View>
                )}
                
                <View style={styles.inputContainer}>
                  <Ionicons name="mail-outline" size={20} color={COLORS.textMuted} style={styles.inputIcon} />
                  <TextInput
                    style={styles.input}
                    placeholder={t('login.emailPlaceholder')}
                    placeholderTextColor={COLORS.textMuted}
                    value={email}
                    onChangeText={setEmail}
                    keyboardType="email-address"
                    autoCapitalize="none"
                    textContentType="username"
                    autoComplete="email"
                  />
                </View>

                <View style={styles.inputContainer}>
                  <Ionicons name="lock-closed-outline" size={20} color={COLORS.textMuted} style={styles.inputIcon} />
                  <TextInput
                    style={styles.input}
                    placeholder={t('login.passwordPlaceholder')}
                    placeholderTextColor={COLORS.textMuted}
                    value={password}
                    onChangeText={setPassword}
                    secureTextEntry={!showPassword}
                    textContentType={authMode === 'register' ? 'newPassword' : 'password'}
                    autoComplete={authMode === 'register' ? 'new-password' : 'password'}
                  />
                  <TouchableOpacity onPress={() => setShowPassword(!showPassword)}>
                    <Ionicons name={showPassword ? 'eye-off-outline' : 'eye-outline'} size={20} color={COLORS.textMuted} />
                  </TouchableOpacity>
                </View>

                {authMode === 'login' && (
                  <TouchableOpacity onPress={() => router.push('/forgot-password')} style={styles.forgotPasswordLink}>
                    <Text style={styles.forgotPasswordText}>
                      {t('login.forgotPassword')}
                    </Text>
                  </TouchableOpacity>
                )}

                {authMode === 'login' && (
                  <TouchableOpacity onPress={() => setAuthMode('register')} style={styles.newUserHint}>
                    <Ionicons name="information-circle-outline" size={16} color={COLORS.primary} />
                    <Text style={styles.newUserHintText}>
                      {t('login.newUserHint')}
                    </Text>
                  </TouchableOpacity>
                )}

                {authMode === 'register' && inviteOnly && (
                  <Text style={styles.inviteOnlyHint}>{t('login.inviteOnlyHint')}</Text>
                )}

                {authMode === 'register' && !showInviteCode && !inviteOnly && (
                  <TouchableOpacity onPress={() => setShowInviteCode(true)} style={styles.inviteCodeToggle}>
                    <Ionicons name="key-outline" size={16} color={COLORS.primary} />
                    <Text style={styles.inviteCodeToggleText}>
                      {t('login.haveInviteCode')}
                    </Text>
                  </TouchableOpacity>
                )}

                {authMode === 'register' && (showInviteCode || inviteOnly) && (
                  <View style={styles.inputContainer}>
                    <Ionicons name="key-outline" size={20} color={COLORS.textMuted} style={styles.inputIcon} />
                    <TextInput
                      style={styles.input}
                      placeholder={inviteOnly ? t('login.inviteCodeRequiredPlaceholder') : t('login.inviteCodePlaceholder')}
                      placeholderTextColor={COLORS.textMuted}
                      value={inviteCode}
                      onChangeText={(v) => setInviteCode(v.toUpperCase())}
                      autoCapitalize="characters"
                      autoCorrect={false}
                      maxLength={8}
                    />
                  </View>
                )}

                <TouchableOpacity style={styles.emailButton} onPress={handleEmailAuth}>
                  <Text style={styles.emailButtonText}>
                    {authMode === 'login' ? t('login.loginTab') : t('login.registerTab')}
                  </Text>
                </TouchableOpacity>

                {/* What signing up accepts - with a pilot code, the pilot agreement too. */}
                {authMode === 'register' && (
                  <Text style={styles.acceptText}>
                    {t('login.acceptPrefix')}
                    <Text style={styles.acceptLink} onPress={() => router.push('/terms-of-service')}>{t('login.acceptTerms')}</Text>
                    {t('login.acceptAnd')}
                    <Text style={styles.acceptLink} onPress={() => router.push('/privacy-policy')}>{t('login.acceptPrivacy')}</Text>
                    {isPilotCode(inviteCode) ? (
                      <>
                        {t('login.acceptPilotPrefix')}
                        <Text style={styles.acceptLink} onPress={() => router.push('/pilot-agreement')}>{t('login.acceptPilot')}</Text>
                      </>
                    ) : null}
                    .
                  </Text>
                )}
              </View>
              </>)}

              {/* Legal Links */}
              <View style={styles.legalLinks}>
                <TouchableOpacity onPress={() => router.push('/privacy-policy')}>
                  <Text style={styles.legalLink}>
                    {t('login.privacyPolicy')}
                  </Text>
                </TouchableOpacity>
                <Text style={styles.legalDot}>•</Text>
                <TouchableOpacity onPress={() => router.push('/terms-of-service')}>
                  <Text style={styles.legalLink}>
                    {t('login.terms')}
                  </Text>
                </TouchableOpacity>
              </View>
            </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </LinearGradient>
    </ImageBackground>
  );
}

function FeatureItem({ icon, text }: { icon: string; text: string }) {
  return (
    <View style={styles.featureItem}>
      <View style={styles.featureIcon}>
        <Ionicons name={icon as any} size={20} color={COLORS.primary} />
      </View>
      <Text style={styles.featureText}>{text}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  gradient: {
    flex: 1,
  },
  scrollContent: {
    flexGrow: 1,
    paddingTop: 60,
  },
  languageSelector: {
    flexDirection: 'row',
    alignSelf: 'flex-end',
    marginRight: 20,
    marginBottom: 20,
    backgroundColor: withAlpha(COLORS.surface, 0.9),
    borderRadius: 12,
    padding: 4,
  },
  langButton: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 8,
  },
  langButtonActive: {
    backgroundColor: COLORS.primary,
  },
  langButtonText: {
    color: COLORS.textSecondary,
    fontSize: 14,
    fontWeight: '600',
  },
  langButtonTextActive: {
    color: 'white',
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: COLORS.background,
  },
  loadingText: {
    color: COLORS.textSecondary,
    marginTop: 16,
    fontSize: 16,
  },
  content: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: 24,
    paddingBottom: 40,
  },
  logoContainer: {
    alignItems: 'center',
    marginBottom: 32,
  },
  logo: {
    width: 100,
    height: 100,
    marginBottom: 12,
  },
  title: {
    fontSize: 36,
    fontWeight: 'bold',
    color: 'white',
    marginBottom: 4,
  },
  subtitle: {
    fontSize: 16,
    color: COLORS.textSecondary,
  },
  authToggle: {
    flexDirection: 'row',
    backgroundColor: withAlpha(COLORS.surface, 0.8),
    borderRadius: 12,
    padding: 4,
    marginBottom: 20,
    width: '100%',
    maxWidth: 300,
  },
  authToggleButton: {
    flex: 1,
    paddingVertical: 12,
    borderRadius: 8,
    alignItems: 'center',
  },
  authToggleButtonActive: {
    backgroundColor: COLORS.primary,
  },
  authToggleText: {
    fontSize: 14,
    fontWeight: '600',
    color: COLORS.textMuted,
  },
  authToggleTextActive: {
    color: 'white',
  },
  formContainer: {
    width: '100%',
    maxWidth: 300,
    marginBottom: 20,
  },
  inputContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: withAlpha(COLORS.surface, 0.8),
    borderRadius: 12,
    paddingHorizontal: 16,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  inputIcon: {
    marginRight: 12,
  },
  forgotPasswordLink: {
    alignItems: 'flex-end',
    marginBottom: 12,
  },
  forgotPasswordText: {
    color: COLORS.primary,
    fontSize: 13,
    fontWeight: '500',
  },
  newUserHint: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    marginBottom: 16,
    padding: 8,
  },
  newUserHintText: {
    color: COLORS.primary,
    fontSize: 13,
    fontWeight: '500',
    textAlign: 'center',
  },
  inviteCodeToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginBottom: 12,
    paddingVertical: 4,
  },
  inviteCodeToggleText: {
    color: COLORS.primary,
    fontSize: 13,
    fontWeight: '500',
  },
  inviteOnlyHint: {
    color: COLORS.textSecondary,
    fontSize: 13,
    lineHeight: 19,
    marginBottom: 10,
  },
  input: {
    flex: 1,
    paddingVertical: 16,
    fontSize: 16,
    color: 'white',
  },
  emailButton: {
    backgroundColor: COLORS.success,
    paddingVertical: 16,
    borderRadius: 12,
    alignItems: 'center',
    marginTop: 8,
  },
  emailButtonText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
  },
  secondStepHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    marginBottom: 8,
  },
  secondStepTitle: {
    color: 'white',
    fontSize: 20,
    fontWeight: '700',
  },
  secondStepText: {
    color: COLORS.textSecondary,
    fontSize: 14,
    lineHeight: 20,
    textAlign: 'center',
    marginBottom: 16,
  },
  codeInput: {
    letterSpacing: 4,
    fontWeight: '600',
  },
  backToLogin: {
    alignItems: 'center',
    marginTop: 16,
    padding: 8,
  },
  featuresContainer: {
    width: '100%',
    maxWidth: 300,
    marginBottom: 48,
  },
  featureItem: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: 16,
  },
  featureIcon: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 16,
  },
  featureText: {
    fontSize: 16,
    color: COLORS.textLight,
  },
  legalLinks: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 24,
  },
  acceptText: {
    color: COLORS.textMuted,
    fontSize: 12,
    lineHeight: 18,
    textAlign: 'center',
    marginTop: 12,
  },
  acceptLink: {
    color: COLORS.primary,
    textDecorationLine: 'underline',
  },
  legalLink: {
    color: COLORS.textMuted,
    fontSize: 12,
  },
  legalDot: {
    color: COLORS.textMuted,
    marginHorizontal: 8,
  },
  disclaimer: {
    color: COLORS.textMuted,
    fontSize: 12,
    marginTop: 32,
    textAlign: 'center',
  },
});
