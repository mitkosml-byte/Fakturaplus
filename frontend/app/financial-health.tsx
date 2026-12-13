import React, { useCallback, useState } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  ActivityIndicator,
  ImageBackground,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import { useFocusEffect, useRouter } from 'expo-router';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { AccessDenied, ScreenEnter } from '../src/components';
import { api } from '../src/services/api';
import type { FinancialHealth, HealthIndicator, LearningIndicator, RiskLevel } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney } from '../src/utils/money';
import { itemTitle } from '../src/utils/priceAlert';
import { useLocationsStore } from '../src/stores/locationsStore';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

type IconName = keyof typeof Ionicons.glyphMap;
type IndicatorKey = HealthIndicator['key'];

// The five levels: green, blue, yellow, orange, red.
const LEVEL_COLOR: Record<RiskLevel, string> = {
  0: COLORS.success,
  1: COLORS.info,
  2: '#EAB308',
  3: COLORS.orange,
  4: COLORS.danger,
};
const LEVELS: RiskLevel[] = [0, 1, 2, 3, 4];

const ICON: Record<IndicatorKey, IconName> = {
  z_report_mismatch: 'receipt-outline',
  card_over_till: 'card-outline',
  cash_below_zero: 'cash-outline',
  cash_over_limit: 'swap-horizontal-outline',
  cash_near_limit: 'git-compare-outline',
  supplier_eik: 'business-outline',
  purchases_to_sales: 'cart-outline',
  card_share: 'pie-chart-outline',
  tips_share: 'heart-outline',
  profit_change: 'stats-chart-outline',
  material_usage: 'basket-outline',
  bank_card_vs_till: 'card-outline',
  bank_unexplained: 'help-circle-outline',
  write_offs: 'trash-outline',
  stock_level: 'cube-outline',
};
// Each indicator's texts: <prefix>.title and the rest by kind.
const TEXTS: Record<IndicatorKey, string> = {
  z_report_mismatch: 'health.z',
  card_over_till: 'health.card',
  cash_below_zero: 'health.cash',
  cash_over_limit: 'health.limit',
  cash_near_limit: 'health.near',
  supplier_eik: 'health.eik',
  purchases_to_sales: 'health.purchases',
  card_share: 'health.cardShare',
  tips_share: 'health.tips',
  profit_change: 'health.profit',
  material_usage: 'health.material',
  bank_card_vs_till: 'health.bankCard',
  bank_unexplained: 'health.bankLoose',
  write_offs: 'health.writeOffs',
  stock_level: 'health.stock',
};

// "2026-11-12" as "12.11.2026".
const fullDay = (text?: string | null) => (text ? text.split('-').reverse().join('.') : '');

