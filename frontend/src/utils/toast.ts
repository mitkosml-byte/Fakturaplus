import { useToastStore } from '../stores/toastStore';
import { translations, useLanguageStore } from '../i18n';

const DEFAULT_DURATION = 2500;
const UNDO_DURATION = 4000;
// A longer message stays longer - time to read it to the end.
const MS_PER_CHARACTER = 60;
const LONGEST_DURATION = 6000;

function readingTime(message: string): number {
  return Math.min(LONGEST_DURATION, Math.max(DEFAULT_DURATION, message.length * MS_PER_CHARACTER));
}

// Toast is called imperatively from anywhere (api handlers, screens) the
// same way the existing `Alert` utility is - no hook, no provider prop
// drilling. It can't use the useTranslation() hook (not a component), so
// it reads the language store directly, mirroring what that hook does.
function t(key: string): string {
  const language = useLanguageStore.getState().language;
  const translation = translations[key];
  if (!translation) return key;
  return translation[language] || translation.bg || key;
}

export const Toast = {
  // Routine success/info feedback - Motion Design System #4. Replaces
  // Alert.alert for anything that isn't a destructive confirmation.
  success(message: string) {
    useToastStore.getState().show({ message, variant: 'success', duration: readingTime(message) });
  },
  info(message: string) {
    useToastStore.getState().show({ message, variant: 'info', duration: readingTime(message) });
  },
  // Sharpened #19: used by immediate-delete flows instead of a blocking
  // confirm dialog - the row is already gone, this is the undo window.
  // look: another icon than the bin, for an undo after something that is
  // not a delete (e.g. "Поръчано").
  undo(message: string, onUndo: () => void, duration = UNDO_DURATION, look?: { icon: string; color: string }) {
    useToastStore.getState().show({
      message,
      variant: 'undo',
      actionLabel: t('common.undo'),
      onAction: onUndo,
      duration,
      icon: look?.icon,
      iconColor: look?.color,
    });
  },
};
