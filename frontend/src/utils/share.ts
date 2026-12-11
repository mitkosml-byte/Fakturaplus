import { Share } from 'react-native';
import * as Clipboard from 'expo-clipboard';

/** The phone's share sheet (a message, Viber...) - or, where there is none
 * (a computer's browser), the text copied, ready to be pasted. */
export async function shareOrCopy(message: string): Promise<'shared' | 'copied'> {
  try {
    await Share.share({ message });
    return 'shared';
  } catch {
    await Clipboard.setStringAsync(message);
    return 'copied';
  }
}
