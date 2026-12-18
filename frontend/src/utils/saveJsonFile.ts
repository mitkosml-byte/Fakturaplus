import { Platform } from 'react-native';

/** Saves JSON the app already holds as a file: a download in the browser,
 * the share sheet on a phone. */
export async function saveJsonFile(fileName: string, data: unknown, dialogTitle: string): Promise<void> {
  const text = JSON.stringify(data, null, 2);
  if (Platform.OS === 'web') {
    const blob = new Blob([text], { type: 'application/json' });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(objectUrl);
    return;
  }
  // The legacy subpath keeps documentDirectory/writeAsStringAsync (SDK 54).
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const FileSystem = require('expo-file-system/legacy');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const Sharing = require('expo-sharing');
  const fileUri = `${FileSystem.documentDirectory || FileSystem.cacheDirectory || ''}${fileName}`;
  await FileSystem.writeAsStringAsync(fileUri, text);
  if (await Sharing.isAvailableAsync()) {
    await Sharing.shareAsync(fileUri, { mimeType: 'application/json', dialogTitle });
  }
}
