import React, { useEffect } from 'react';
import { Stack, useGlobalSearchParams, useRouter, useSegments } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { AuthProvider, useAuth } from '../src/contexts/AuthContext';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { GestureHandlerRootView } from 'react-native-gesture-handler';
import { AppState, StyleSheet, View } from 'react-native';
import { QueryClientProvider } from '@tanstack/react-query';
import { queryClient } from '../src/queries/queryClient';
import { OfflineBanner } from '../src/components/OfflineBanner';
import { takeFreshSignIn } from '../src/utils/signInFlow';
import { PriceAlertPopup } from '../src/components/PriceAlertPopup';
import { WalletAlertPopup } from '../src/components/WalletAlertPopup';
import { OnboardingTutorial } from '../src/components/OnboardingTutorial';
import { ToastHost } from '../src/components/ToastHost';
import { AlertHost } from '../src/components/AlertHost';
import { useLanguageStore, useTranslation } from '../src/i18n';
import { useModulesStore } from '../src/stores/modulesStore';
import { useLocationsStore } from '../src/stores/locationsStore';
import { useScanQueueStore } from '../src/stores/scanQueueStore';
import NetInfo from '@react-native-community/netinfo';
import { Toast } from '../src/utils/toast';
import { COLORS } from '../src/theme/colors';
import { installErrorReporter, setCurrentScreen } from '../src/utils/errorReporter';
import { ScreenErrorFallback } from '../src/components/ScreenErrorFallback';

// Errors anywhere in the app go to the program's error log (Състояние).
installErrorReporter();

// A screen that breaks while drawing shows a way back instead of nothing.
export function ErrorBoundary(props: { error: Error; retry: () => Promise<void> }) {
  return <ScreenErrorFallback {...props} />;
}

// Single source of truth for auth-based navigation. Screens (login.tsx,
// the tabs layout) used to each run their own redirect effect; two
// independent effects both reacting to the same isAuthenticated flip
// re-triggered each other into an infinite render loop on logout.
//
// login.tsx lives at "/login", not "/", so it never competes with
// (tabs)/index.tsx for the root path - replace("/") used to silently
// resolve back to whichever of the two the router already considered
// "current" instead of actually leaving the tabs group.
//
// "login" and "forgot-password" are public because they're only ever
// needed logged out. privacy-policy/terms-of-service (and pilot-agreement,
// read before signing up with a pilot code) are public for a
// different reason: login.tsx links to both, and without this, tapping
// either from a logged-out login screen (or visiting its URL directly on
// the web build - e.g. the link Google Play/App Store review requires in
// the console) bounced straight back to /login before the text ever
// rendered. Every other top-level route (e.g. company-settings,
// users-management, budget) is pushed on top of the tabs stack and still
// requires auth, so redirecting whenever the user isn't literally inside
// "(tabs)" would bounce them back out of those screens the instant they
// navigate to one.
const PUBLIC_SCREENS = ['login', 'forgot-password', 'privacy-policy', 'terms-of-service', 'pilot-agreement'];

function useProtectedRoute() {
  const { isAuthenticated, isLoading, user } = useAuth();
  const segments = useSegments();
  const router = useRouter();
  const { code: linkCode } = useGlobalSearchParams<{ code?: string }>();

  // Which screen an error came from, as its route.
  useEffect(() => {
    setCurrentScreen(segments);
  }, [segments]);

  useEffect(() => {
    if (isLoading) return;
    const onLoginScreen = segments[0] === 'login';
    const onPublicScreen = PUBLIC_SCREENS.includes(segments[0] as string);
    if (isAuthenticated && user?.invite_pending) {
      // Signed up with a team's invitation, the email's code not in yet:
      // in no company, so only the screen to type the code.
      takeFreshSignIn();
      if (segments[0] !== 'confirm-email') router.replace('/confirm-email');
    } else if (isAuthenticated && segments[0] === 'confirm-email') {
      router.replace('/(tabs)');
    } else if (isAuthenticated && user?.two_factor_overdue) {
      // Past the day for the second step (owner, accountant): only the
      // screen that turns it on (the server refuses everything else).
      if (segments[0] !== 'account-security') router.replace('/account-security');
    } else if (isAuthenticated && onLoginScreen) {
      // An invitation's (or the pilot's) link opened by someone already
      // signed in: on to join with its code. Signed in on the login screen
      // just now, the code was used there - Home.
      const code = typeof linkCode === 'string' ? linkCode : '';
      if (code && !takeFreshSignIn()) {
        router.replace({ pathname: '/join-company', params: { code } });
      } else {
        takeFreshSignIn();
        router.replace('/(tabs)');
      }
    } else if (!isAuthenticated && !onPublicScreen) {
      // Signed out on the way to join (join-company?code=...): the code
      // goes with them to the login screen.
      const code = typeof linkCode === 'string' ? linkCode : '';
      router.replace(code ? { pathname: '/login', params: { code } } : '/login');
    }
  }, [isAuthenticated, isLoading, segments, user?.two_factor_overdue, user?.invite_pending, linkCode]);
}

