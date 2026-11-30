import React, { useCallback, useState } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  ActivityIndicator,
  ImageBackground,
  RefreshControl,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { useFocusEffect, useRouter } from 'expo-router';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { AccessDenied, ScreenEnter } from '../src/components';
import { api } from '../src/services/api';
import type { FinancialHealth, HealthCheck, HealthStatus } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS } from '../src/theme/colors';
import { formatMoney } from '../src/utils/money';
import { useLocationsStore } from '../src/stores/locationsStore';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

type IconName = keyof typeof Ionicons.glyphMap;

const STATUS_COLOR: Record<HealthStatus, string> = {
  ok: COLORS.success,
  warning: COLORS.warning,
  critical: COLORS.danger,
};
const STATUS_ICON: Record<HealthStatus, IconName> = {
  ok: 'checkmark-circle',
  warning: 'alert-circle',
  critical: 'warning',
};
const CHECK_ICON: Record<HealthCheck['key'], IconName> = {
  card_over_till: 'card-outline',
  cash_below_zero: 'cash-outline',
  cash_over_limit: 'swap-horizontal-outline',
  supplier_eik: 'business-outline',
};
// Each check's texts: <prefix>.title / .ok / .found / .why / .fix.
const TEXTS: Record<HealthCheck['key'], string> = {
  card_over_till: 'health.card',
  cash_below_zero: 'health.cash',
  cash_over_limit: 'health.limit',
  supplier_eik: 'health.eik',
};

// "2026-11-12" as "12.11.2026".
const fullDay = (text?: string | null) => (text ? text.split('-').reverse().join('.') : '');

