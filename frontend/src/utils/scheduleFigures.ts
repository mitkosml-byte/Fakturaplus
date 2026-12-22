// Whether the schedule shows its hours and sums - off for a clean picture
// of the week, a screenshot to send the team. Kept on this device.
import AsyncStorage from '@react-native-async-storage/async-storage';

const KEY = 'schedule_show_figures';

export async function readShowFigures(): Promise<boolean> {
  try {
    return (await AsyncStorage.getItem(KEY)) !== 'off';
  } catch {
    return true;
  }
}

export async function rememberShowFigures(show: boolean): Promise<void> {
  try {
    await AsyncStorage.setItem(KEY, show ? 'on' : 'off');
  } catch {
    // Only a convenience: the schedule shows them again next time.
  }
}
