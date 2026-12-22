import { Share } from 'react-native';
import * as Clipboard from 'expo-clipboard';

/** The phone's share sheet (a message, Viber...) - or, where there is none
 * (a computer's browser), the text copied, ready to be pasted. The sheet
 * closed without sending is just that: nothing is copied behind it. */
export async function shareOrCopy(message: string): Promise<'shared' | 'copied' | 'cancelled'> {
  try {
    await Share.share({ message });
    return 'shared';
  } catch (error: any) {
    if (error?.name === 'AbortError') return 'cancelled';
    await Clipboard.setStringAsync(message);
    return 'copied';
  }
}