// Финансово здраве: an early warning, as the lights on a car's dashboard -
// the financial picture's risk on five levels (never a finding of a breach,
// only how likely the books hold a mistake or an inconsistency), and each
// indicator with what it found, what it means, what to check and, from the
// orange level, to go over it with the accountant. The ones that stray
// open by themselves; read afresh every time the screen is opened.
export default function FinancialHealthScreen() {
  const router = useRouter();
  const { t, language } = useTranslation();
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

  const isOpen = (item: HealthIndicator) => open[item.key] ?? item.level >= 2;
  const toggle = (item: HealthIndicator) => setOpen((prev) => ({ ...prev, [item.key]: !isOpen(item) }));
  const plural = (count: number, one: string, many: string) =>
    count === 1 ? t(one) : t(many).replace('{count}', String(count));
  // "26%", "2,5%" - a decimal only under 10%.
  const percent = (share: number | null | undefined) => {
    if (share == null) return '—';
    const value = share * 100;
    const text = value.toFixed(value < 10 && Math.round(value * 10) % 10 !== 0 ? 1 : 0);
    return `${language === 'en' ? text : text.replace('.', ',')}%`;
  };
  // "16", "10,5" - an amount of an item.
  const amount = (value: number) =>
    Number.isInteger(value) ? formatAmount(value, 0) : formatAmount(value, 2).replace(/0$/, '');
  const locationName = (id: string | null) => (id ? locations.find((location) => location.id === id)?.name ?? null : null);
  const openDay = (date: string) => router.push(`/(tabs)?revenueDate=${date}`);
  const openInvoice = (id: string | null) => {
    if (id) router.push({ pathname: '/(tabs)/invoices', params: { invoiceId: id } });
  };

  // The one line under an indicator's name.
  const finding = (item: HealthIndicator): string => {
    const prefix = TEXTS[item.key];
    switch (item.key) {
      case 'card_over_till':
      case 'z_report_mismatch':
        return item.status === 'ok'
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`).replace('{days}', plural(item.count, 'health.dayOne', 'health.dayMany'));
      case 'cash_below_zero':
        return item.status === 'ok'
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`).replace('{amount}', formatMoney(item.lowest?.balance ?? 0)).replace('{date}', fullDay(item.lowest?.date));
      case 'cash_over_limit':
        return item.status === 'ok'
          ? t(`${prefix}.ok`).replace('{limit}', formatMoney(item.limit))
          : t(`${prefix}.found`).replace('{payments}', plural(item.count, 'health.paymentOne', 'health.paymentMany'));
      case 'cash_near_limit':
        return item.count < 2
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`)
              .replace('{payments}', plural(item.count, 'health.paymentOne', 'health.paymentMany'))
              .replace('{from}', formatMoney(item.from))
              .replace('{limit}', formatMoney(item.limit));
      case 'supplier_eik':
        return item.status === 'ok'
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`).replace('{invoices}', plural(item.count, 'itemRank.invoiceOne', 'itemRank.invoiceMany'));
      case 'material_usage':
        return item.count === 0
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`).replace('{items}', plural(item.count, 'reorder.itemOne', 'reorder.itemMany'));
      case 'bank_card_vs_till':
        return item.count === 0
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`).replace('{periods}', plural(item.count, 'health.periodOne', 'health.periodMany'));
      case 'bank_unexplained':
        return item.count === 0
          ? t(`${prefix}.ok`)
          : t(`${prefix}.found`)
              .replace('{payments}', plural(item.count, 'health.paymentOne', 'health.paymentMany'))
              .replace('{total}', formatMoney(item.total));
      case 'write_offs': {
        const line = t(`${prefix}.found`).replace('{amount}', formatMoney(item.amount)).replace('{value}', percent(item.value));
        return item.usual != null ? `${line} · ${t('health.purchases.usual').replace('{usual}', percent(item.usual))}` : line;
      }
      case 'stock_level': {
        if (item.months == null) {
          return t(item.stale ? `${prefix}.stale` : `${prefix}.counted`).replace('{date}', fullDay(item.date));
        }
        const line = t(`${prefix}.found`).replace('{date}', fullDay(item.date)).replace('{months}', amount(item.months));
        return item.usual != null ? `${line} · ${t('health.purchases.usual').replace('{usual}', amount(item.usual))}` : line;
      }
      case 'profit_change': {
        const line = t(`${prefix}.found`).replace('{value}', formatMoney(item.value));
        return item.usual != null ? `${line} · ${t('health.purchases.usual').replace('{usual}', formatMoney(item.usual))}` : line;
      }
      case 'purchases_to_sales':
      case 'card_share':
      case 'tips_share': {
        const line = t(`${prefix}.found`).replace('{value}', percent(item.value));
        return item.usual != null ? `${line} · ${t('health.purchases.usual').replace('{usual}', percent(item.usual))}` : line;
      }
    }
  };

  // What it means and what to check - by direction for the figures.
  const meaning = (item: HealthIndicator) => {
    const prefix = TEXTS[item.key];
    if (item.key === 'purchases_to_sales' || item.key === 'card_share' || item.key === 'profit_change') {
      return t(`${prefix}.${item.direction === 'down' ? 'whyDown' : 'whyUp'}`);
    }
    return t(`${prefix}.why`);
  };
  const whatToCheck = (item: HealthIndicator) => {
    const prefix = TEXTS[item.key];
    if (item.key === 'purchases_to_sales' || item.key === 'card_share' || item.key === 'profit_change') {
      return t(`${prefix}.${item.direction === 'down' ? 'fixDown' : 'fixUp'}`);
    }
    return t(`${prefix}.fix`);
  };

  // What was found, row by row - a row opens the record to look at.
  const renderFound = (item: HealthIndicator) => {
    switch (item.key) {
      case 'card_over_till':
        return item.items.map((row) => {
          const place = locationName(row.location_id);
          return (
            <TouchableOpacity key={`${row.date}-${row.location_id ?? ''}`} style={styles.row} onPress={() => openDay(row.date)}
              accessibilityRole="button" accessibilityLabel={`${t('health.openDay')} ${fullDay(row.date)}`}>
              <View style={styles.rowText}>
                <Text style={styles.rowTitle}>{fullDay(row.date)}{place ? ` · ${place}` : ''}</Text>
                <Text style={styles.rowSub}>
                  {t('health.card.item').replace('{card}', formatMoney(row.card)).replace('{fiscal}', formatMoney(row.fiscal))}
                </Text>
              </View>
              <Text style={[styles.rowAmount, { color: COLORS.danger }]}>+{formatMoney(row.excess)}</Text>
              <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
            </TouchableOpacity>
          );
        });
      case 'z_report_mismatch':
        return item.items.map((row) => {
          const place = locationName(row.location_id);
          return (
            <TouchableOpacity key={`${row.date}-${row.location_id ?? ''}`} style={styles.row} onPress={() => openDay(row.date)}
              accessibilityRole="button" accessibilityLabel={`${t('health.openDay')} ${fullDay(row.date)}`}>
              <View style={styles.rowText}>
                <Text style={styles.rowTitle}>
                  {fullDay(row.date)}{place ? ` · ${place}` : ''}{row.number ? ` · Z ${row.number}` : ''}
                </Text>
                <Text style={styles.rowSub}>
                  {t('health.z.item').replace('{fiscal}', formatMoney(row.fiscal)).replace('{z}', formatMoney(row.z_total))}
                </Text>
                {row.z_card != null && Math.abs(row.card - row.z_card) > 0.05 && (
                  <Text style={styles.rowSub}>
                    {t('health.z.itemCard').replace('{card}', formatMoney(row.card)).replace('{z}', formatMoney(row.z_card))}
                  </Text>
                )}
              </View>
              <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
            </TouchableOpacity>
          );
        });
      case 'cash_below_zero':
        return (
          <View style={styles.facts}>
            {!!item.first_below && (
              <Text style={styles.fact}>{t('health.cash.since').replace('{date}', fullDay(item.first_below))}</Text>
            )}
            <Text style={styles.fact}>{t('health.cash.now').replace('{amount}', formatMoney(item.balance_now))}</Text>
            <Text style={styles.factMuted}>
              {item.counted
                ? t('health.cash.fromCount').replace('{amount}', formatMoney(item.counted.cash)).replace('{date}', fullDay(item.counted.date))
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
            {item.items.map((row) => {
              const what = row.kind === 'purchase_split'
                ? t('health.limit.purchaseSplit').replace('{invoices}', plural(row.invoices, 'itemRank.invoiceOne', 'itemRank.invoiceMany'))
                : t(row.kind === 'sale' ? 'health.limit.sale' : 'health.limit.purchase').replace('{number}', row.number || '—');
              return (
                <TouchableOpacity key={`${row.kind}-${row.id}-${row.date}`} style={styles.row}
                  onPress={() => (row.kind === 'sale' ? router.push('/billing-documents') : openInvoice(row.id))}
                  accessibilityRole="button" accessibilityLabel={`${row.party}, ${what}`}>
                  <View style={styles.rowText}>
                    <Text style={styles.rowTitle} numberOfLines={2}>{row.party}</Text>
                    <Text style={styles.rowSub}>{what} · {fullDay(row.date)}</Text>
                    <Text style={styles.rowSub}>
                      {t('health.limit.paidCash').replace('{cash}', formatMoney(row.cash)).replace('{total}', formatMoney(row.total))}
                    </Text>
                  </View>
                  <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
                </TouchableOpacity>
              );
            })}
            {item.items.some((row) => row.kind === 'purchase_split') && (
              <Text style={styles.factMuted}>{t('health.limit.splitNote')}</Text>
            )}
          </>
        );
      case 'cash_near_limit':
        return item.items.map((row) => (
          <TouchableOpacity key={`${row.id}-${row.date}`} style={styles.row} onPress={() => openInvoice(row.id)}
            accessibilityRole="button" accessibilityLabel={`${t('health.openInvoice')}: ${row.party}`}>
            <View style={styles.rowText}>
              <Text style={styles.rowTitle} numberOfLines={2}>{row.party}</Text>
              <Text style={styles.rowSub}>
                {t('health.near.item').replace('{number}', row.number || '—').replace('{date}', fullDay(row.date))}
              </Text>
              <Text style={styles.rowSub}>{t('health.near.cash').replace('{cash}', formatMoney(row.cash))}</Text>
            </View>
            <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
          </TouchableOpacity>
        ));
      case 'supplier_eik':
        return item.items.map((row) => (
          <TouchableOpacity key={`${row.supplier}-${row.problem}`} style={styles.row} onPress={() => openInvoice(row.last_id)}
            accessibilityRole="button" accessibilityLabel={`${t('health.openInvoice')}: ${row.supplier}`}>
            <View style={styles.rowText}>
              <Text style={styles.rowTitle} numberOfLines={2}>{row.supplier}</Text>
              <Text style={styles.rowSub}>
                {row.problem === 'missing' ? t('health.eik.missing') : t('health.eik.invalid').replace('{eik}', row.eik ?? '')}
                {' · '}{plural(row.count, 'itemRank.invoiceOne', 'itemRank.invoiceMany')}
                {row.last_date ? ` · ${t('health.eik.last').replace('{date}', fullDay(row.last_date))}` : ''}
              </Text>
            </View>
            <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
          </TouchableOpacity>
        ));
      case 'material_usage':
        return item.items.map((row) => (
          <View key={`${row.item}-${row.unit}`} style={styles.row}>
            <Ionicons name={row.direction === 'up' ? 'arrow-up' : 'arrow-down'} size={16} color={LEVEL_COLOR[row.score >= 40 ? 2 : 1]} />
            <View style={styles.rowText}>
              <Text style={styles.rowTitle} numberOfLines={2}>{itemTitle(row.item)}</Text>
              <Text style={styles.rowSub}>
                {t('health.material.item')
                  .replace('{recent}', amount(row.recent))
                  .replace('{unit}', row.unit)
                  .replace('{usual}', `${amount(row.usual)} ${row.unit}`)}
              </Text>
            </View>
          </View>
        ));
      case 'bank_card_vs_till':
        return item.items.map((row) => (
          <View key={row.from} style={styles.row}>
            <View style={styles.rowText}>
              <Text style={styles.rowTitle}>{fullDay(row.from)} – {fullDay(row.to)}</Text>
              <Text style={styles.rowSub}>
                {t('health.bankCard.item').replace('{bank}', formatMoney(row.bank)).replace('{card}', formatMoney(row.card))}
              </Text>
            </View>
            {row.excess > 0.005 && <Text style={[styles.rowAmount, { color: COLORS.danger }]}>+{percent(row.excess)}</Text>}
          </View>
        ));
      case 'bank_unexplained':
        return item.items.map((row) => (
          <View key={`${row.date}-${row.amount}-${row.counterparty}`} style={styles.row}>
            <View style={styles.rowText}>
              <Text style={styles.rowTitle} numberOfLines={2}>{row.counterparty || '—'}</Text>
              <Text style={styles.rowSub} numberOfLines={2}>{fullDay(row.date)}{row.description ? ` · ${row.description}` : ''}</Text>
            </View>
            <Text style={styles.rowAmount}>{formatMoney(row.amount)}</Text>
          </View>
        ));
      case 'write_offs':
      case 'stock_level':
        return (
          <View style={styles.facts}>
            {item.key === 'write_offs' ? (
              <Text style={styles.fact}>
                {t('health.byPeriod').replace('{values}', item.recent.slice().reverse().map(percent).join(' → '))}
              </Text>
            ) : (
              <>
                <Text style={styles.fact}>
                  {t('health.stock.value').replace('{value}', formatMoney(item.value)).replace('{counts}', String(item.counts))}
                </Text>
                {item.stale && <Text style={styles.factMuted}>{t('health.stock.stale').replace('{date}', fullDay(item.date))}</Text>}
              </>
            )}
            <TouchableOpacity style={styles.linkButton} onPress={() => router.push('/stock-records')} accessibilityRole="button">
              <Ionicons name="cube-outline" size={16} color={COLORS.primaryLight} />
              <Text style={styles.linkButtonText}>{t('health.openStock')}</Text>
            </TouchableOpacity>
          </View>
        );
      case 'profit_change':
        return (
          <View style={styles.facts}>
            <Text style={styles.fact}>
              {t('health.byPeriod').replace('{values}', item.recent.slice().reverse().map((v) => (v == null ? '—' : formatMoney(v, 0))).join(' → '))}
            </Text>
          </View>
        );
      case 'purchases_to_sales':
      case 'card_share':
      case 'tips_share':
        return (
          <View style={styles.facts}>
            <Text style={styles.fact}>
              {t('health.byPeriod').replace('{values}', item.recent.slice().reverse().map(percent).join(' → '))}
            </Text>
            {item.key === 'purchases_to_sales' && !!item.above_sales && (
              <Text style={styles.factMuted}>{t('health.purchases.aboveSales').replace('{count}', String(item.above_sales))}</Text>
            )}
          </View>
        );
    }
  };

  const hasFound = (item: HealthIndicator) =>
    item.kind === 'trend' ||
    (item.key === 'cash_near_limit'
      ? item.count >= 2
      : item.key === 'material_usage' || item.key === 'bank_card_vs_till' || item.key === 'bank_unexplained' || item.key === 'stock_level'
        ? item.count > 0
        : item.status !== 'ok');

  const renderIndicator = (item: HealthIndicator) => {
    const color = LEVEL_COLOR[item.level];
    const expanded = isOpen(item);
    const prefix = TEXTS[item.key];
    return (
      <View key={item.key} style={[styles.indicator, { borderColor: `${color}${item.level === 0 ? '33' : '66'}` }]}>
        <TouchableOpacity style={styles.head} onPress={() => toggle(item)} accessibilityRole="button" accessibilityState={{ expanded }}>
          <View style={[styles.headIcon, { backgroundColor: `${color}22` }]}>
            <Ionicons name={ICON[item.key]} size={20} color={color} />
          </View>
          <View style={styles.headText}>
            <Text style={styles.headTitle}>{t(`${prefix}.title`)}</Text>
            <Text style={styles.headFinding}>{finding(item)}</Text>
          </View>
          <View style={[styles.levelChip, { backgroundColor: `${color}26`, borderColor: `${color}88` }]}>
            <Text style={[styles.levelChipText, { color }]}>{t(`risk.short${item.level}`)}</Text>
          </View>
          <Ionicons name={expanded ? 'chevron-up' : 'chevron-down'} size={18} color={COLORS.textMuted} />
        </TouchableOpacity>
        {expanded && (
          <View style={styles.body}>
            {hasFound(item) && renderFound(item)}
            <View style={styles.advice}>
              <View style={styles.adviceHead}>
                <Ionicons name="information-circle-outline" size={16} color={COLORS.primaryLight} />
                <Text style={styles.adviceTitle}>{t('health.meaning')}</Text>
              </View>
              <Text style={styles.adviceText}>{meaning(item)}</Text>
            </View>
            {item.level >= 1 && (
              <View style={styles.advice}>
                <View style={styles.adviceHead}>
                  <Ionicons name="search-outline" size={16} color={COLORS.primaryLight} />
                  <Text style={styles.adviceTitle}>{t('health.whatToCheck')}</Text>
                </View>
                <Text style={styles.adviceText}>{whatToCheck(item)}</Text>
              </View>
            )}
            {item.level >= 3 && (
              <View style={[styles.accountant, { borderColor: `${color}66` }]}>
                <Ionicons name="people-outline" size={16} color={color} />
                <Text style={styles.accountantText}>{t('health.accountant')}</Text>
              </View>
            )}
          </View>
        )}
      </View>
    );
  };

  // The picture's level on the scale of five, its score, and what the
  // colours mean - and do not.
  const renderGauge = (data: FinancialHealth) => {
    const color = LEVEL_COLOR[data.level];
    return (
      <LinearGradient
        colors={[`${color}38`, `${color}0F`, COLORS.surface]}
        locations={[0, 0.55, 1]}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
        style={[styles.gauge, { borderColor: `${color}55` }]}
      >
        <Text style={styles.gaugeCaption}>{t('risk.title')}</Text>
        <View style={styles.gaugeTop}>
          <View style={[styles.gaugeDot, { backgroundColor: color }]} />
          <Text style={styles.gaugeLevel}>{t(`risk.level${data.level}`)}</Text>
        </View>
        <View style={styles.scale} accessibilityLabel={`${t('risk.title')}: ${t(`risk.level${data.level}`)}`}>
          {LEVELS.map((level) => (
            <View
              key={level}
              style={[
                styles.scaleStep,
                { backgroundColor: LEVEL_COLOR[level], opacity: level === data.level ? 1 : 0.28 },
                level === data.level && styles.scaleStepActive,
              ]}
            />
          ))}
        </View>
        <View style={styles.scaleLabels}>
          {LEVELS.map((level) => (
            <Text key={level} style={[styles.scaleLabel, level === data.level && { color: 'white', fontWeight: '700' }]} numberOfLines={2}>
              {t(`risk.short${level}`)}
            </Text>
          ))}
        </View>
        <Text style={styles.gaugeScore}>
          {t('risk.score').replace('{score}', String(data.score))} · {t('health.checkedSince').replace('{date}', fullDay(data.since))}
        </Text>
        <Text style={styles.disclaimer}>{t('risk.disclaimer')}</Text>
      </LinearGradient>
    );
  };

  const renderLearning = (items: LearningIndicator[]) => (
    <View style={styles.learning}>
      <View style={styles.adviceHead}>
        <Ionicons name="hourglass-outline" size={16} color={COLORS.textSecondary} />
        <Text style={styles.learningTitle}>{t('health.learningTitle')}</Text>
      </View>
      {items.map((item) => (
        <View key={item.key} style={styles.learningRow}>
          <Ionicons name={ICON[item.key]} size={16} color={COLORS.textMuted} />
          <View style={{ flex: 1 }}>
            <Text style={styles.learningText}>
              <Text style={styles.learningName}>{t(`${TEXTS[item.key]}.title`)}: </Text>
              {item.needs === 'statement'
                ? t('health.learningStatement')
                : t('health.learningItem').replace('{months}', String(Math.max(1, (item.needed ?? 4) - (item.periods ?? 0))))}
            </Text>
            {item.needs === 'statement' && (
              <TouchableOpacity style={styles.linkButton} onPress={() => router.push('/bank-statement')} accessibilityRole="button">
                <Ionicons name="document-text-outline" size={16} color={COLORS.primaryLight} />
                <Text style={styles.linkButtonText}>{t('health.openStatement')}</Text>
              </TouchableOpacity>
            )}
          </View>
        </View>
      ))}
    </View>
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
              ) : health.indicators.length === 0 && health.learning.length === 0 ? (
                <View style={styles.card}>
                  <Text style={styles.adviceText}>{t('health.noAccess')}</Text>
                </View>
              ) : (
                <>
                  {renderGauge(health)}
                  {health.indicators.map(renderIndicator)}
                  {health.learning.length > 0 && renderLearning(health.learning)}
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
  gauge: { borderRadius: 16, borderWidth: 1, padding: 16, marginBottom: 14 },
  gaugeCaption: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  gaugeTop: { flexDirection: 'row', alignItems: 'center', gap: 10, marginTop: 8 },
  gaugeDot: { width: 14, height: 14, borderRadius: 7 },
  gaugeLevel: { flex: 1, color: 'white', fontSize: 18, fontWeight: '800', lineHeight: 24 },
  scale: { flexDirection: 'row', gap: 4, marginTop: 14 },
  scaleStep: { flex: 1, height: 10, borderRadius: 5 },
  scaleStepActive: { height: 14, marginTop: -2, borderWidth: 2, borderColor: 'white' },
  scaleLabels: { flexDirection: 'row', gap: 4, marginTop: 6 },
  scaleLabel: { flex: 1, color: COLORS.textMuted, fontSize: 10, lineHeight: 13, textAlign: 'center' },
  gaugeScore: { color: COLORS.textSecondary, fontSize: 12, marginTop: 12, lineHeight: 17 },
  disclaimer: { color: COLORS.textMuted, fontSize: 12, marginTop: 8, lineHeight: 17, fontStyle: 'italic' },
  indicator: { backgroundColor: COLORS.surface, borderRadius: 14, borderWidth: 1, marginBottom: 10, overflow: 'hidden' },
  head: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12 },
  headIcon: { width: 36, height: 36, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  headText: { flex: 1, minWidth: 0 },
  headTitle: { color: 'white', fontSize: 15, fontWeight: '700' },
  headFinding: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2, lineHeight: 17 },
  levelChip: { borderRadius: 999, borderWidth: 1, paddingHorizontal: 8, paddingVertical: 3 },
  levelChipText: { fontSize: 11, fontWeight: '800' },
  body: { paddingHorizontal: 12, paddingBottom: 12, gap: 8 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: `${COLORS.background}CC`,
    borderRadius: 10,
    paddingVertical: 9,
    paddingHorizontal: 10,
  },
  rowText: { flex: 1, minWidth: 0 },
  rowTitle: { color: 'white', fontSize: 14, fontWeight: '600' },
  rowSub: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2, lineHeight: 16 },
  rowAmount: { color: 'white', fontSize: 13, fontWeight: '700' },
  facts: { backgroundColor: `${COLORS.background}CC`, borderRadius: 10, padding: 10, gap: 4 },
  fact: { color: 'white', fontSize: 13, fontWeight: '600' },
  factMuted: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17 },
  linkButton: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', marginTop: 6, paddingVertical: 4 },
  linkButtonText: { color: COLORS.primaryLight, fontSize: 13, fontWeight: '700' },
  advice: { backgroundColor: withAlpha(COLORS.primary, 0.08), borderRadius: 10, padding: 10 },
  adviceHead: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4 },
  adviceTitle: { color: COLORS.primaryLight, fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.4 },
  adviceText: { color: COLORS.textSubtle, fontSize: 13, lineHeight: 19 },
  accountant: { flexDirection: 'row', alignItems: 'center', gap: 8, borderRadius: 10, borderWidth: 1, padding: 10 },
  accountantText: { flex: 1, color: 'white', fontSize: 13, fontWeight: '600', lineHeight: 18 },
  learning: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 12, marginBottom: 10, gap: 6 },
  learningTitle: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.4 },
  learningRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 8 },
  learningText: { flex: 1, color: COLORS.textMuted, fontSize: 12, lineHeight: 17 },
  learningName: { color: COLORS.textSecondary, fontWeight: '700' },
  card: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14 },
  footer: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17, marginTop: 6, textAlign: 'center' },
  primaryButton: { backgroundColor: COLORS.primary, borderRadius: 12, padding: 13, alignItems: 'center', marginTop: 10 },
  primaryButtonText: { color: 'white', fontSize: 15, fontWeight: '600' },
});