// Финансово здраве: the books checked the way the revenue agency's own
// analysis reads them - card payments above the till, the cash book below
// zero, a cash payment over the legal limit, a supplier's ЕИК missing or
// wrong. Each check says what it found, why it matters and what to do,
// with a way to the record to fix; the ones with something to fix open by
// themselves. Read afresh every time the screen is opened.
export default function FinancialHealthScreen() {
  const router = useRouter();
  const { t } = useTranslation();
  const locations = useLocationsStore((state) => state.locations);
  const [health, setHealth] = useState<FinancialHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [denied, setDenied] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const load = useCallback(async () => {
    try {
      setHealth(await api.getFinancialHealth());
      setFailed(null);
    } catch (error: any) {
      if (error?.status === 403) setDenied(true);
      else setFailed(error?.message ?? String(error));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useFocusEffect(
    useCallback(() => {
      load();
    }, [load])
  );

  if (denied) return <AccessDenied />;

  const isOpen = (check: HealthCheck) => open[check.key] ?? check.status !== 'ok';
  const toggle = (check: HealthCheck) => setOpen((prev) => ({ ...prev, [check.key]: !isOpen(check) }));
  const plural = (count: number, one: string, many: string) =>
    count === 1 ? t(one) : t(many).replace('{count}', String(count));
  const locationName = (id: string | null) => (id ? locations.find((location) => location.id === id)?.name ?? null : null);

  const openDay = (date: string) => router.push(`/(tabs)?revenueDate=${date}`);
  const openInvoice = (id: string | null) => {
    if (id) router.push({ pathname: '/(tabs)/invoices', params: { invoiceId: id } });
  };

  const summary = (check: HealthCheck): string => {
    const prefix = TEXTS[check.key];
    if (check.status === 'ok') {
      return check.key === 'cash_over_limit'
        ? t(`${prefix}.ok`).replace('{limit}', formatMoney(check.limit))
        : t(`${prefix}.ok`);
    }
    switch (check.key) {
      case 'card_over_till':
        return t(`${prefix}.found`).replace('{days}', plural(check.count, 'health.dayOne', 'health.dayMany'));
      case 'cash_below_zero':
        return t(`${prefix}.found`)
          .replace('{amount}', formatMoney(check.lowest?.balance ?? 0))
          .replace('{date}', fullDay(check.lowest?.date));
      case 'cash_over_limit':
        return t(`${prefix}.found`).replace('{payments}', plural(check.count, 'health.paymentOne', 'health.paymentMany'));
      case 'supplier_eik':
        return t(`${prefix}.found`).replace('{invoices}', plural(check.count, 'itemRank.invoiceOne', 'itemRank.invoiceMany'));
    }
  };

  // What was found, row by row - a row opens the record to fix.
  const renderFound = (check: HealthCheck) => {
    switch (check.key) {
      case 'card_over_till':
        return check.items.map((item) => {
          const place = locationName(item.location_id);
          return (
            <TouchableOpacity key={`${item.date}-${item.location_id ?? ''}`} style={styles.item} onPress={() => openDay(item.date)}
              accessibilityRole="button" accessibilityLabel={`${t('health.openDay')} ${fullDay(item.date)}`}>
              <View style={styles.itemText}>
                <Text style={styles.itemTitle}>{fullDay(item.date)}{place ? ` · ${place}` : ''}</Text>
                <Text style={styles.itemSub}>
                  {t('health.card.item').replace('{card}', formatMoney(item.card)).replace('{fiscal}', formatMoney(item.fiscal))}
                </Text>
              </View>
              <Text style={[styles.itemAmount, { color: COLORS.danger }]}>+{formatMoney(item.excess)}</Text>
              <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
            </TouchableOpacity>
          );
        });
      case 'cash_below_zero':
        return (
          <View style={styles.facts}>
            {!!check.first_below && (
              <Text style={styles.fact}>{t('health.cash.since').replace('{date}', fullDay(check.first_below))}</Text>
            )}
            <Text style={styles.fact}>{t('health.cash.now').replace('{amount}', formatMoney(check.balance_now))}</Text>
            <Text style={styles.factMuted}>
              {check.counted
                ? t('health.cash.fromCount').replace('{amount}', formatMoney(check.counted.cash)).replace('{date}', fullDay(check.counted.date))
                : t('health.cash.fromStart')}
            </Text>
            <Text style={styles.factMuted}>{t('health.cash.limits')}</Text>
            <TouchableOpacity style={styles.linkButton} onPress={() => router.push('/cash-flow')} accessibilityRole="button">
              <Ionicons name="wallet-outline" size={16} color={COLORS.primaryLight} />
              <Text style={styles.linkButtonText}>{t('health.openCashFlow')}</Text>
            </TouchableOpacity>
          </View>
        );
      case 'cash_over_limit':
        return (
          <>
            {check.items.map((item) => {
              const what = item.kind === 'purchase_split'
                ? t('health.limit.purchaseSplit').replace('{invoices}', plural(item.invoices, 'itemRank.invoiceOne', 'itemRank.invoiceMany'))
                : t(item.kind === 'sale' ? 'health.limit.sale' : 'health.limit.purchase').replace('{number}', item.number || '—');
              return (
                <TouchableOpacity key={`${item.kind}-${item.id}-${item.date}`} style={styles.item}
                  onPress={() => (item.kind === 'sale' ? router.push('/billing-documents') : openInvoice(item.id))}
                  accessibilityRole="button" accessibilityLabel={`${item.party}, ${what}`}>
                  <View style={[styles.itemDot, { backgroundColor: STATUS_COLOR[item.status] }]} />
                  <View style={styles.itemText}>
                    <Text style={styles.itemTitle} numberOfLines={2}>{item.party}</Text>
                    <Text style={styles.itemSub}>{what} · {fullDay(item.date)}</Text>
                    <Text style={styles.itemSub}>
                      {t('health.limit.paidCash').replace('{cash}', formatMoney(item.cash)).replace('{total}', formatMoney(item.total))}
                    </Text>
                  </View>
                  <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
                </TouchableOpacity>
              );
            })}
            {check.items.some((item) => item.kind === 'purchase_split') && (
              <Text style={styles.factMuted}>{t('health.limit.splitNote')}</Text>
            )}
          </>
        );
      case 'supplier_eik':
        return check.items.map((item) => (
          <TouchableOpacity key={`${item.supplier}-${item.problem}`} style={styles.item} onPress={() => openInvoice(item.last_id)}
            accessibilityRole="button" accessibilityLabel={`${t('health.openInvoice')}: ${item.supplier}`}>
            <View style={styles.itemText}>
              <Text style={styles.itemTitle} numberOfLines={2}>{item.supplier}</Text>
              <Text style={styles.itemSub}>
                {item.problem === 'missing' ? t('health.eik.missing') : t('health.eik.invalid').replace('{eik}', item.eik ?? '')}
                {' · '}{plural(item.count, 'itemRank.invoiceOne', 'itemRank.invoiceMany')}
                {item.last_date ? ` · ${t('health.eik.last').replace('{date}', fullDay(item.last_date))}` : ''}
              </Text>
            </View>
            <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
          </TouchableOpacity>
        ));
    }
  };

  const renderCheck = (check: HealthCheck) => {
    const color = STATUS_COLOR[check.status];
    const expanded = isOpen(check);
    const prefix = TEXTS[check.key];
    return (
      <View key={check.key} style={[styles.check, { borderColor: `${color}${check.status === 'ok' ? '33' : '66'}` }]}>
        <TouchableOpacity style={styles.checkHead} onPress={() => toggle(check)} accessibilityRole="button"
          accessibilityState={{ expanded }}>
          <View style={[styles.checkIcon, { backgroundColor: `${color}22` }]}>
            <Ionicons name={CHECK_ICON[check.key]} size={20} color={color} />
          </View>
          <View style={styles.checkText}>
            <Text style={styles.checkTitle}>{t(`${prefix}.title`)}</Text>
            <Text style={[styles.checkSummary, check.status !== 'ok' && { color }]}>{summary(check)}</Text>
          </View>
          <Ionicons name={STATUS_ICON[check.status]} size={20} color={color} />
          <Ionicons name={expanded ? 'chevron-up' : 'chevron-down'} size={18} color={COLORS.textMuted} />
        </TouchableOpacity>
        {expanded && (
          <View style={styles.checkBody}>
            {check.status !== 'ok' && renderFound(check)}
            <View style={styles.advice}>
              <View style={styles.adviceHead}>
                <Ionicons name="information-circle-outline" size={16} color={COLORS.primaryLight} />
                <Text style={styles.adviceTitle}>{t('health.why')}</Text>
              </View>
              <Text style={styles.adviceText}>{t(`${prefix}.why`)}</Text>
            </View>
            {check.status !== 'ok' && (
              <View style={styles.advice}>
                <View style={styles.adviceHead}>
                  <Ionicons name="construct-outline" size={16} color={COLORS.primaryLight} />
                  <Text style={styles.adviceTitle}>{t('health.fix')}</Text>
                </View>
                <Text style={styles.adviceText}>{t(`${prefix}.fix`)}</Text>
              </View>
            )}
          </View>
        )}
      </View>
    );
  };

  const renderHero = (data: FinancialHealth) => {
    const color = STATUS_COLOR[data.status];
    const counts = (['critical', 'warning', 'ok'] as const)
      .map((status) => ({ status, count: data.checks.filter((check) => check.status === status).length }))
      .filter((entry) => entry.count > 0);
    const countKey = { critical: 'health.countCritical', warning: 'health.countWarning', ok: 'health.countOk' } as const;
    return (
      <LinearGradient
        colors={[`${color}38`, `${color}0F`, COLORS.surface]}
        locations={[0, 0.55, 1]}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
        style={[styles.hero, { borderColor: `${color}55` }]}
      >
        <View style={styles.heroTop}>
          <Ionicons name={data.status === 'ok' ? 'shield-checkmark' : STATUS_ICON[data.status]} size={34} color={color} />
          <View style={{ flex: 1 }}>
            <Text style={styles.heroTitle}>
              {t(data.status === 'ok' ? 'health.allOk' : data.status === 'warning' ? 'health.someWarning' : 'health.someCritical')}
            </Text>
            <Text style={styles.heroSub}>{t('health.checkedSince').replace('{date}', fullDay(data.since))}</Text>
          </View>
        </View>
        {counts.length > 0 && (
          <View style={styles.heroCounts}>
            {counts.map(({ status, count }) => (
              <View key={status} style={[styles.countChip, { backgroundColor: `${STATUS_COLOR[status]}22` }]}>
                <View style={[styles.countDot, { backgroundColor: STATUS_COLOR[status] }]} />
                <Text style={[styles.countText, { color: STATUS_COLOR[status] }]}>
                  {t(countKey[status]).replace('{count}', String(count))}
                </Text>
              </View>
            ))}
          </View>
        )}
      </LinearGradient>
    );
  };

  // The ones to fix first, the ones in order last.
  const ordered = (health?.checks ?? []).slice().sort(
    (a, b) => ({ critical: 0, warning: 1, ok: 2 }[a.status] - { critical: 0, warning: 1, ok: 2 }[b.status])
  );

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
              <Text style={styles.title}>{t('health.title')}</Text>
              <View style={{ width: 40 }} />
            </View>

            <ScrollView
              style={styles.content}
              contentContainerStyle={{ paddingBottom: 40 }}
              refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); load(); }} tintColor={COLORS.primary} />}
            >
              <Text style={styles.intro}>{t('health.intro')}</Text>
              {loading ? (
                <ActivityIndicator size="large" color={COLORS.primary} style={{ marginTop: 40 }} />
              ) : !health ? (
                <View style={styles.card}>
                  <Text style={styles.adviceText}>{failed}</Text>
                  <TouchableOpacity style={styles.primaryButton} onPress={() => { setLoading(true); load(); }}>
                    <Text style={styles.primaryButtonText}>{t('errorBoundary.retry')}</Text>
                  </TouchableOpacity>
                </View>
              ) : health.checks.length === 0 ? (
                <View style={styles.card}>
                  <Text style={styles.adviceText}>{t('health.noAccess')}</Text>
                </View>
              ) : (
                <>
                  {renderHero(health)}
                  {ordered.map(renderCheck)}
                  <Text style={styles.footer}>{t('health.footer')}</Text>
                </>
              )}
            </ScrollView>
          </SafeAreaView>
        </View>
      </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: 'rgba(15, 23, 42, 0.85)' },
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
  hero: { borderRadius: 16, borderWidth: 1, padding: 16, marginBottom: 14 },
  heroTop: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  heroTitle: { color: 'white', fontSize: 18, fontWeight: '800' },
  heroSub: { color: COLORS.textSecondary, fontSize: 12, marginTop: 3, lineHeight: 17 },
  heroCounts: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 12 },
  countChip: { flexDirection: 'row', alignItems: 'center', gap: 6, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4 },
  countDot: { width: 7, height: 7, borderRadius: 4 },
  countText: { fontSize: 12, fontWeight: '700' },
  check: { backgroundColor: COLORS.surface, borderRadius: 14, borderWidth: 1, marginBottom: 10, overflow: 'hidden' },
  checkHead: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12 },
  checkIcon: { width: 36, height: 36, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  checkText: { flex: 1, minWidth: 0 },
  checkTitle: { color: 'white', fontSize: 15, fontWeight: '700' },
  checkSummary: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2, lineHeight: 17 },
  checkBody: { paddingHorizontal: 12, paddingBottom: 12, gap: 8 },
  item: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: `${COLORS.background}CC`,
    borderRadius: 10,
    paddingVertical: 9,
    paddingHorizontal: 10,
  },
  itemDot: { width: 8, height: 8, borderRadius: 4 },
  itemText: { flex: 1, minWidth: 0 },
  itemTitle: { color: 'white', fontSize: 14, fontWeight: '600' },
  itemSub: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2, lineHeight: 16 },
  itemAmount: { fontSize: 13, fontWeight: '700' },
  facts: { backgroundColor: `${COLORS.background}CC`, borderRadius: 10, padding: 10, gap: 4 },
  fact: { color: 'white', fontSize: 13, fontWeight: '600' },
  factMuted: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17 },
  linkButton: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', marginTop: 6, paddingVertical: 4 },
  linkButtonText: { color: COLORS.primaryLight, fontSize: 13, fontWeight: '700' },
  advice: { backgroundColor: 'rgba(139, 92, 246, 0.08)', borderRadius: 10, padding: 10 },
  adviceHead: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4 },
  adviceTitle: { color: COLORS.primaryLight, fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.4 },
  adviceText: { color: COLORS.textSubtle, fontSize: 13, lineHeight: 19 },
  card: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14 },
  footer: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17, marginTop: 6, textAlign: 'center' },
  primaryButton: { backgroundColor: COLORS.primary, borderRadius: 12, padding: 13, alignItems: 'center', marginTop: 10 },
  primaryButtonText: { color: 'white', fontSize: 15, fontWeight: '600' },
});
