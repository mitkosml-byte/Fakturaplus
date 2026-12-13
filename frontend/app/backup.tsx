import React, { useState, useEffect, useCallback } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  ImageBackground,
  Share,
  Platform,
  Switch,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import { Alert } from '../src/utils/alert';
import * as DocumentPicker from 'expo-document-picker';
import { api, type BackupRestoreResult } from '../src/services/api';
import { format } from 'date-fns/format';
import { parseISO } from 'date-fns/parseISO';
import { PasswordPrompt } from '../src/components/PasswordPrompt';
import { Toast } from '../src/utils/toast';
import { useTranslation, useLanguageStore } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function BackupScreen() {
  const { t, dateLocale } = useTranslation();
  const { isOwner } = useAuth();
  const { language } = useLanguageStore();
  
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [backupStatus, setBackupStatus] = useState<{
    has_backup: boolean;
    last_backup_date: string | null;
    file_name?: string;
    statistics?: { invoices: number; revenues: number; expenses: number };
    monthly_email?: boolean;
    email_available?: boolean;
    email_password_set?: boolean;
    daily?: { enabled: boolean; keep_days: number; last_day: string | null };
  } | null>(null);
  const [savingMonthly, setSavingMonthly] = useState(false);
  // The days kept by the daily backup outside the database (P1-3).
  const [dailyDays, setDailyDays] = useState<{ day: string; size_bytes: number }[]>([]);
  const [showAllDays, setShowAllDays] = useState(false);
  // A password asked for: a new one for the emailed backup, or the one that
  // opens a locked file.
  const [prompt, setPrompt] = useState<null | 'email' | 'file'>(null);
  const [promptBusy, setPromptBusy] = useState(false);
  const [promptError, setPromptError] = useState<string | null>(null);
  const [pendingFile, setPendingFile] = useState<{ name: string; base64: string } | null>(null);

  // A copy of the data by email every month, locked with a password: the
  // first time, the password is chosen before it turns on.
  const toggleMonthlyEmail = async (value: boolean) => {
    if (value && !backupStatus?.email_password_set) {
      setPromptError(null);
      setPrompt('email');
      return;
    }
    setSavingMonthly(true);
    try {
      await api.setMonthlyBackupEmail(value);
      setBackupStatus((prev) => (prev ? { ...prev, monthly_email: value } : prev));
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSavingMonthly(false);
    }
  };
  const [isCreatingBackup, setIsCreatingBackup] = useState(false);
  const [isRestoring, setIsRestoring] = useState(false);

  const savePassword = async (password: string) => {
    setPromptBusy(true);
    setPromptError(null);
    try {
      const result = await api.setMonthlyBackupEmail(true, password);
      setBackupStatus((prev) => (prev ? { ...prev, monthly_email: result.monthly_email, email_password_set: result.password_set } : prev));
      setPrompt(null);
      Toast.success(t('backup.passwordSaved'));
    } catch (error: any) {
      setPromptError(error.message);
    } finally {
      setPromptBusy(false);
    }
  };

  const loadBackupStatus = useCallback(async () => {
    try {
      const status = await api.getBackupStatus();
      setBackupStatus(status);
      if (status.daily?.enabled) {
        const daily = await api.getDailyBackups().catch(() => null);
        setDailyDays(daily?.days ?? []);
      }
    } catch (error) {
      console.error('Error loading backup status:', error);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBackupStatus();
  }, [loadBackupStatus]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    await loadBackupStatus();
    setRefreshing(false);
  }, [loadBackupStatus]);

  // What a backup holds: the three main sections, then everything else
  // (team, payroll, schedule, assets, receivables, settings...) as one line.
  const backupSummary = (stats: {
    invoice_count: number; revenue_count: number; expense_count: number; total_records?: number;
  }) => {
    const main = stats.invoice_count + stats.revenue_count + stats.expense_count;
    const other = Math.max((stats.total_records ?? main) - main, 0);
    return `📊 ${t('backup.statistics')}:\n• ${t('backup.invoices')}: ${stats.invoice_count}\n• ${t('backup.revenues')}: ${stats.revenue_count}\n• ${t('backup.expenses')}: ${stats.expense_count}`
      + (other > 0 ? `\n• ${t('backup.otherRecords')}: ${other}` : '');
  };

  const handleCreateBackup = async () => {
    setIsCreatingBackup(true);
    try {
      // Create backup from server
      const backupData = await api.createBackup();
      
      // Convert to JSON string
      const jsonString = JSON.stringify(backupData, null, 2);
      const fileName = `invoice_backup_${format(new Date(), 'yyyy-MM-dd_HH-mm')}.json`;

      if (Platform.OS === 'web') {
        // expo-file-system/expo-sharing have no real backing on web; save
        // the JSON via a temporary <a download> link instead (same
        // approach as src/utils/downloadFile.ts).
        const blob = new Blob([jsonString], { type: 'application/json' });
        const objectUrl = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = objectUrl;
        link.download = fileName;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(objectUrl);

        Alert.alert(t('backup.successTitle'), `${t('backup.backupCreated')}\n\n${backupSummary(backupData.statistics)}`);
      } else {
        // The top-level "expo-file-system" export is SDK 54's new
        // File/Directory API, which no longer includes documentDirectory/
        // writeAsStringAsync - those now live under the legacy subpath.
        const FileSystem = require('expo-file-system/legacy');
        const Sharing = require('expo-sharing');

        const docDir = FileSystem.documentDirectory || FileSystem.cacheDirectory || '';
        const fileUri = `${docDir}${fileName}`;

        await FileSystem.writeAsStringAsync(fileUri, jsonString);

        const isSharingAvailable = await Sharing.isAvailableAsync();

        if (isSharingAvailable) {
          await Sharing.shareAsync(fileUri, {
            mimeType: 'application/json',
            dialogTitle: t('backup.saveFile'),
          });

          Alert.alert(
            t('backup.successTitle'),
            `${t('backup.backupCreated')}\n\n${backupSummary(backupData.statistics)}\n\n${t('backup.saveFile')}`
          );
        } else {
          Alert.alert(
            t('backup.backupCreated'),
            `${t('backup.sharingNotAvailable')}\n\n${t('backup.file')}: ${fileName}`
          );
        }
      }

      // Update status
      await loadBackupStatus();
      
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message || t('backup.createError'));
    } finally {
      setIsCreatingBackup(false);
    }
  };

  // What a restore brought back, already there, or skipped.
  const showRestoreResult = (restoreResult: BackupRestoreResult) => {
                const skippedTotal = restoreResult.skipped
                  ? restoreResult.skipped.total ?? (restoreResult.skipped.invoices + restoreResult.skipped.revenues + restoreResult.skipped.expenses)
                  : 0;
                const notes = [
                  restoreResult.already_present ? `ℹ️ ${t('backup.alreadyPresent')}: ${restoreResult.already_present}` : '',
                  restoreResult.not_in_team ? `ℹ️ ${t('backup.notInTeam')}: ${restoreResult.not_in_team}` : '',
                  restoreResult.completed ? `ℹ️ ${t('backup.completed')}: ${restoreResult.completed}` : '',
                  restoreResult.company_filled?.length ? `ℹ️ ${t('backup.companyFilled')}` : '',
                  skippedTotal > 0 ? `⚠️ ${t('backup.skippedRecords')}: ${skippedTotal}` : '',
                ].filter(Boolean).join('\n');
                const other = restoreResult.restored.other ?? 0;

                Alert.alert(
                  t('backup.successTitle'),
                  `${t('backup.restored')}\n\n📊 ${t('backup.restoredRecords')}:\n• ${t('backup.invoices')}: ${restoreResult.restored.invoices}\n• ${t('backup.revenues')}: ${restoreResult.restored.revenues}\n• ${t('backup.expenses')}: ${restoreResult.restored.expenses}${other > 0 ? `\n• ${t('backup.otherRecords')}: ${other}` : ''}${notes ? `\n\n${notes}` : ''}`
                );
  };

  // The file as it is (plain, gzip-ed, or the emailed one locked with the
  // password): the server reads it; a locked one asks for the password.
  const restoreFile = async (file: { name: string; base64: string }, password?: string) => {
    setIsRestoring(true);
    if (password) setPromptBusy(true);
    try {
      const restoreResult = await api.restoreBackupFile(file.base64, password);
      setPrompt(null);
      setPendingFile(null);
      showRestoreResult(restoreResult);
      await loadBackupStatus();
    } catch (error: any) {
      if (error?.code === 'backup_password_needed' || error?.code === 'backup_password_wrong') {
        setPendingFile(file);
        setPromptError(error.code === 'backup_password_wrong' ? error.message : null);
        setPrompt('file');
      } else {
        setPrompt(null);
        Alert.alert(t('common.error'), error.message || t('backup.restoreError'));
      }
    } finally {
      setIsRestoring(false);
      setPromptBusy(false);
    }
  };

  // The picked file's bytes as base64 - on the web from the browser's File,
  // on a phone through expo-file-system/legacy (see handleCreateBackup).
  const fileAsBase64 = async (file: DocumentPicker.DocumentPickerAsset): Promise<string> => {
    if (Platform.OS === 'web') {
      const bytes = new Uint8Array(await file.file!.arrayBuffer());
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000) as unknown as number[]);
      }
      return btoa(binary);
    }
    return require('expo-file-system/legacy').readAsStringAsync(file.uri, { encoding: 'base64' });
  };

  const handleRestoreBackup = async () => {
    try {
      // Any file: the one made here (.json), packed (.json.gz) or the one
      // from the email (.fpbak).
      const result = await DocumentPicker.getDocumentAsync({
        type: '*/*',
        copyToCacheDirectory: true,
      });
      
      if (result.canceled) {
        return;
      }
      
      const file = result.assets[0];
      
      // Show confirmation
      Alert.alert(
        t('backup.confirmation'),
        `${t('backup.restoreQuestion')}\n${file.name}?\n\n⚠️ ${t('backup.restoreWarning')}`,
        [
          { text: t('common.cancel'), style: 'cancel' },
          {
            text: t('backup.restoreButton'),
            style: 'destructive',
            onPress: async () => {
              try {
                await restoreFile({ name: file.name, base64: await fileAsBase64(file) });
              } catch (error: any) {
                Alert.alert(t('common.error'), error.message || t('backup.restoreError'));
              }
            },
          },
        ]
      );
      
    } catch (error: any) {
      Alert.alert(
        language === 'bg' ? 'Грешка' : 'Error', 
        error.message || (language === 'bg' ? 'Неуспешен избор на файл' : 'Failed to select file')
      );
    }
  };

  const restoreDay = (day: string) => {
    const label = format(parseISO(day), 'd MMMM yyyy', { locale: dateLocale });
    Alert.alert(
      t('backup.confirmation'),
      `${t('backup.dailyQuestion').replace('{day}', label)}\n\n⚠️ ${t('backup.restoreWarning')}`,
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('backup.restoreButton'),
          style: 'destructive',
          onPress: async () => {
            setIsRestoring(true);
            try {
              showRestoreResult(await api.restoreDailyBackup(day));
              await loadBackupStatus();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message || t('backup.restoreError'));
            } finally {
              setIsRestoring(false);
            }
          },
        },
      ],
    );
  };

  if (!isOwner) {
    return <AccessDenied />;
  }

  if (loading) {
    return (
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.loadingContainer}>
            <ActivityIndicator size="large" color={COLORS.success} />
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
          {/* Header */}
          <View style={styles.header}>
            <TouchableOpacity style={styles.backButton} onPress={() => router.back()}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>{t('backup.title')}</Text>
            <View style={styles.headerRight} />
          </View>

          <ScrollView 
            style={styles.scrollView}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={onRefresh}
                colors={[COLORS.success]}
                tintColor={COLORS.success}
              />
            }
          >
            {/* Info Card */}
            <View style={styles.infoCard}>
              <Ionicons name="cloud-upload" size={32} color={COLORS.success} />
              <View style={styles.infoTextContainer}>
                <Text style={styles.infoTitle}>{t('backup.infoTitle')}</Text>
                <Text style={styles.infoDescription}>
                  {t('backup.infoDescription')}
                </Text>
              </View>
            </View>

            {/* Status Card */}
            <View style={styles.statusCard}>
              <Text style={styles.sectionTitle}>{t('backup.status')}</Text>
              
              {backupStatus?.has_backup ? (
                <>
                  <View style={styles.statusRow}>
                    <Ionicons name="checkmark-circle" size={20} color={COLORS.success} />
                    <Text style={styles.statusText}>{t('backup.lastBackup')}:</Text>
                    <Text style={styles.statusValue}>
                      {backupStatus.last_backup_date 
                        ? format(new Date(backupStatus.last_backup_date), "d MMM yyyy, HH:mm", { locale: dateLocale })
                        : t('backup.unknown')}
                    </Text>
                  </View>
                  
                  {backupStatus.statistics && (
                    <View style={styles.statisticsContainer}>
                      <View style={styles.statItem}>
                        <Ionicons name="document-text" size={18} color={COLORS.primary} />
                        <Text style={styles.statValue}>{backupStatus.statistics.invoices}</Text>
                        <Text style={styles.statLabel}>{t('backup.invoices')}</Text>
                      </View>
                      <View style={styles.statItem}>
                        <Ionicons name="cash" size={18} color={COLORS.success} />
                        <Text style={styles.statValue}>{backupStatus.statistics.revenues}</Text>
                        <Text style={styles.statLabel}>{t('backup.revenues')}</Text>
                      </View>
                      <View style={styles.statItem}>
                        <Ionicons name="cart" size={18} color={COLORS.danger} />
                        <Text style={styles.statValue}>{backupStatus.statistics.expenses}</Text>
                        <Text style={styles.statLabel}>{t('backup.expenses')}</Text>
                      </View>
                    </View>
                  )}
                </>
              ) : (
                <View style={styles.statusRow}>
                  <Ionicons name="alert-circle" size={20} color={COLORS.warning} />
                  <Text style={styles.statusText}>{t('backup.noBackup')}</Text>
                </View>
              )}
              {backupStatus?.email_available && (
                <View style={[styles.statusRow, { marginTop: 12 }]}>
                  <Ionicons name="mail-outline" size={20} color={COLORS.primary} />
                  <View style={{ flex: 1 }}>
                    <Text style={styles.statusText}>{t('backup.monthlyEmail')}</Text>
                    <Text style={styles.monthlyHint}>{t('backup.monthlyEmailHint')}</Text>
                    {backupStatus.email_password_set && (
                      <TouchableOpacity onPress={() => { setPromptError(null); setPrompt('email'); }} hitSlop={6} accessibilityRole="button">
                        <Text style={styles.linkText}>{t('backup.passwordSet')} · {t('backup.passwordChange')}</Text>
                      </TouchableOpacity>
                    )}
                  </View>
                  <Switch
                    value={!!backupStatus.monthly_email}
                    onValueChange={toggleMonthlyEmail}
                    disabled={savingMonthly}
                    accessibilityLabel={t('backup.monthlyEmail')}
                  />
                </View>
              )}
            </View>

            {/* The daily backup outside the database (P1-3). */}
            {backupStatus?.daily?.enabled && (
              <View style={styles.statusCard}>
                <Text style={styles.sectionTitle}>{t('backup.dailyTitle')}</Text>
                <Text style={styles.monthlyHint}>
                  {t('backup.dailyText').replace('{days}', String(backupStatus.daily.keep_days))}
                </Text>
                {dailyDays.length === 0 ? (
                  <Text style={[styles.statusText, { marginTop: 10 }]}>{t('backup.dailyNone')}</Text>
                ) : (
                  (showAllDays ? dailyDays : dailyDays.slice(0, 5)).map((entry) => (
                    <View key={entry.day} style={styles.dailyRow}>
                      <Ionicons name="calendar-outline" size={18} color={COLORS.success} />
                      <Text style={styles.dailyDay}>{format(parseISO(entry.day), 'd MMMM yyyy', { locale: dateLocale })}</Text>
                      <TouchableOpacity
                        onPress={() => restoreDay(entry.day)}
                        disabled={isRestoring}
                        hitSlop={6}
                        accessibilityRole="button"
                      >
                        <Text style={styles.linkText}>{t('backup.dailyRestore')}</Text>
                      </TouchableOpacity>
                    </View>
                  ))
                )}
                {!showAllDays && dailyDays.length > 5 && (
                  <TouchableOpacity onPress={() => setShowAllDays(true)} hitSlop={6} accessibilityRole="button">
                    <Text style={[styles.linkText, { marginTop: 10 }]}>{t('backup.dailyShowAll')}</Text>
                  </TouchableOpacity>
                )}
              </View>
            )}

            {/* Actions */}
            <View style={styles.actionsContainer}>
              <TouchableOpacity
                style={[styles.actionButton, styles.backupButton, isCreatingBackup && styles.buttonDisabled]}
                onPress={handleCreateBackup}
                disabled={isCreatingBackup || isRestoring}
              >
                {isCreatingBackup ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <>
                    <Ionicons name="cloud-upload" size={24} color="white" />
                    <Text style={styles.actionButtonText}>{t('backup.create')}</Text>
                  </>
                )}
              </TouchableOpacity>
              
              <TouchableOpacity
                style={[styles.actionButton, styles.restoreButton, isRestoring && styles.buttonDisabled]}
                onPress={handleRestoreBackup}
                disabled={isCreatingBackup || isRestoring}
              >
                {isRestoring ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <>
                    <Ionicons name="cloud-download" size={24} color="white" />
                    <Text style={styles.actionButtonText}>{t('backup.restore')}</Text>
                  </>
                )}
              </TouchableOpacity>
            </View>

            {/* Instructions */}
            <View style={styles.instructionsCard}>
              <Text style={styles.instructionsTitle}>📖 {t('backup.howToUse')}</Text>
              
              <View style={styles.instruction}>
                <View style={styles.instructionNumber}>
                  <Text style={styles.instructionNumberText}>1</Text>
                </View>
                <Text style={styles.instructionText}>
                  {t('backup.step1')}
                </Text>
              </View>
              
              <View style={styles.instruction}>
                <View style={styles.instructionNumber}>
                  <Text style={styles.instructionNumberText}>2</Text>
                </View>
                <Text style={styles.instructionText}>
                  {t('backup.step2')}
                </Text>
              </View>
              
              <View style={styles.instruction}>
                <View style={styles.instructionNumber}>
                  <Text style={styles.instructionNumberText}>3</Text>
                </View>
                <Text style={styles.instructionText}>
                  {t('backup.step3')}
                </Text>
              </View>
            </View>

          </ScrollView>
          <PasswordPrompt
            visible={prompt !== null}
            title={prompt === 'file' ? t('backup.filePasswordTitle') : t('backup.passwordTitle')}
            text={prompt === 'file' ? t('backup.filePasswordText') : t('backup.passwordText')}
            confirmLabel={prompt === 'file' ? t('backup.passwordOpen') : t('backup.passwordSave')}
            repeat={prompt === 'email'}
            minLength={prompt === 'email' ? 8 : 1}
            busy={promptBusy}
            error={promptError}
            onCancel={() => { setPrompt(null); setPendingFile(null); }}
            onSubmit={(password) => {
              if (prompt === 'email') savePassword(password);
              else if (pendingFile) restoreFile(pendingFile, password);
            }}
          />
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  monthlyHint: { fontSize: 12, color: COLORS.textMuted, marginTop: 2 },
  linkText: { fontSize: 13, color: COLORS.primary, fontWeight: '600', marginTop: 6 },
  dailyRow: {
    flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10,
    borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: COLORS.border, marginTop: 6,
  },
  dailyDay: { flex: 1, fontSize: 14, color: 'white' },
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
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: 'white',
  },
  headerRight: {
    width: 40,
  },
  scrollView: {
    flex: 1,
    padding: 16,
  },
  infoCard: {
    flexDirection: 'row',
    backgroundColor: 'rgba(16, 185, 129, 0.15)',
    borderRadius: 16,
    padding: 20,
    marginBottom: 20,
    alignItems: 'center',
    gap: 16,
    borderWidth: 1,
    borderColor: 'rgba(16, 185, 129, 0.3)',
  },
  infoTextContainer: {
    flex: 1,
  },
  infoTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: COLORS.success,
    marginBottom: 4,
  },
  infoDescription: {
    fontSize: 14,
    color: COLORS.textSubtle,
    lineHeight: 20,
  },
  statusCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
    marginBottom: 20,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
    marginBottom: 16,
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginBottom: 8,
  },
  statusText: {
    fontSize: 14,
    color: COLORS.textSecondary,
  },
  statusValue: {
    fontSize: 14,
    color: 'white',
    fontWeight: '500',
  },
  statisticsContainer: {
    flexDirection: 'row',
    justifyContent: 'space-around',
    marginTop: 16,
    paddingTop: 16,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
  statItem: {
    alignItems: 'center',
    gap: 4,
  },
  statValue: {
    fontSize: 20,
    fontWeight: 'bold',
    color: 'white',
  },
  statLabel: {
    fontSize: 12,
    color: COLORS.textMuted,
  },
  actionsContainer: {
    gap: 12,
    marginBottom: 20,
  },
  actionButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    padding: 18,
    borderRadius: 14,
    gap: 12,
  },
  backupButton: {
    backgroundColor: COLORS.success,
  },
  restoreButton: {
    backgroundColor: COLORS.info,
  },
  buttonDisabled: {
    opacity: 0.6,
  },
  actionButtonText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
  },
  instructionsCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
    marginBottom: 32,
  },
  instructionsTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
    marginBottom: 16,
  },
  instruction: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 12,
    marginBottom: 12,
  },
  instructionNumber: {
    width: 24,
    height: 24,
    borderRadius: 12,
    backgroundColor: COLORS.primary,
    justifyContent: 'center',
    alignItems: 'center',
  },
  instructionNumberText: {
    color: 'white',
    fontSize: 12,
    fontWeight: 'bold',
  },
  instructionText: {
    flex: 1,
    fontSize: 14,
    color: COLORS.textSubtle,
    lineHeight: 20,
  },
});
