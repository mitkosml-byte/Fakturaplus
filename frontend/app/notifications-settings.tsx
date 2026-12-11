import React, { useState, useEffect } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  Switch,
  ScrollView,
  ActivityIndicator,
  ImageBackground,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { NotificationSettings } from '../src/types';
import { useTranslation } from '../src/i18n';
import { getPushStatus, enablePushNotifications, disablePushNotifications, needsHomeScreenForPush } from '../src/utils/pushNotifications';
import { ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';

const DAYS_OF_MONTH = Array.from({ length: 31 }, (_, i) => i + 1);
// The hours the server accepts for the morning push (05:00-20:00).
const PUSH_HOURS = Array.from({ length: 16 }, (_, i) => i + 5);
const DEFAULT_PUSH_HOUR = 8;
const formatHour = (hour: number) => `${String(hour).padStart(2, '0')}:00`;
const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function NotificationsSettingsScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  // Both reminders carry each person's OWN daily review - computed with
  // their own permissions on the server - so they are offered to everyone.
  const [dailyEnabled, setDailyEnabled] = useState(true);
  const [dailyHour, setDailyHour] = useState(DEFAULT_PUSH_HOUR);
  const [periodicEnabled, setPeriodicEnabled] = useState(false);
  const [selectedDates, setSelectedDates] = useState<number[]>([]);

  const [pushSupported, setPushSupported] = useState(true);
  const [pushEnabled, setPushEnabled] = useState(false);
  const [pushBusy, setPushBusy] = useState(false);

  useEffect(() => {
    loadSettings();
    getPushStatus().then((status) => {
      setPushSupported(status !== 'unsupported');
      setPushEnabled(status === 'granted');
    });
  }, []);

  const handleTogglePush = async (value: boolean) => {
    setPushBusy(true);
    try {
      if (value) {
        const result = await enablePushNotifications();
        if (!result.ok) {
          Alert.alert(
            t('common.error'),
            result.error === 'denied' ? t('notifications.pushDenied') : t('notifications.pushError')
          );
          setPushEnabled(false);
          return;
        }
        setPushEnabled(true);
      } else {
        await disablePushNotifications();
        setPushEnabled(false);
      }
    } finally {
      setPushBusy(false);
    }
  };

  const loadSettings = async () => {
    try {
      const settings = await api.getNotificationSettings();
      setDailyEnabled(settings.daily_push_enabled ?? true);
      setDailyHour(settings.daily_push_hour ?? DEFAULT_PUSH_HOUR);
      setPeriodicEnabled(settings.periodic_enabled);
      setSelectedDates(settings.periodic_dates || []);
    } catch (error) {
      console.error('Error loading settings:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await api.updateNotificationSettings({
        daily_push_enabled: dailyEnabled,
        daily_push_hour: dailyHour,
        periodic_enabled: periodicEnabled,
        periodic_dates: selectedDates,
      });
      Haptics.success();
      Toast.success(t('notifications.saved'));
      router.back();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSaving(false);
    }
  };

  const toggleDate = (day: number) => {
    setSelectedDates(prev => 
      prev.includes(day) 
        ? prev.filter(d => d !== day)
        : [...prev, day].sort((a, b) => a - b)
    );
  };

  if (loading) {
    return (
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.container} edges={['top']}>
            <View style={styles.loadingContainer}>
              <ActivityIndicator size="large" color={COLORS.primary} />
            </View>
          </SafeAreaView>
        </View>
      </ImageBackground>
    );
  }

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.title}>{t('notifications.title')}</Text>
            <View style={{ width: 40 }} />
          </View>

          <ScrollView style={styles.content}>
            {!pushSupported && needsHomeScreenForPush() && (
              <View style={styles.section}>
                <View style={styles.sectionHeader}>
                  <View style={[styles.sectionIcon, { backgroundColor: 'rgba(16, 185, 129, 0.15)' }]}>
                    <Ionicons name="phone-portrait-outline" size={22} color={COLORS.success} />
                  </View>
                  <View style={styles.sectionTitleContainer}>
                    <Text style={styles.sectionTitle}>{t('notifications.iosTitle')}</Text>
                    <Text style={styles.sectionSubtitle}>{t('notifications.iosSteps')}</Text>
                  </View>
                </View>
              </View>
            )}
            {pushSupported && (
              <View style={styles.section}>
                <View style={styles.sectionHeader}>
                  <View style={[styles.sectionIcon, { backgroundColor: 'rgba(16, 185, 129, 0.15)' }]}>
                    <Ionicons name="notifications-circle" size={24} color={COLORS.success} />
                  </View>
                  <View style={styles.sectionTitleContainer}>
                    <Text style={styles.sectionTitle}>{t('notifications.pushTitle')}</Text>
                    <Text style={styles.sectionSubtitle}>{t('notifications.pushSubtitle')}</Text>
                  </View>
                  {pushBusy ? (
                    <ActivityIndicator color={COLORS.success} />
                  ) : (
                    <Switch
                      value={pushEnabled}
                      onValueChange={handleTogglePush}
                      trackColor={{ false: COLORS.border, true: COLORS.success }}
                      thumbColor={pushEnabled ? 'white' : COLORS.textMuted}
                    />
                  )}
                </View>
              </View>
            )}

            <View style={styles.section}>
              <View style={styles.sectionHeader}>
                <View style={[styles.sectionIcon, { backgroundColor: 'rgba(245, 158, 11, 0.15)' }]}>
                  <Ionicons name="sunny" size={24} color={COLORS.warning} />
                </View>
                <View style={styles.sectionTitleContainer}>
                  <Text style={styles.sectionTitle}>{t('notifications.dailyTitle')}</Text>
                  <Text style={styles.sectionSubtitle}>{t('notifications.dailySubtitle')}</Text>
                </View>
                <Switch
                  value={dailyEnabled}
                  onValueChange={setDailyEnabled}
                  trackColor={{ false: COLORS.border, true: COLORS.primary }}
                  thumbColor={dailyEnabled ? 'white' : COLORS.textMuted}
                />
              </View>

              {(dailyEnabled || periodicEnabled) && (
                <View style={styles.datesContainer}>
                  <Text style={styles.inputLabel}>{t('notifications.dailyHourLabel')}</Text>
                  <View style={styles.datesGrid}>
                    {PUSH_HOURS.map(hour => (
                      <TouchableOpacity
                        key={hour}
                        style={[styles.dateButton, styles.hourButton, dailyHour === hour && styles.dateButtonSelected]}
                        onPress={() => setDailyHour(hour)}
                      >
                        <Text style={[styles.dateButtonText, dailyHour === hour && styles.dateButtonTextSelected]}>
                          {formatHour(hour)}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                  <Text style={styles.inputHint}>{t('notifications.dailyHourHint')}</Text>
                </View>
              )}
            </View>

            <View style={styles.section}>
              <View style={styles.sectionHeader}>
                <View style={[styles.sectionIcon, { backgroundColor: withAlpha(COLORS.primary, 0.15) }]}>
                  <Ionicons name="calendar" size={24} color={COLORS.primary} />
                </View>
                <View style={styles.sectionTitleContainer}>
                  <Text style={styles.sectionTitle}>{t('notifications.periodicTitle')}</Text>
                  <Text style={styles.sectionSubtitle}>{t('notifications.periodicSubtitle')}</Text>
                </View>
                <Switch
                  value={periodicEnabled}
                  onValueChange={setPeriodicEnabled}
                  trackColor={{ false: COLORS.border, true: COLORS.primary }}
                  thumbColor={periodicEnabled ? 'white' : COLORS.textMuted}
                />
              </View>

              {periodicEnabled && (
                <View style={styles.datesContainer}>
                  <Text style={styles.inputLabel}>{t('notifications.selectDatesLabel')}</Text>
                  <View style={styles.datesGrid}>
                    {DAYS_OF_MONTH.map(day => (
                      <TouchableOpacity
                        key={day}
                        style={[
                          styles.dateButton,
                          selectedDates.includes(day) && styles.dateButtonSelected
                        ]}
                        onPress={() => toggleDate(day)}
                      >
                        <Text style={[
                          styles.dateButtonText,
                          selectedDates.includes(day) && styles.dateButtonTextSelected
                        ]}>
                          {day}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                  {selectedDates.length > 0 && (
                    <Text style={styles.selectedDatesText}>
                      {t('notifications.selectedDatesLabel')}: {selectedDates.join(', ')}
                    </Text>
                  )}
                  <Text style={styles.inputHint}>
                    {t('notifications.periodicHint').replace('{{time}}', formatHour(dailyHour))}
                  </Text>
                </View>
              )}
            </View>

            <View style={styles.infoCard}>
              <Ionicons name="information-circle" size={24} color={COLORS.textMuted} />
              <Text style={styles.infoText}>
                {t('notifications.pushInfo')}
              </Text>
            </View>
          </ScrollView>

          <View style={styles.footer}>
            <TouchableOpacity 
              style={[styles.saveButton, saving && styles.saveButtonDisabled]}
              onPress={handleSave}
              disabled={saving}
            >
              {saving ? (
                <ActivityIndicator color="white" />
              ) : (
                <Text style={styles.saveButtonText}>{t('notifications.save')}</Text>
              )}
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: {
    flex: 1,
  },
  overlay: {
    flex: 1,
    backgroundColor: withAlpha(COLORS.background, 0.85),
  },
  container: {
    flex: 1,
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: 16,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.surface,
  },
  backButton: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: COLORS.surface,
    justifyContent: 'center',
    alignItems: 'center',
  },
  title: {
    fontSize: 18,
    fontWeight: 'bold',
    color: 'white',
  },
  content: {
    flex: 1,
    padding: 16,
  },
  section: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 16,
    marginBottom: 16,
  },
  sectionHeader: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  sectionIcon: {
    width: 48,
    height: 48,
    borderRadius: 12,
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 12,
  },
  sectionTitleContainer: {
    flex: 1,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
  },
  sectionSubtitle: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  inputLabel: {
    fontSize: 14,
    color: COLORS.textSecondary,
    marginBottom: 8,
  },
  inputHint: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 8,
  },
  datesContainer: {
    marginTop: 16,
    paddingTop: 16,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
  datesGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 8,
  },
  dateButton: {
    width: 44,
    height: 44,
    borderRadius: 12,
    backgroundColor: COLORS.background,
    justifyContent: 'center',
    alignItems: 'center',
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  hourButton: {
    width: 64,
  },
  dateButtonSelected: {
    backgroundColor: COLORS.primary,
    borderColor: COLORS.primary,
  },
  dateButtonText: {
    fontSize: 14,
    color: COLORS.textSecondary,
    fontWeight: '500',
  },
  dateButtonTextSelected: {
    color: 'white',
  },
  selectedDatesText: {
    fontSize: 12,
    color: COLORS.primary,
    marginTop: 12,
  },
  infoCard: {
    flexDirection: 'row',
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 16,
    gap: 12,
    marginBottom: 16,
  },
  infoText: {
    flex: 1,
    fontSize: 13,
    color: COLORS.textMuted,
    lineHeight: 20,
  },
  footer: {
    padding: 16,
    borderTopWidth: 1,
    borderTopColor: COLORS.surface,
  },
  saveButton: {
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    padding: 16,
    alignItems: 'center',
  },
  saveButtonDisabled: {
    opacity: 0.6,
  },
  saveButtonText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
  },
});
