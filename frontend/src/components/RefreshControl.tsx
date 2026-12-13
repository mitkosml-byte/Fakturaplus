// Pull down to refresh. On a phone's own app this is the system's control,
// in the app's colour; the web build has its own (RefreshControl.web.tsx),
// as react-native-web's draws nothing and does nothing. Every screen takes
// it from here, so a pull refreshes it on a phone and in its browser alike.
import React from 'react';
import { RefreshControl as SystemRefreshControl, RefreshControlProps } from 'react-native';
import { COLORS } from '../theme/colors';

export function RefreshControl(props: RefreshControlProps) {
  return <SystemRefreshControl tintColor={COLORS.primary} colors={[COLORS.primary]} {...props} />;
}
