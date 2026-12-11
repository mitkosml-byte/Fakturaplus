import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import { THEME_KEYS, ThemeKey } from './palettes';

// The colour style this device shows. Every screen makes its styles from
// the palette once, as the app starts, so the style is kept on the device
// itself, where it can be read before the first screen is drawn - the
// person's own choice, saved with their account and brought to each device
// they sign in on.
export const THEME_STORAGE_KEY = 'fakturaplus_theme';
const KEY = THEME_STORAGE_KEY;

export function themeKeyOf(value: unknown): ThemeKey {
  return typeof value === 'string' && (THEME_KEYS as string[]).includes(value) ? (value as ThemeKey) : 'sky';
}

function readKept(): string | null {
  try {
    if (Platform.OS === 'web') {
      return typeof window !== 'undefined' && window.localStorage ? window.localStorage.getItem(KEY) : null;
    }
    return SecureStore.getItem(KEY);
  } catch {
    return null;
  }
}

// Read once: the styles are made from it as the app starts.
export const ACTIVE_THEME: ThemeKey = themeKeyOf(readKept());

/** Keeps the style for the next start - true when it is kept. */
export function keepTheme(key: ThemeKey): boolean {
  try {
    if (Platform.OS === 'web') {
      window.localStorage.setItem(KEY, key);
    } else {
      SecureStore.setItem(KEY, key);
    }
    return readKept() === key;
  } catch {
    return false;
  }
}

/** Starts the app again, in the style kept: at once on the web - true
 * then; a phone's own app shows it the next time it is opened. */
export function restartInTheme(): boolean {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    window.location.reload();
    return true;
  }
  return false;
}

/** The style of the person signed in, from their account: when it is not
 * the one this device shows, it is kept here and the app starts again in
 * it. Not kept (no storage), nothing restarts - never a loop. */
export function followAccountTheme(theme: string | null | undefined): void {
  const wanted = themeKeyOf(theme);
  if (wanted !== ACTIVE_THEME && keepTheme(wanted)) restartInTheme();
}
