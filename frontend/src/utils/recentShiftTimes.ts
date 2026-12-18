// The shift times used last on this device - offered first in a new shift,
// so the hours a business works are one tap away.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { parseClock } from './clock';

const KEY = 'schedule_recent_times';
const KEEP = 6;

export async function readRecentTimes(): Promise<[string, string][]> {
  try {
    const raw = await AsyncStorage.getItem(KEY);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list)
      ? list.filter((p): p is [string, string] => Array.isArray(p) && p.length === 2 && !!parseClock(p[0]) && !!parseClock(p[1]))
      : [];
  } catch {
    return [];
  }
}

export async function rememberTimes(start: string, end: string): Promise<void> {
  try {
    const list = (await readRecentTimes()).filter(([a, b]) => !(a === start && b === end));
    await AsyncStorage.setItem(KEY, JSON.stringify([[start, end], ...list].slice(0, KEEP)));
  } catch {
    // Only a convenience: nothing is lost without it.
  }
}