function AppShell() {
  useProtectedRoute();

  // Restores the saved language preference once per app boot - previously
  // only login.tsx's mount effect did this, so a logged-in user landing
  // directly on any other route (a refresh, a deep link, a resumed native
  // session) never saw it restored and silently fell back to Bulgarian.
  const loadLanguage = useLanguageStore((state) => state.loadLanguage);
  useEffect(() => {
    loadLanguage();
  }, [loadLanguage]);

  // What this business uses - the menus, Home and the tabs follow it; again
  // whenever the person moves to another company.
  const { user, isAuthenticated } = useAuth();
  const loadModules = useModulesStore((state) => state.load);
  const loadLocations = useLocationsStore((state) => state.load);
  const companyId = isAuthenticated ? user?.company_id ?? null : null;
  useEffect(() => {
    loadModules(companyId);
    // The business's locations - the forms offer them (Н11).
    loadLocations(companyId);
  }, [companyId, loadModules, loadLocations]);

  return (
    <>
      <StatusBar style="light" />
      <View style={styles.container}>
        <OfflineBanner />
        <PriceAlertPopup />
        <WalletAlertPopup />
        <OnboardingTutorial />
        <Stack
          screenOptions={{
            headerShown: false,
            contentStyle: { backgroundColor: COLORS.background },
            animation: 'slide_from_right',
          }}
        />
        <ToastHost />
        <AlertHost />
        <ScanQueueProcessor companyId={companyId} />
      </View>
    </>
  );
}

// Scans taken without a connection (Н12) are read on their own once it
// is back - wherever the person is in the app - and wait on the scan
// screen to be reviewed.
function ScanQueueProcessor({ companyId }: { companyId: string | null }) {
  const { t } = useTranslation();
  const processPending = useScanQueueStore((state) => state.processPending);
  useEffect(() => {
    if (!companyId) return undefined;
    const run = async () => {
      const ready = await processPending(companyId);
      if (ready > 0) Toast.success(t('scanQueue.readyToast').replace('{count}', String(ready)));
    };
    run();
    const unsubscribe = NetInfo.addEventListener((state) => {
      if (state.isConnected && state.isInternetReachable !== false) run();
    });
    // Not every reconnection is told (a browser, some phones): while photos
    // wait, try again every half minute, and whenever the app comes back.
    const timer = setInterval(() => {
      const waiting = useScanQueueStore.getState().items
        .some((item) => item.status === 'waiting' && item.companyId === companyId);
      if (waiting) run();
    }, 30 * 1000);
    const appState = AppState.addEventListener('change', (next) => {
      if (next === 'active') run();
    });
    return () => {
      unsubscribe();
      clearInterval(timer);
      appState.remove();
    };
  }, [companyId, processPending, t]);
  return null;
}

export default function RootLayout() {
  return (
    <GestureHandlerRootView style={styles.container}>
      <QueryClientProvider client={queryClient}>
        <SafeAreaProvider>
          <AuthProvider>
            <AppShell />
          </AuthProvider>
        </SafeAreaProvider>
      </QueryClientProvider>
    </GestureHandlerRootView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
});
