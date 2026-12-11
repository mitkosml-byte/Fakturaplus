import React, { useState } from 'react';
import { View, Text, StyleSheet, TouchableOpacity, ScrollView, ActivityIndicator, ImageBackground } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { LinearGradient } from 'expo-linear-gradient';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { ScreenEnter } from '../src/components';
import { api } from '../src/services/api';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { PALETTES, THEME_KEYS, ThemeKey } from '../src/theme/palettes';
import { ACTIVE_THEME, keepTheme, restartInTheme } from '../src/theme/activeTheme';
import { useAuthStore } from '../src/stores/authStore';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

// The sky of the day's own sample: its four skies, morning to night.
const DAY_SKIES: [string, string, ...string[]] = ['#3F3477', '#1F4F82', '#4A2A5E', '#1E1B4B'];

// A style in small: its sky, a card on it and the accent's button and chip
// - each in that style's own colours, whichever the app shows now.
function Sample({ themeKey }: { themeKey: ThemeKey }) {
  const palette = PALETTES[themeKey];
  const sky: [string, string, ...string[]] = palette.sky ?? DAY_SKIES;
  return (
    <LinearGradient colors={sky} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.sample}>
      <View style={[styles.sampleCard, { backgroundColor: withAlpha(palette.surface, 0.92), borderColor: palette.border }]}>
        <View style={[styles.sampleLine, { backgroundColor: palette.primaryLight, width: '70%' }]} />
        <View style={[styles.sampleLine, { backgroundColor: withAlpha('#FFFFFF', 0.35), width: '45%' }]} />
        <View style={[styles.sampleButton, { backgroundColor: palette.primary }]} />
      </View>
      <View style={[styles.sampleChip, { borderColor: palette.primary, backgroundColor: withAlpha(palette.primary, 0.2) }]} />
    </LinearGradient>
  );
}

// Външен вид: the person's own colour style, kept with their account - the
// app on every device they sign in on shows it, nobody else's changes. The
// styles are made as the app starts, so a new one starts it again.
export default function AppearanceScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const user = useAuthStore((state) => state.user);
  const setUser = useAuthStore((state) => state.setUser);
  const [saving, setSaving] = useState<ThemeKey | null>(null);

  const choose = async (key: ThemeKey) => {
    if (key === ACTIVE_THEME || saving) return;
    setSaving(key);
    try {
      await api.setMyTheme(key);
    } catch {
      Alert.alert(t('common.error'), t('appearance.saveError'));
      setSaving(null);
      return;
    }
    if (!keepTheme(key)) {
      Alert.alert(t('common.error'), t('appearance.notKept'));
      setSaving(null);
      return;
    }
    if (!restartInTheme()) {
      // A phone's own app: the new style shows the next time it is opened.
      if (user) setUser({ ...user, theme: key });
      Toast.success(t('appearance.nextStart'));
      setSaving(null);
    }
  };

  return (
    <ScreenEnter>
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.container} edges={['top']}>
            <View style={styles.header}>
              <TouchableOpacity onPress={() => router.back()} style={styles.iconButton} accessibilityLabel={t('common.back')}>
                <Ionicons name="arrow-back" size={24} color="white" />
              </TouchableOpacity>
              <Text style={styles.title}>{t('appearance.title')}</Text>
              <View style={{ width: 40 }} />
            </View>

            <ScrollView style={styles.content} contentContainerStyle={{ paddingBottom: 40 }}>
              <Text style={styles.intro}>{t('appearance.intro')}</Text>
              {THEME_KEYS.map((key) => {
                const palette = PALETTES[key];
                const current = key === ACTIVE_THEME;
                return (
                  <TouchableOpacity
                    key={key}
                    style={[styles.option, current && { borderColor: palette.primary }]}
                    onPress={() => choose(key)}
                    disabled={saving !== null}
                    accessibilityRole="radio"
                    accessibilityState={{ checked: current, busy: saving === key }}
                    accessibilityLabel={t(`appearance.theme.${key}`)}
                  >
                    <Sample themeKey={key} />
                    <View style={styles.optionText}>
                      <View style={styles.optionTitleRow}>
                        <Text style={styles.optionTitle}>{t(`appearance.theme.${key}`)}</Text>
                        {current && (
                          <View style={[styles.currentBadge, { backgroundColor: withAlpha(palette.primary, 0.2) }]}>
                            <Ionicons name="checkmark" size={12} color={palette.primaryLight} />
                            <Text style={[styles.currentText, { color: palette.primaryLight }]}>{t('appearance.current')}</Text>
                          </View>
                        )}
                      </View>
                      <Text style={styles.optionDesc}>{t(`appearance.theme.${key}Desc`)}</Text>
                    </View>
                    {saving === key ? (
                      <ActivityIndicator color={palette.primaryLight} />
                    ) : (
                      <Ionicons
                        name={current ? 'radio-button-on' : 'radio-button-off'}
                        size={22}
                        color={current ? palette.primary : COLORS.textMuted}
                      />
                    )}
                  </TouchableOpacity>
                );
              })}
              <View style={styles.noteRow}>
                <Ionicons name="information-circle-outline" size={16} color={COLORS.textMuted} />
                <Text style={styles.note}>{t('appearance.note')}</Text>
              </View>
            </ScrollView>
          </SafeAreaView>
        </View>
      </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: withAlpha(COLORS.background, 0.85) },
  container: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  iconButton: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(255,255,255,0.1)',
  },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white' },
  content: { flex: 1, padding: 16 },
  intro: { fontSize: 13, color: COLORS.textSecondary, lineHeight: 19, marginBottom: 14 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    borderWidth: 2,
    borderColor: 'transparent',
    padding: 12,
    marginBottom: 12,
  },
  sample: {
    width: 76,
    height: 96,
    borderRadius: 12,
    padding: 8,
    justifyContent: 'space-between',
    overflow: 'hidden',
  },
  sampleCard: { borderRadius: 8, borderWidth: 1, padding: 6, gap: 5 },
  sampleLine: { height: 5, borderRadius: 3 },
  sampleButton: { height: 12, width: '62%', borderRadius: 6, marginTop: 2 },
  sampleChip: { height: 12, width: '48%', borderRadius: 6, borderWidth: 1, alignSelf: 'flex-end' },
  optionText: { flex: 1, gap: 4 },
  optionTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 8, flexWrap: 'wrap' },
  optionTitle: { fontSize: 16, fontWeight: '700', color: 'white' },
  optionDesc: { fontSize: 13, color: COLORS.textSecondary, lineHeight: 18 },
  currentBadge: { flexDirection: 'row', alignItems: 'center', gap: 3, paddingHorizontal: 7, paddingVertical: 2, borderRadius: 10 },
  currentText: { fontSize: 11, fontWeight: '700' },
  noteRow: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', marginTop: 6, paddingHorizontal: 2 },
  note: { flex: 1, fontSize: 12, color: COLORS.textMuted, lineHeight: 17 },
});
