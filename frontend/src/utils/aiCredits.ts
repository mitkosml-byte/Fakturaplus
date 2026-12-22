import { router } from 'expo-router';
import { Alert } from './alert';

// Every AI action a person starts costs one AI credit; with none left the
// server answers 402. Says so and, for whoever may open the credits screen,
// offers the way there instead of a dead end.
export function isNoAiCredits(error: unknown): boolean {
  return (error as { status?: number } | null)?.status === 402;
}

export function alertNoAiCredits(t: (key: string) => string, canOpenCredits: boolean) {
  Alert.alert(
    t('scanCredits.noScansLeft'),
    t('scanCredits.noScansLeftBody'),
    canOpenCredits
      ? [
          { text: t('common.cancel'), style: 'cancel' },
          { text: t('scanCredits.goToPackages'), onPress: () => router.push('/scan-credits') },
        ]
      : undefined,
  );
}
