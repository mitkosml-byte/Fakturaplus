import React from 'react';
import { StyleSheet, Text, TouchableOpacity, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { Ionicons } from '@expo/vector-icons';
import { useTranslation } from '../../i18n';
import { COLORS } from '../../theme/colors';
import { formatAmount, formatMoney } from '../../utils/money';
import { formatPercentChange, formatUnitPrice, itemTitle } from '../../utils/priceAlert';
import type { ItemStatistics } from '../../types';

// The items of the period ranked five ways: by what was spent on them, by
// quantity (within one unit), by how often they were bought - and the ones
// whose price rose or fell the most, the first purchase of the period
// against the last in the same unit. Each row says its rank (gold, silver
// and bronze for the first three), its name in full, and the change of
// its price only when it is known: an item bought once has none, rather
// than the "0%" every row used to show.

export type ItemRankingType = 'value' | 'quantity' | 'frequency' | 'rise' | 'drop';

type IconName = keyof typeof Ionicons.glyphMap;

type Choice = { key: ItemRankingType; label: string; icon?: IconName };

// Two rows of even segments: what the items are ranked by, and the two
// price rankings - five labels never fit one line on a phone.
const CHOICE_ROWS: Choice[][] = [
  [
    { key: 'value', label: 'itemRank.byValue' },
    { key: 'quantity', label: 'itemRank.byQuantity' },
    { key: 'frequency', label: 'itemRank.byFrequency' },
  ],
  [
    { key: 'rise', label: 'itemRank.byRise', icon: 'trending-up' },
    { key: 'drop', label: 'itemRank.byDrop', icon: 'trending-down' },
  ],
];

const TITLE: Record<ItemRankingType, { title: string; hint: string; icon: IconName; empty: string }> = {
  value: { title: 'itemRank.titleValue', hint: 'itemRank.hintValue', icon: 'cash', empty: 'stats.noItems' },
  quantity: { title: 'itemRank.titleQuantity', hint: 'itemRank.hintQuantity', icon: 'cube', empty: 'stats.noItems' },
  frequency: { title: 'itemRank.titleFrequency', hint: 'itemRank.hintFrequency', icon: 'repeat', empty: 'stats.noItems' },
  rise: { title: 'itemRank.titleRise', hint: 'itemRank.hintChange', icon: 'trending-up', empty: 'itemRank.noRise' },
  drop: { title: 'itemRank.titleDrop', hint: 'itemRank.hintChange', icon: 'trending-down', empty: 'itemRank.noDrop' },
};

const accentOf = (type: ItemRankingType) =>
  type === 'rise' ? COLORS.danger : type === 'drop' ? COLORS.success : COLORS.primary;

// Gold, silver and bronze for the first three places.
const MEDALS: { colors: [string, string]; text: string }[] = [
  { colors: ['#FDE68A', '#F59E0B'], text: '#3B2606' },
  { colors: ['#F1F5F9', '#94A3B8'], text: '#1E293B' },
  { colors: ['#F5C99B', COLORS.bronze], text: '#3A1F08' },
];

// A rise is dearer (red), a fall cheaper (green); no change grey.
export const changeColor = (percent: number) =>
  percent > 0 ? COLORS.danger : percent < 0 ? COLORS.success : COLORS.textMuted;

type SelectorProps = {
  active: ItemRankingType;
  onChange: (type: ItemRankingType) => void;
};

export function ItemRankingSelector({ active, onChange }: SelectorProps) {
  const { t } = useTranslation();
  return (
    <View style={styles.choices} accessibilityRole="tablist">
      {CHOICE_ROWS.map((row, rowIndex) => (
        <View key={rowIndex} style={styles.choiceRow}>
          {row.map((choice) => {
            const selected = choice.key === active;
            const accent = accentOf(choice.key);
            return (
              <TouchableOpacity
                key={choice.key}
                style={[styles.choice, selected && { backgroundColor: `${accent}2E`, borderColor: `${accent}AA` }]}
                onPress={() => onChange(choice.key)}
                accessibilityRole="tab"
                accessibilityState={{ selected }}
              >
                {choice.icon && <Ionicons name={choice.icon} size={15} color={selected ? accent : `${accent}BB`} />}
                <Text style={[styles.choiceText, selected && { color: 'white' }]} numberOfLines={1}>
                  {t(choice.label)}
                </Text>
              </TouchableOpacity>
            );
          })}
        </View>
      ))}
    </View>
  );
}

type Props = {
  type: ItemRankingType;
  items: ItemStatistics[];
  onOpen: (itemName: string) => void;
};

export function ItemRankingCard({ type, items, onOpen }: Props) {
  const { t } = useTranslation();
  const accent = accentOf(type);
  const head = TITLE[type];
  const priceView = type === 'rise' || type === 'drop';

  const invoices = (count: number) =>
    count === 1 ? t('itemRank.invoiceOne') : t('itemRank.invoiceMany').replace('{count}', String(count));
  const suppliers = (count: number) =>
    count === 1 ? t('itemRank.supplierOne') : t('itemRank.supplierMany').replace('{count}', String(count));

  const percent = formatPercentChange;
  // "12 кг", "2,5 л" - the unit the ranking counts the item in.
  const quantity = (item: ItemStatistics) => {
    const text = Number.isInteger(item.quantity) ? formatAmount(item.quantity, 0) : formatAmount(item.quantity, 2).replace(/0$/, '');
    return `${text} ${item.unit || ''}`.trim();
  };
  // "02.10" - with the year only when the two days are in different years.
  const day = (text: string | null | undefined, withYear: boolean) => {
    if (!text) return '';
    const [year, month, date] = text.split('-');
    return withYear ? `${date}.${month}.${year.slice(2)}` : `${date}.${month}`;
  };
  const perUnit = (item: ItemStatistics) => (item.price_unit ? ` / ${item.price_unit}` : '');

  const mainValue = (item: ItemStatistics) => {
    if (type === 'quantity') return quantity(item);
    if (type === 'frequency') return invoices(item.frequency);
    return formatMoney(item.total_value);
  };
  const meta = (item: ItemStatistics) => {
    if (type === 'frequency') return `${formatMoney(item.total_value)} · ${suppliers(item.supplier_count)}`;
    return `${invoices(item.frequency)} · ${suppliers(item.supplier_count)}`;
  };

  return (
    <LinearGradient
      colors={[`${accent}24`, `${accent}08`, COLORS.surface]}
      locations={[0, 0.35, 1]}
      start={{ x: 0, y: 0 }}
      end={{ x: 1, y: 1 }}
      style={[styles.card, { borderColor: `${accent}40` }]}
    >
      <View style={styles.header}>
        <View style={[styles.headerIcon, { backgroundColor: `${accent}26` }]}>
          <Ionicons name={head.icon} size={20} color={accent} />
        </View>
        <View style={styles.headerText}>
          <Text style={styles.title}>{t(head.title)}</Text>
          <Text style={styles.hint}>{t(head.hint)}</Text>
        </View>
      </View>

      {items.length === 0 ? (
        <View style={styles.empty}>
          <Ionicons name={priceView ? `${head.icon}-outline` as IconName : 'pricetags-outline'} size={40} color={COLORS.textMuted} />
          <Text style={styles.emptyText}>{t(head.empty)}</Text>
        </View>
      ) : (
        items.map((item, index) => {
          const medal = index < 3 ? MEDALS[index] : null;
          const change = item.price_change_percent;
          const withYear = !!item.first_date && !!item.last_date && item.first_date.slice(0, 4) !== item.last_date.slice(0, 4);
          const name = itemTitle(item.item_name);
          return (
            <TouchableOpacity
              key={item.item_name}
              style={styles.row}
              onPress={() => onOpen(item.item_name)}
              accessibilityRole="button"
              accessibilityLabel={`${index + 1}. ${name}, ${priceView && change != null ? percent(change) : mainValue(item)}`}
            >
              {medal ? (
                <LinearGradient colors={medal.colors} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.rank}>
                  <Text style={[styles.rankText, { color: medal.text }]}>{index + 1}</Text>
                </LinearGradient>
              ) : (
                <View style={[styles.rank, styles.rankPlain]}>
                  <Text style={[styles.rankText, { color: COLORS.textSecondary }]}>{index + 1}</Text>
                </View>
              )}

              <View style={styles.info}>
                <Text style={styles.name} numberOfLines={2}>{name}</Text>
                {priceView && item.first_price != null && item.last_price != null ? (
                  <>
                    {/* The two purchases compared: their prices, then their days */}
                    <Text style={styles.prices} numberOfLines={2}>
                      {formatUnitPrice(item.first_price)} → {formatUnitPrice(item.last_price)} €{perUnit(item)}
                    </Text>
                    <Text style={styles.dates}>
                      {day(item.first_date, withYear)} → {day(item.last_date, withYear)}
                    </Text>
                  </>
                ) : (
                  <Text style={styles.meta} numberOfLines={2}>{meta(item)}</Text>
                )}
              </View>

              <View style={styles.values}>
                {priceView && change != null ? (
                  <View style={styles.bigChange}>
                    <Ionicons name={change > 0 ? 'arrow-up' : 'arrow-down'} size={14} color={changeColor(change)} />
                    <Text style={[styles.bigChangeText, { color: changeColor(change) }]}>{percent(change)}</Text>
                  </View>
                ) : (
                  <>
                    <Text style={styles.mainValue} numberOfLines={1}>{mainValue(item)}</Text>
                    {/* Only a price that moved: no chip for one bought once
                        (unknown) or at the same price (the item's card says). */}
                    {change != null && change !== 0 && (
                      <View style={[styles.chip, { backgroundColor: `${changeColor(change)}1F` }]}>
                        <Ionicons name={change > 0 ? 'trending-up' : 'trending-down'} size={12} color={changeColor(change)} />
                        <Text style={[styles.chipText, { color: changeColor(change) }]}>{percent(change)}</Text>
                      </View>
                    )}
                  </>
                )}
              </View>
              <Ionicons name="chevron-forward" size={16} color={COLORS.textMuted} />
            </TouchableOpacity>
          );
        })
      )}

      {priceView && (
        <View style={styles.footnote}>
          <Ionicons name="information-circle-outline" size={14} color={COLORS.textMuted} />
          <Text style={styles.footnoteText}>{t('itemRank.changeNote')}</Text>
        </View>
      )}
    </LinearGradient>
  );
}

