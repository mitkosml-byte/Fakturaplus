import React, { useCallback, useMemo, useRef } from 'react';
import { LinearGradient } from 'expo-linear-gradient';
import { Tabs, useRouter, usePathname } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';
import { Platform, View, StyleSheet, useWindowDimensions, PanResponder } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTranslation } from '../../src/i18n';
import { useAuth } from '../../src/contexts/AuthContext';
import { AnimatedTabIcon } from '../../src/components';
import { COLORS } from '../../src/theme/colors';
import { useShowTeamTab } from '../../src/hooks/useTeamTab';
import { ScreenErrorFallback } from '../../src/components/ScreenErrorFallback';

// A tab that breaks while drawing: a way back, inside the app's frame.
export function ErrorBoundary(props: { error: Error; retry: () => Promise<void> }) {
  return <ScreenErrorFallback {...props} />;
}

export default function TabsLayout() {
  const insets = useSafeAreaInsets();
  const { t } = useTranslation();
  const router = useRouter();
  const pathname = usePathname();
  const { width } = useWindowDimensions();
  const { hasPermission } = useAuth();

  // The Team tab (Calendar/Messages/Payroll/Absences/Work schedule) earns
  // a slot in the bar for a viewer who can reach at least one of
  // Calendar/Messages/Payroll/Absences (same two permissions gating each
  // individually), OR who simply belongs to a company - Work schedule
  // itself is self-visible to every team member (their own shifts), with
  // no permission required, so the tab can't stay gated behind the
  // others once that card exists. Left-to-right order of the tab bar,
  // used to resolve which tab a swipe should land on and to know a
  // swipe's direction relative to it - recomputed here (not a
  // module-level constant) since it now depends on this check.
  // ...and only while the business uses the team or payroll module.
  const showTeamTab = useShowTeamTab();
  // Scan/Invoices both ultimately create or manage invoice records (the
  // scan endpoint itself requires manage_invoices server-side), and Stats
  // is squarely "advanced statistics" - none of these were ever meant to
  // be universally visible the way Team (own work schedule) and Account
  // are. They used to show in the bar for every team member regardless of
  // permission - a staff account with none of these three still saw all
  // three tabs, even though opening them would 403 or (for Stats) render
  // a financial picture they shouldn't see fields of.
  const showInvoicesTab = hasPermission('manage_invoices');
  const showScanTab = hasPermission('manage_invoices');
  const showStatsTab = hasPermission('view_statistics');
  // Home itself used to be the one tab every team member saw regardless of
  // permission - but once its summary cards were locked down to
  // view_statistics (Module: zero-permission-staff-sees-company-totals
  // incident), a viewer without it only ever lands on a wall of blurred
  // placeholders and an empty daily briefing. Same gate as Stats, same
  // precedent as Scan/Invoices above - a viewer with none of these simply
  // never sees Home at all, and lands on Team (their own work schedule)
  // instead; see the Redirect in (tabs)/index.tsx for the other half of
  // this (hiding the tab alone wouldn't stop login from landing there).
  const showHomeTab = hasPermission('view_statistics');
  const TAB_ROUTES = useMemo(
    () => [
      ...(showHomeTab ? ['/'] : []),
      ...(showScanTab ? ['/scan'] : []),
      ...(showInvoicesTab ? ['/invoices'] : []),
      ...(showStatsTab ? ['/stats'] : []),
      ...(showTeamTab ? ['/team'] : []),
      '/profile',
    ],
    [showHomeTab, showScanTab, showInvoicesTab, showStatsTab, showTeamTab]
  );

  // PanResponder below is created once via useRef so its handlers don't
  // reattach on every render; goToTab must therefore read the *current*
  // route (and the *current* TAB_ROUTES, now that it can change at
  // runtime if a permission check flips - e.g. right after login, before
  // the user profile has fully loaded) from refs rather than close over
  // values from whichever render first built the responder, or every
  // swipe after that would still act on stale data.
  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;
  const tabRoutesRef = useRef(TAB_ROUTES);
  tabRoutesRef.current = TAB_ROUTES;

  const goToTab = useCallback(
    (delta: number) => {
      const routes = tabRoutesRef.current;
      const currentIndex = routes.indexOf(pathnameRef.current);
      if (currentIndex === -1) return;
      const nextIndex = currentIndex + delta;
      if (nextIndex < 0 || nextIndex >= routes.length) return;
      router.navigate(routes[nextIndex] as any);
    },
    [router]
  );

  // Plain React Native PanResponder rather than react-native-gesture-handler:
  // GestureDetector wraps its child in a "display: contents" div on web,
  // which browsers always report as a zero-size bounding rect, so its
  // pointer-in-bounds check rejects every touch there - it silently never
  // fires on the web build (what actually runs on the phone here, since
  // the frontend ships as a static site opened in the mobile browser).
  // PanResponder doesn't have that problem and works the same on native.
  //
  // onMoveShouldSetPanResponder only claims the gesture once a move is
  // clearly more horizontal than vertical and past a small threshold, so
  // vertical scrolling inside a tab (invoice list, stats charts, ...) is
  // left alone, and a plain tap never claims anything - it falls through
  // untouched to the tab bar buttons and on-screen controls.
  const panResponder = useRef(
    PanResponder.create({
      onMoveShouldSetPanResponder: (_evt, gesture) => {
        return Math.abs(gesture.dx) > 20 && Math.abs(gesture.dx) > Math.abs(gesture.dy) * 1.5;
      },
      onPanResponderTerminationRequest: () => false,
      onPanResponderRelease: (_evt, gesture) => {
        if (gesture.dx < -60) {
          goToTab(1);
        } else if (gesture.dx > 60) {
          goToTab(-1);
        }
      },
    })
  ).current;

  return (
    <View style={styles.flex} {...panResponder.panHandlers}>
      <Tabs
        screenOptions={{
          headerShown: false,
          animation: 'shift',
          sceneStyleInterpolator: ({ current }) => ({
            sceneStyle: {
              transform: [
                {
                  translateX: current.progress.interpolate({
                    inputRange: [-1, 0, 1],
                    outputRange: [-width, 0, width],
                  }),
                },
              ],
            },
          }),
          tabBarStyle: {
            backgroundColor: COLORS.surface,
            borderTopColor: COLORS.border,
            borderTopWidth: 1,
            height: 70 + Math.max(insets.bottom, Platform.OS === 'android' ? 16 : 0),
            paddingBottom: Math.max(insets.bottom, Platform.OS === 'android' ? 16 : 0),
            paddingTop: 8,
          },
          tabBarActiveTintColor: COLORS.primary,
          tabBarInactiveTintColor: COLORS.textMuted,
          // 11 px, the one text under 12: six labels under icons share a
          // 360 px phone, and at 12 "Фактури" and "Сканирай" are cut.
          tabBarLabelStyle: {
            fontSize: 11,
            fontWeight: '600',
          },
        }}
      >
        <Tabs.Screen
          name="index"
          options={{
            title: t('nav.home'),
            href: showHomeTab ? undefined : null,
            tabBarIcon: ({ color, focused }) => (
              <AnimatedTabIcon focused={focused}>
                <Ionicons name="home" size={24} color={color} />
              </AnimatedTabIcon>
            ),
          }}
        />
        <Tabs.Screen
          name="scan"
          options={{
            title: t('nav.scan'),
            // Same hide-from-bar-without-unmounting technique as Team
            // below - scanning ultimately requires manage_invoices
            // server-side anyway, so a viewer without it only ever saw a
            // button that would ultimately fail.
            href: showScanTab ? undefined : null,
            tabBarIcon: ({ focused }) => (
              <AnimatedTabIcon focused={focused}>
                <LinearGradient colors={[COLORS.primarySoft, COLORS.primaryDark]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.scanButton}>
                  <Ionicons name="scan" size={28} color="white" />
                </LinearGradient>
              </AnimatedTabIcon>
            ),
          }}
        />
        <Tabs.Screen
          name="invoices"
          options={{
            title: t('nav.invoices'),
            href: showInvoicesTab ? undefined : null,
            tabBarIcon: ({ color, focused }) => (
              <AnimatedTabIcon focused={focused}>
                <Ionicons name="document-text" size={24} color={color} />
              </AnimatedTabIcon>
            ),
          }}
        />
        <Tabs.Screen
          name="stats"
          options={{
            title: t('nav.stats'),
            href: showStatsTab ? undefined : null,
            tabBarIcon: ({ color, focused }) => (
              <AnimatedTabIcon focused={focused}>
                <Ionicons name="stats-chart" size={24} color={color} />
              </AnimatedTabIcon>
            ),
          }}
        />
        <Tabs.Screen
          name="team"
          options={{
            title: t('nav.team'),
            // Hides the tab from the bar (and from swipe, via TAB_ROUTES
            // above) without unmounting the route - a direct deep link to
            // /team still resolves, it just isn't advertised in the bar
            // for a viewer showTeamTab is false for (effectively only
            // someone with no active company at all, now that Work
            // schedule makes the tab relevant to every company member).
            href: showTeamTab ? undefined : null,
            tabBarIcon: ({ color, focused }) => (
              <AnimatedTabIcon focused={focused}>
                <Ionicons name="people-circle" size={26} color={color} />
              </AnimatedTabIcon>
            ),
          }}
        />
        <Tabs.Screen
          name="profile"
          options={{
            title: t('nav.profile'),
            tabBarIcon: ({ color, focused }) => (
              <AnimatedTabIcon focused={focused}>
                <Ionicons name="person" size={24} color={color} />
              </AnimatedTabIcon>
            ),
          }}
        />
      </Tabs>
    </View>
  );
}

const styles = StyleSheet.create({
  flex: {
    flex: 1,
  },
  // The scan button: the brand violet as a gradient, with its glow.
  scanButton: {
    width: 56,
    height: 56,
    borderRadius: 28,
    borderWidth: 1,
    borderColor: 'rgba(255, 255, 255, 0.2)',
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 20,
    shadowColor: COLORS.primary,
    shadowOffset: { width: 0, height: 6 },
    shadowOpacity: 0.55,
    shadowRadius: 14,
    elevation: 10,
  },
});
