import React, { useEffect, useState } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  ActivityIndicator,
  ImageBackground,
  Linking,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router, useLocalSearchParams } from 'expo-router';
import { format } from 'date-fns/format';
import { api } from '../src/services/api';
import { useAuth } from '../src/contexts/AuthContext';
import { useTranslation } from '../src/i18n';
import { ScreenEnter } from '../src/components';
import { usePlanStatus } from '../src/queries/usePlanStatus';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatMoney } from '../src/utils/money';
import { Alert } from '../src/utils/alert';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

function day(iso: string | null): string {
  return iso ? format(new Date(iso), 'dd.MM.yyyy') : '';
}

function openCheckout(url: string) {
  if (Platform.OS === 'web') {
    window.location.href = url;
  } else {
    Linking.openURL(url);
  }
}

// The company's plan after the pilot: where it stands (in the pilot, paid
// until, read-only) and the founders' offer as the pilot agreement puts it -
// paid at once for 3 or 12 months, no subscription. Only the owner pays;
// a payment counts once Stripe confirms it to the server.
export default function PlansScreen() {
  const { user } = useAuth();
  const { t } = useTranslation();
  const params = useLocalSearchParams<{ purchase?: string }>();
  const { data: status, isLoading, refetch } = usePlanStatus(user?.company_id);
  const [buying, setBuying] = useState<number | null>(null);

  // Back from Stripe: the plan arrives with Stripe's message, within moments.
  useEffect(() => {
    if (params.purchase !== 'success') return;
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      refetch();
      if (tries >= 12) clearInterval(timer);
    }, 5000);
    return () => clearInterval(timer);
  }, [params.purchase, refetch]);

  const buy = async (months: number) => {
    setBuying(months);
    try {
      const { checkout_url } = await api.startFounderCheckout(months);
      openCheckout(checkout_url);
    } catch (error: any) {
      Alert.alert(t('common.error'), error?.message || '');
    } finally {
      setBuying(null);
    }
  };

  const offer = status?.founder;
  const paidUntil = status?.paid_until ?? null;
  const pilotUntil = status?.pilot_until ?? null;
  // Paid months start where the pilot ends, or where the paid ones end.
  const startsAt = paidUntil && new Date(paidUntil) > new Date()
    ? paidUntil
    : pilotUntil && new Date(pilotUntil) > new Date() ? pilotUntil : null;

  let statusLine = '';
  if (status) {
    if (status.read_only) statusLine = t('plans.status.readOnly');
    else if (paidUntil && new Date(paidUntil) > new Date()) statusLine = t('plans.status.founder').replace('{date}', day(paidUntil));
    else if (status.lapsed) statusLine = t('plans.status.lapsed').replace('{date}', day(pilotUntil));
    else if (status.in_pilot) statusLine = t('plans.status.inPilot').replace('{date}', day(pilotUntil));
    else statusLine = t('plans.status.notInPilot');
  }

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity style={styles.backButton} onPress={() => (router.canGoBack() ? router.back() : router.replace('/'))}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>{t('plans.title')}</Text>
            <View style={styles.headerRight} />
          </View>

          {isLoading || !status ? (
            <View style={styles.loading}><ActivityIndicator color={COLORS.primary} /></View>
          ) : (
            <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
              {params.purchase === 'success' && (
                <View style={[styles.note, { borderColor: withAlpha(COLORS.success, 0.5) }]}>
                  <Ionicons name="checkmark-circle" size={18} color={COLORS.success} />
                  <Text style={styles.noteText}>{t('plans.purchase.success')}</Text>
                </View>
              )}
              {params.purchase === 'cancelled' && (
                <View style={styles.note}>
                  <Ionicons name="information-circle" size={18} color={COLORS.textSecondary} />
                  <Text style={styles.noteText}>{t('plans.purchase.cancelled')}</Text>
                </View>
              )}

              <View style={[styles.card, status.read_only && { borderColor: withAlpha(COLORS.warning, 0.55) }]}>
                <View style={styles.row}>
                  <Ionicons
                    name={status.read_only ? 'lock-closed' : paidUntil ? 'ribbon' : 'rocket-outline'}
                    size={18}
                    color={status.read_only ? COLORS.warning : COLORS.primary}
                  />
                  <Text style={styles.statusText}>{statusLine}</Text>
                </View>
              </View>

              {offer && (offer.open || paidUntil) && (
                <View style={[styles.card, styles.offerCard]}>
                  <Text style={styles.planName}>„{t('plans.founder.name')}“</Text>
                  <Text style={styles.price}>{t('plans.founder.perMonth').replace('{price}', formatMoney(offer.price_eur))}</Text>
                  <Text style={styles.lead}>{t('plans.founder.lead').replace('{credits}', String(offer.credits))}</Text>
                  <View style={styles.points}>
                    {[
                      t('plans.founder.atOnce'),
                      offer.months_left > 0
                        ? t('plans.founder.twelve').replace('{left}', String(offer.months_left))
                        : t('plans.founder.twelveUsed'),
                      t('plans.founder.refund'),
                    ].map((point) => (
                      <View key={point} style={styles.point}>
                        <Ionicons name="checkmark" size={15} color={COLORS.primary} style={{ marginTop: 2 }} />
                        <Text style={styles.pointText}>{point}</Text>
                      </View>
                    ))}
                  </View>

                  {offer.open && offer.options.length > 0 && (
                    status.billing && status.can_buy ? (
                      <View style={styles.options}>
                        {offer.options.map((option) => (
                          <TouchableOpacity
                            key={option.months}
                            style={[styles.optionButton, option.months === 12 && styles.optionButtonMain]}
                            onPress={() => buy(option.months)}
                            disabled={buying !== null}
                          >
                            {buying === option.months ? (
                              <ActivityIndicator size="small" color="white" />
                            ) : (
                              <Text style={styles.optionText}>
                                {t('plans.founder.option')
                                  .replace('{months}', String(option.months))
                                  .replace('{price}', formatMoney(option.price_eur))}
                              </Text>
                            )}
                          </TouchableOpacity>
                        ))}
                      </View>
                    ) : (
                      <Text style={styles.muted}>
                        {status.billing ? t('plans.founder.ownerOnly') : t('plans.founder.billingSoon')}
                      </Text>
                    )
                  )}
                  {offer.open && startsAt && (
                    <Text style={styles.muted}>{t('plans.founder.startsAt').replace('{date}', day(startsAt))}</Text>
                  )}
                  {offer.open && offer.until && (
                    <Text style={styles.muted}>{t('plans.founder.openUntil').replace('{date}', day(offer.until))}</Text>
                  )}
                </View>
              )}

              {status.in_pilot && (
                <TouchableOpacity style={styles.link} onPress={() => router.push('/pilot-agreement')}>
                  <Ionicons name="document-text-outline" size={16} color={COLORS.textSecondary} />
                  <Text style={styles.linkText}>{t('plans.agreement')}</Text>
                </TouchableOpacity>
              )}
            </ScrollView>
          )}
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: withAlpha(COLORS.background, 0.9) },
  container: { flex: 1 },
  header: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    paddingHorizontal: 16, paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: COLORS.border,
  },
  backButton: { padding: 8 },
  headerTitle: { fontSize: 18, fontWeight: '600', color: 'white' },
  headerRight: { width: 40 },
  loading: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  content: { padding: 16, gap: 14, paddingBottom: 40 },
  note: {
    flexDirection: 'row', alignItems: 'flex-start', gap: 8, padding: 12, borderRadius: 12,
    borderWidth: 1, borderColor: COLORS.border, backgroundColor: COLORS.surface,
  },
  noteText: { flex: 1, color: COLORS.textSecondary, fontSize: 13, lineHeight: 19 },
  card: { backgroundColor: COLORS.surface, borderRadius: 16, padding: 16, borderWidth: 1, borderColor: COLORS.border },
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
  statusText: { flex: 1, color: 'white', fontSize: 14, lineHeight: 20 },
  offerCard: { borderColor: withAlpha(COLORS.primary, 0.6), gap: 8 },
  planName: { color: 'white', fontSize: 20, fontWeight: '700' },
  price: { color: COLORS.primary, fontSize: 16, fontWeight: '700' },
  lead: { color: COLORS.textSecondary, fontSize: 13.5, lineHeight: 19 },
  points: { gap: 6, marginTop: 4 },
  point: { flexDirection: 'row', gap: 8 },
  pointText: { flex: 1, color: COLORS.textSecondary, fontSize: 13, lineHeight: 19 },
  options: { gap: 8, marginTop: 8 },
  optionButton: {
    borderRadius: 12, paddingVertical: 12, paddingHorizontal: 14, alignItems: 'center',
    borderWidth: 1, borderColor: COLORS.primary,
  },
  optionButtonMain: { backgroundColor: COLORS.primary },
  optionText: { color: 'white', fontSize: 14, fontWeight: '700' },
  muted: { color: COLORS.textMuted, fontSize: 12.5, lineHeight: 18 },
  link: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'center', padding: 8 },
  linkText: { color: COLORS.textSecondary, fontSize: 13, textDecorationLine: 'underline' },
});