const styles = StyleSheet.create({
  choices: {
    gap: 8,
    marginBottom: 12,
  },
  choiceRow: {
    flexDirection: 'row',
    gap: 4,
    padding: 4,
    borderRadius: 12,
    backgroundColor: COLORS.surface,
  },
  choice: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
    paddingVertical: 8,
    paddingHorizontal: 4,
    borderRadius: 9,
    borderWidth: 1,
    borderColor: 'transparent',
  },
  choiceText: {
    fontSize: 13,
    fontWeight: '600',
    color: COLORS.textSecondary,
    flexShrink: 1,
  },
  card: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 12,
    marginBottom: 16,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    marginBottom: 14,
  },
  headerIcon: {
    width: 38,
    height: 38,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  headerText: {
    flex: 1,
  },
  title: {
    fontSize: 17,
    fontWeight: '700',
    color: 'white',
  },
  hint: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 2,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: `${COLORS.background}CC`,
    borderRadius: 12,
    paddingVertical: 10,
    paddingLeft: 10,
    paddingRight: 6,
    marginBottom: 8,
  },
  rank: {
    width: 28,
    height: 28,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
  },
  rankPlain: {
    backgroundColor: COLORS.surface,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  rankText: {
    fontSize: 13,
    fontWeight: '800',
  },
  info: {
    flex: 1,
    minWidth: 0,
  },
  name: {
    fontSize: 14,
    fontWeight: '600',
    color: 'white',
    lineHeight: 19,
  },
  meta: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 3,
  },
  prices: {
    fontSize: 12,
    color: COLORS.textSecondary,
    marginTop: 3,
  },
  values: {
    alignItems: 'flex-end',
    gap: 4,
    maxWidth: '42%',
  },
  mainValue: {
    fontSize: 14,
    fontWeight: '700',
    color: 'white',
  },
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 999,
  },
  chipText: {
    fontSize: 11,
    fontWeight: '700',
  },
  bigChange: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 2,
  },
  bigChangeText: {
    fontSize: 17,
    fontWeight: '800',
  },
  dates: {
    fontSize: 11,
    color: COLORS.textMuted,
    marginTop: 1,
  },
  empty: {
    alignItems: 'center',
    paddingVertical: 28,
    gap: 10,
  },
  emptyText: {
    fontSize: 14,
    color: COLORS.textMuted,
    textAlign: 'center',
    paddingHorizontal: 16,
  },
  footnote: {
    flexDirection: 'row',
    gap: 6,
    marginTop: 4,
    paddingHorizontal: 2,
  },
  footnoteText: {
    flex: 1,
    fontSize: 11,
    lineHeight: 15,
    color: COLORS.textMuted,
  },
});
