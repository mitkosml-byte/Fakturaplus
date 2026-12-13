import React, { useEffect, useState } from 'react';
import {
  View, Text, StyleSheet, ActivityIndicator, TouchableOpacity, Platform,
  ImageBackground, Image, TextInput, KeyboardAvoidingView, ScrollView, useWindowDimensions,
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
import type { InvitationPreview, LoginChallenge, LoginSession, User } from '../src/types';
import { codeFrom, isInvitationCode, isPilotCode } from '../src/utils/codes';
import { markFreshSignIn } from '../src/utils/signInFlow';
import { Toast } from '../src/utils/toast';
import { InvitationCard } from '../src/components/InvitationCard';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function LoginScreen() {
  const { isLoading, isAuthenticated, setUser } = useAuth();
  const router = useRouter();
  const [isProcessing, setIsProcessing] = useState(false);
  const { language, setLanguage, loadLanguage } = useLanguageStore();
  const { t, dateLocale } = useTranslation();
  // The logo as wide as the form under it, at most 300, in its own
  // proportions (1200 x 310).
  const { width: windowWidth } = useWindowDimensions();
  const logoWidth = Math.min(300, windowWidth - 48);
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
  // A team's invitation in the link (or typed): whose it is, said before
  // anything is made - and for an email that has an account, sign in and
  // join instead of a second account.
  const [invite, setInvite] = useState<InvitationPreview | null>(null);
  const [inviteProblem, setInviteProblem] = useState<string | null>(null);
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
    const fromLink = typeof params.code === 'string' ? codeFrom(params.code) : '';
    if (!fromLink) return;
    setAuthMode('register');
    setShowInviteCode(true);
    setInviteCode(fromLink);
  }, [params.code]);

  useEffect(() => {
    setInvite(null);
    setInviteProblem(null);
    if (!isInvitationCode(inviteCode)) return;
    let current = true;
    api.lookupInvitation(inviteCode)
      .then((found) => {
        if (!current) return;
        setInvite(found);
        if (found.email) setEmail(found.email);
        if (found.name) setName((typed) => typed || found.name || '');
        setAuthMode(found.has_account ? 'login' : 'register');
      })
      .catch((error: any) => {
        if (current) setInviteProblem(error.message);
      });
    return () => {
      current = false;
    };
  }, [inviteCode]);

  // Signed in from an invitation's link: it is taken up right away - the
  // person came to join, not to look for the screen where that is done.
  const joinAfterSignIn = async (signedIn: User): Promise<User> => {
    if (!invite) return signedIn;
    try {
      const joined = await api.acceptInvitation(invite.code);
      Toast.success(joined.message);
      return await api.getMe();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
      return signedIn;
    }
  };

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
        // A code that does not work makes nothing (the server says why):
        // the person corrects it or signs up without it.
        const result = await api.register(email.trim(), password, name.trim(), inviteCode.trim() || undefined);
        await keepSession(result);
        // A good invitation waiting for the email's code (P1-7): the root
        // layout opens the screen for it (app/confirm-email), which says all.
        if (result.pilot_until) {
          Alert.alert(
            t('login.pilotWelcomeTitle'),
            t('login.pilotWelcomeBody').replace('{date}', format(new Date(result.pilot_until), 'd MMMM yyyy', { locale: dateLocale })),
          );
        } else if (invite && !result.user.invite_pending) {
          Toast.success(t('invite.joined').replace('{company}', invite.company_name));
        }
        markFreshSignIn();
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
        const signedIn = await joinAfterSignIn(result.user);
        markFreshSignIn();
        setUser(signedIn);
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
      const signedIn = await joinAfterSignIn(session.user);
      markFreshSignIn();
      setUser(signedIn);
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
                {/* The logo is the name: the P and "Pulse AI", in white for the dark screen. */}
                <Image
                  source={require('../assets/images/logo-wordmark.png')}
                  style={[styles.logo, { width: logoWidth, height: Math.round((logoWidth * 310) / 1200) }]}
                  resizeMode="contain"
                  accessibilityRole="image"
                  accessibilityLabel={t('app_name')}
                />
                <Text style={styles.tagline}>{t('app_tagline')}</Text>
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
              {invite ? (
                <InvitationCard
                  invitation={invite}
                  hint={invite.has_account
                    ? t('invite.hasAccountHint').replace('{email}', invite.email || '')
                    : t('invite.newAccountHint')}
                />
              ) : inviteProblem ? (
                <View style={styles.inviteProblem} testID="invitation-problem">
                  <Ionicons name="alert-circle-outline" size={20} color={COLORS.warning} />
                  <Text style={styles.inviteProblemText}>{t('invite.problem').replace('{problem}', inviteProblem)}</Text>
                </View>
              ) : null}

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
                    // The invitation is for this email: nothing to mistype.
                    editable={!invite?.email}
                  />
                  {invite?.email ? <Ionicons name="lock-closed" size={16} color={COLORS.textMuted} /> : null}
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
                      // Typed on a Bulgarian keyboard, with a space, or the
                      // whole message pasted: the code in it (utils/codes).
                      onChangeText={(v) => setInviteCode(codeFrom(v))}
                      autoCapitalize="characters"
                      autoCorrect={false}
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
    marginBottom: 14,
  },
  // The motto under the name: smaller and lighter than it.
  tagline: {
    fontSize: 15,
    fontWeight: '300',
    color: COLORS.textSecondary,
    textAlign: 'center',
    letterSpacing: 0.2,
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
  inviteProblem: {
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
  inviteProblemText: { flex: 1, color: COLORS.textLight, fontSize: 13, lineHeight: 19 },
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
