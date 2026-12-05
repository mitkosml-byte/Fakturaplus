import React, { useState } from 'react';
import {
  ScrollView,
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ActivityIndicator,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { useTranslation } from '../src/i18n';
import { downloadAndShareFile, NotLoggedInError } from '../src/utils/downloadFile';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';
import { toApiDate } from '../src/utils/periodRange';

export default function ExportScreen() {
  const { t } = useTranslation();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const [loading, setLoading] = useState<string | null>(null);
  const [ledgerPeriod, setLedgerPeriod] = useState<'thisMonth' | 'lastMonth'>('lastMonth');

  const downloadFile = async (endpoint: string, filename: string, loadingKey: string) => {
    setLoading(loadingKey);
    try {
      const { shared } = await downloadAndShareFile(endpoint, filename);
      if (!shared) {
        Haptics.success();
        Toast.success(t('export.fileSaved'));
      }
    } catch (error) {
      console.error('Export error:', error);
      if (error instanceof NotLoggedInError) {
        Alert.alert(t('common.error'), t('export.notLoggedIn'));
      } else {
        Alert.alert(t('common.error'), t('export.failed'));
      }
    } finally {
      setLoading(null);
    }
  };

  const exportData = (format: 'excel' | 'pdf') => {
    const endpoint = format === 'excel'
      ? '/api/export/invoices/excel'
      : '/api/export/invoices/pdf';
    const filename = `invoices_${new Date().toISOString().slice(0, 10)}.${format === 'excel' ? 'xlsx' : 'pdf'}`;
    downloadFile(endpoint, filename, format);
  };

  const exportVatLedger = () => {
    const now = new Date();
    const targetMonth = ledgerPeriod === 'lastMonth' ? now.getMonth() - 1 : now.getMonth();
    const start = new Date(now.getFullYear(), targetMonth, 1);
    const end = new Date(now.getFullYear(), targetMonth + 1, 0);
    const toDateStr = toApiDate;
    const endpoint = `/api/export/vat-ledger/excel?start_date=${toDateStr(start)}&end_date=${toDateStr(end)}`;
    const filename = `dnevnik_${toDateStr(start).slice(0, 7)}.xlsx`;
    downloadFile(endpoint, filename, 'ledger');
  };

  if (!hasPermission('export_data')) {
    return <AccessDenied />;
  }

  return (
    <ScreenEnter>
    <View style={styles.container}>
      <SafeAreaView style={styles.safeArea} edges={['top']}>
        {/* Header */}
        <View style={styles.header}>
          <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
            <Ionicons name="arrow-back" size={24} color="white" />
          </TouchableOpacity>
          <Text style={styles.headerTitle}>{t('export.title')}</Text>
          <View style={{ width: 40 }} />
        </View>

        {/* Scrolls: on a phone the cards are taller than the screen, and
            without it they ran out under it (a white band on the web). */}
        <ScrollView style={styles.scroll} contentContainerStyle={styles.content}>
          <Text style={styles.subtitle}>{t('export.subtitle')}</Text>

          {/* The month's pack for the accountant: everything in one go */}
          <TouchableOpacity style={styles.exportCard} onPress={() => router.push('/accountant-pack')}>
            <View style={[styles.iconContainer, { backgroundColor: withAlpha(COLORS.primary, 0.2) }]}>
              <Ionicons name="briefcase" size={32} color={COLORS.primary} />
            </View>
            <View style={styles.cardContent}>
              <Text style={styles.cardTitle}>{t('accountantPack.title')}</Text>
              <Text style={styles.cardDesc}>{t('accountantPack.exportDesc')}</Text>
            </View>
            <Ionicons name="chevron-forward" size={24} color={COLORS.textMuted} />
          </TouchableOpacity>

          {/* VAT Ledger Export */}
          <View style={styles.ledgerCard}>
            <View style={styles.ledgerHeader}>
              <View style={[styles.iconContainer, { backgroundColor: withAlpha(COLORS.primary, 0.2), marginRight: 12 }]}>
                <Ionicons name="albums" size={28} color={COLORS.primary} />
              </View>
              <View style={styles.cardContent}>
                <Text style={styles.cardTitle}>{t('export.vatLedger')}</Text>
                <Text style={styles.cardDesc}>{t('export.vatLedgerDesc')}</Text>
              </View>
            </View>

            <View style={styles.ledgerPeriodRow}>
              <TouchableOpacity
                style={[styles.ledgerPeriodChip, ledgerPeriod === 'lastMonth' && styles.ledgerPeriodChipActive]}
                onPress={() => setLedgerPeriod('lastMonth')}
              >
                <Text style={[styles.ledgerPeriodText, ledgerPeriod === 'lastMonth' && styles.ledgerPeriodTextActive]}>
                  {t('export.lastMonth')}
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.ledgerPeriodChip, ledgerPeriod === 'thisMonth' && styles.ledgerPeriodChipActive]}
                onPress={() => setLedgerPeriod('thisMonth')}
              >
                <Text style={[styles.ledgerPeriodText, ledgerPeriod === 'thisMonth' && styles.ledgerPeriodTextActive]}>
                  {t('export.thisMonth')}
                </Text>
              </TouchableOpacity>
            </View>

            <TouchableOpacity
              style={styles.ledgerDownloadButton}
              onPress={exportVatLedger}
              disabled={loading !== null}
            >
              {loading === 'ledger' ? (
                <ActivityIndicator color="white" />
              ) : (
                <>
                  <Ionicons name="download" size={18} color="white" />
                  <Text style={styles.ledgerDownloadText}>{t('export.download')}</Text>
                </>
              )}
            </TouchableOpacity>
          </View>

          {/* Excel Export */}
          <TouchableOpacity 
            style={styles.exportCard}
            onPress={() => exportData('excel')}
            disabled={loading !== null}
          >
            <View style={[styles.iconContainer, { backgroundColor: 'rgba(16, 185, 129, 0.2)' }]}>
              <Ionicons name="document-text" size={32} color={COLORS.success} />
            </View>
            <View style={styles.cardContent}>
              <Text style={styles.cardTitle}>{t('export.excel')}</Text>
              <Text style={styles.cardDesc}>{t('export.excelDesc')}</Text>
            </View>
            {loading === 'excel' ? (
              <ActivityIndicator color={COLORS.success} />
            ) : (
              <Ionicons name="download-outline" size={24} color={COLORS.textMuted} />
            )}
          </TouchableOpacity>

          {/* PDF Export */}
          <TouchableOpacity 
            style={styles.exportCard}
            onPress={() => exportData('pdf')}
            disabled={loading !== null}
          >
            <View style={[styles.iconContainer, { backgroundColor: 'rgba(239, 68, 68, 0.2)' }]}>
              <Ionicons name="document" size={32} color={COLORS.danger} />
            </View>
            <View style={styles.cardContent}>
              <Text style={styles.cardTitle}>{t('export.pdf')}</Text>
              <Text style={styles.cardDesc}>{t('export.pdfDesc')}</Text>
            </View>
            {loading === 'pdf' ? (
              <ActivityIndicator color={COLORS.danger} />
            ) : (
              <Ionicons name="download-outline" size={24} color={COLORS.textMuted} />
            )}
          </TouchableOpacity>

          <View style={styles.infoBox}>
            <Ionicons name="information-circle" size={20} color={COLORS.primary} />
            <Text style={styles.infoText}>{t('export.info')}</Text>
          </View>

          <TouchableOpacity style={styles.statsLinkCard} onPress={() => router.push('/(tabs)/stats')}>
            <Ionicons name="stats-chart" size={20} color={COLORS.primary} />
            <Text style={styles.statsLinkText}>{t('export.statsExportHint')}</Text>
            <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
          </TouchableOpacity>
        </ScrollView>
      </SafeAreaView>
    </View>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: COLORS.background,
  },
  safeArea: {
    flex: 1,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    backgroundColor: COLORS.surface,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: 'white',
  },
  scroll: {
    flex: 1,
  },
  content: {
    padding: 20,
    paddingBottom: 40,
  },
  subtitle: {
    fontSize: 14,
    color: COLORS.textSecondary,
    marginBottom: 24,
    textAlign: 'center',
  },
  ledgerCard: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
    marginBottom: 16,
    borderWidth: 1,
    borderColor: `${COLORS.primary}40`,
  },
  ledgerHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: 16,
  },
  ledgerPeriodRow: {
    flexDirection: 'row',
    gap: 8,
    marginBottom: 14,
  },
  ledgerPeriodChip: {
    flex: 1,
    // minWidth: 0 overrides flex items' web default of min-width: auto,
    // which refuses to shrink a chip below its text's natural width and
    // overflows a longer label past its border instead of wrapping.
    minWidth: 0,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: COLORS.background,
    alignItems: 'center',
  },
  ledgerPeriodChipActive: {
    backgroundColor: COLORS.primary,
  },
  ledgerPeriodText: {
    fontSize: 13,
    color: COLORS.textSecondary,
    fontWeight: '500',
    textAlign: 'center',
  },
  ledgerPeriodTextActive: {
    color: 'white',
  },
  ledgerDownloadButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    backgroundColor: COLORS.primary,
    borderRadius: 10,
    paddingVertical: 12,
  },
  ledgerDownloadText: {
    color: 'white',
    fontSize: 15,
    fontWeight: '600',
  },
  exportCard: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
    marginBottom: 16,
  },
  iconContainer: {
    width: 56,
    height: 56,
    borderRadius: 14,
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 16,
  },
  cardContent: {
    flex: 1,
  },
  cardTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: 'white',
  },
  cardDesc: {
    fontSize: 13,
    color: COLORS.textMuted,
    marginTop: 4,
  },
  infoBox: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    backgroundColor: `${COLORS.primary}20`,
    borderRadius: 12,
    padding: 16,
    marginTop: 24,
    gap: 12,
  },
  infoText: {
    flex: 1,
    color: COLORS.textSecondary,
    fontSize: 13,
    lineHeight: 20,
  },
  statsLinkCard: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 14,
    marginTop: 12,
    gap: 10,
  },
  statsLinkText: {
    flex: 1,
    color: COLORS.textSubtle,
    fontSize: 13,
  },
});
