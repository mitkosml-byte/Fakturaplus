import React, { useCallback, useState } from 'react';
import {
  View,
  Text,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  ActivityIndicator,
  ImageBackground,
  TextInput,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect, useRouter } from 'expo-router';
import { format } from 'date-fns/format';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { AccessDenied, ChipTabs, ScreenEnter, PurchasedItemPicker, itemTitle } from '../src/components';
import DateTimePickerModal from '../src/components/AppDateTimePicker';
import { api } from '../src/services/api';
import type { PurchaseItem, StockCount, StockLine, WriteOff } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, readAmount } from '../src/utils/money';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

type Tab = 'writeOffs' | 'counts';
// A count item by item: what was bought, how much of it is there.
type CountLine = { item: PurchaseItem; quantity: string };

// "2026-11-12" as "12.11.2026".
const fullDay = (text: string) => text.split('-').reverse().join('.');

// Брак и наличности: the goods written off, as their protocol has them
// (the item, how much, its value at the purchase price, why), and the
// stock counted at a date - both read by Финансово здраве against the
// purchases. Kept by whoever handles the purchases.
export default function StockRecordsScreen() {
  const router = useRouter();
  const { t, language, dateLocale } = useTranslation();
  const [tab, setTab] = useState<Tab>('writeOffs');
  const [writeOffs, setWriteOffs] = useState<WriteOff[]>([]);
  const [counts, setCounts] = useState<StockCount[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [denied, setDenied] = useState(false);
  const [saving, setSaving] = useState(false);
  // The form - one date for both tabs.
  const [day, setDay] = useState(new Date());
  const [picking, setPicking] = useState(false);
  const [item, setItem] = useState('');
  const [quantity, setQuantity] = useState('');
  const [unit, setUnit] = useState('бр.');
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  // The item picked from what was bought: its last purchase price values the
  // write-off, until the value is typed by hand.
  const [picked, setPicked] = useState<PurchaseItem | null>(null);
  const [valueTyped, setValueTyped] = useState(false);
  // A count: one total, or item by item at their last purchase prices.
  const [countByItems, setCountByItems] = useState(false);
  const [countSearch, setCountSearch] = useState('');
  const [countLines, setCountLines] = useState<CountLine[]>([]);

  const load = useCallback(async () => {
    try {
      const [offs, stock] = await Promise.all([api.getWriteOffs(), api.getStockCounts()]);
      setWriteOffs(offs);
      setCounts(stock);
    } catch (error: any) {
      if (error?.status === 403) setDenied(true);
      else Alert.alert(t('common.error'), error?.message ?? String(error));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [t]);

  useFocusEffect(
    useCallback(() => {
      load();
    }, [load])
  );

  if (denied) return <AccessDenied />;

  const clearForm = () => {
    setItem('');
    setQuantity('');
    setValue('');
    setReason('');
    setNote('');
    setPicked(null);
    setValueTyped(false);
    setCountLines([]);
    setCountSearch('');
  };

  // At the last purchase price: the quantity times it, until a value is typed.
  const priced = (howMuch: string, item: PurchaseItem | null) => {
    const amount = readAmount(howMuch);
    if (!item || !(amount > 0) || valueTyped) return;
    setValue(formatAmount(Math.round(amount * item.unit_price * 100) / 100, 2));
  };

  const pickItem = (bought: PurchaseItem) => {
    setPicked(bought);
    setItem(itemTitle(bought.item_name));
    if (bought.unit) setUnit(bought.unit);
    setValueTyped(false);
    const amount = readAmount(quantity);
    if (amount > 0) setValue(formatAmount(Math.round(amount * bought.unit_price * 100) / 100, 2));
  };

  const lineValue = (line: CountLine) => {
    const amount = readAmount(line.quantity);
    return amount > 0 ? Math.round(amount * line.item.unit_price * 100) / 100 : 0;
  };
  const countTotal = countLines.reduce((sum, line) => sum + lineValue(line), 0);

  const save = async () => {
    const date = format(day, 'yyyy-MM-dd');
    const amount = readAmount(value);
    if (tab === 'writeOffs') {
      const howMuch = readAmount(quantity);
      if (!item.trim() || !(howMuch > 0) || Number.isNaN(amount) || !reason.trim()) {
        Alert.alert(t('common.error'), t('stock.fillWriteOff'));
        return;
      }
      setSaving(true);
      try {
        await api.createWriteOff({
          date, item_name: item.trim(), quantity: howMuch, unit: unit.trim() || 'бр.', value: amount, reason: reason.trim(),
          unit_price: picked ? picked.unit_price : null,
        });
        clearForm();
        Toast.success(t('stock.saved'));
        await load();
      } catch (error: any) {
        Alert.alert(t('common.error'), error.message);
      } finally {
        setSaving(false);
      }
      return;
    }
    const lines: StockLine[] = countLines
      .filter((line) => readAmount(line.quantity) > 0)
      .map((line) => ({ item_name: line.item.item_name, quantity: readAmount(line.quantity), unit: line.item.unit, unit_price: line.item.unit_price }));
    if (countByItems ? lines.length === 0 : Number.isNaN(amount)) {
      Alert.alert(t('common.error'), countByItems ? t('stock.fillCountLines') : t('stock.fillCount'));
      return;
    }
    setSaving(true);
    try {
      await api.createStockCount(countByItems
        ? { date, value: countTotal, note: note.trim() || null, lines }
        : { date, value: amount, note: note.trim() || null });
      clearForm();
      Toast.success(t('stock.saved'));
      await load();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSaving(false);
    }
  };

  const remove = (kind: Tab, id: string) => {
    Alert.alert(t('stock.title'), t('stock.deleteConfirm'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.delete'),
        style: 'destructive',
        onPress: async () => {
          try {
            if (kind === 'writeOffs') await api.deleteWriteOff(id);
            else await api.deleteStockCount(id);
            await load();
          } catch (error: any) {
            Alert.alert(t('common.error'), error.message);
          }
        },
      },
    ]);
  };

  const field = (label: string, input: React.ReactNode) => (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      {input}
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
              <Text style={styles.title}>{t('stock.title')}</Text>
              <View style={{ width: 40 }} />
            </View>

            <ScrollView
              style={styles.content}
              contentContainerStyle={{ paddingBottom: 40 }}
              keyboardShouldPersistTaps="handled"
              refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); load(); }} tintColor={COLORS.primary} />}
            >
              <Text style={styles.intro}>{t('stock.intro')}</Text>
              <ChipTabs
                active={tab}
                onChange={(key) => setTab(key)}
                options={[
                  { key: 'writeOffs', label: t('stock.tabWriteOffs'), icon: 'trash-outline' },
                  { key: 'counts', label: t('stock.tabCounts'), icon: 'cube-outline' },
                ]}
              />

              <View style={styles.card}>
                {tab === 'writeOffs' && <Text style={styles.hint}>{t('stock.protocolHint')}</Text>}
                {field(t('stock.date'), (
                  <TouchableOpacity style={styles.input} onPress={() => setPicking(true)} accessibilityRole="button">
                    <Ionicons name="calendar-outline" size={16} color={COLORS.textSecondary} />
                    <Text style={styles.inputText}>{format(day, 'd MMM yyyy', { locale: dateLocale })}</Text>
                  </TouchableOpacity>
                ))}
                {tab === 'writeOffs' ? (
                  <>
                    {field(t('stock.item'), (
                      <PurchasedItemPicker
                        inputStyle={styles.input}
                        value={item}
                        onChangeText={(text) => {
                          setItem(text);
                          if (picked && text !== itemTitle(picked.item_name)) setPicked(null);
                        }}
                        onPick={pickItem}
                        placeholder={t('stock.itemSearch')}
                        accessibilityLabel={t('stock.item')}
                      />
                    ))}
                    <View style={styles.pair}>
                      <View style={{ flex: 1 }}>
                        {field(t('stock.quantity'), (
                          <TextInput style={styles.input} value={quantity} onChangeText={(text) => { setQuantity(text); priced(text, picked); }}
                            keyboardType="decimal-pad" placeholder="0" placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.quantity')} />
                        ))}
                      </View>
                      <View style={{ width: 110 }}>
                        {field(t('stock.unit'), (
                          <TextInput style={styles.input} value={unit} onChangeText={setUnit} maxLength={20}
                            accessibilityLabel={t('stock.unit')} />
                        ))}
                      </View>
                    </View>
                    {field(t('stock.value'), (
                      <TextInput style={styles.input} value={value} onChangeText={(text) => { setValue(text); setValueTyped(true); }}
                        keyboardType="decimal-pad" placeholder="0,00 €" placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.value')} />
                    ))}
                    {picked && (
                      <Text style={styles.priceHint}>
                        {t('stock.atLastPrice')
                          .replace('{price}', formatMoney(picked.unit_price))
                          .replace('{unit}', picked.unit || unit)
                          .replace('{supplier}', picked.supplier || '—')
                          .replace('{date}', picked.date ? fullDay(picked.date) : '—')}
                      </Text>
                    )}
                    {field(t('stock.reason'), (
                      <TextInput style={styles.input} value={reason} onChangeText={setReason} placeholder={t('stock.reasonHint')}
                        placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.reason')} maxLength={300} />
                    ))}
                  </>
                ) : (
                  <>
                    <View style={styles.modeRow}>
                      {[false, true].map((byItems) => (
                        <TouchableOpacity
                          key={String(byItems)}
                          style={[styles.modeChip, countByItems === byItems && styles.modeChipActive]}
                          onPress={() => setCountByItems(byItems)}
                          accessibilityRole="button"
                        >
                          <Text style={[styles.modeChipText, countByItems === byItems && styles.modeChipTextActive]}>
                            {t(byItems ? 'stock.countByItems' : 'stock.countTotal')}
                          </Text>
                        </TouchableOpacity>
                      ))}
                    </View>
                    {countByItems ? (
                      <>
                        <Text style={styles.hint}>{t('stock.countByItemsHint')}</Text>
                        <PurchasedItemPicker
                          inputStyle={styles.input}
                          value={countSearch}
                          onChangeText={setCountSearch}
                          onPick={(bought) => {
                            setCountSearch('');
                            setCountLines((lines) => lines.some((line) => line.item.item_name === bought.item_name && line.item.unit === bought.unit)
                              ? lines : [...lines, { item: bought, quantity: '' }]);
                          }}
                          placeholder={t('stock.addCountItem')}
                          accessibilityLabel={t('stock.addCountItem')}
                        />
                        {countLines.map((line, index) => (
                          <View key={`${line.item.item_name}|${line.item.unit || ''}`} style={styles.countLine}>
                            <View style={{ flex: 1, minWidth: 0 }}>
                              <Text style={styles.countName} numberOfLines={1}>{itemTitle(line.item.item_name)}</Text>
                              <Text style={styles.countMeta}>
                                {formatMoney(line.item.unit_price)}{line.item.unit ? ` / ${line.item.unit}` : ''} · {formatMoney(lineValue(line))}
                              </Text>
                            </View>
                            <TextInput
                              style={[styles.input, styles.countQuantity]}
                              value={line.quantity}
                              onChangeText={(text) => setCountLines((lines) => lines.map((other, at) => (at === index ? { ...other, quantity: text } : other)))}
                              keyboardType="decimal-pad"
                              placeholder={line.item.unit || '0'}
                              placeholderTextColor={COLORS.textMuted}
                              accessibilityLabel={`${t('stock.quantity')}: ${itemTitle(line.item.item_name)}`}
                            />
                            <TouchableOpacity
                              onPress={() => setCountLines((lines) => lines.filter((_, at) => at !== index))}
                              accessibilityLabel={t('common.delete')}
                              style={styles.delete}
                            >
                              <Ionicons name="close" size={18} color={COLORS.textMuted} />
                            </TouchableOpacity>
                          </View>
                        ))}
                        {countLines.length > 0 && (
                          <Text style={styles.countTotal}>{t('stock.countTotalIs').replace('{amount}', formatMoney(countTotal))}</Text>
                        )}
                      </>
                    ) : field(t('stock.stockValue'), (
                      <TextInput style={styles.input} value={value} onChangeText={setValue} keyboardType="decimal-pad"
                        placeholder="0,00 €" placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.stockValue')} />
                    ))}
                    {field(t('stock.note'), (
                      <TextInput style={styles.input} value={note} onChangeText={setNote} maxLength={300}
                        accessibilityLabel={t('stock.note')} />
                    ))}
                  </>
                )}
                <TouchableOpacity style={[styles.primaryButton, saving && { opacity: 0.6 }]} onPress={save} disabled={saving}
                  accessibilityRole="button">
                  <Text style={styles.primaryButtonText}>{t('stock.add')}</Text>
                </TouchableOpacity>
              </View>

              {loading ? (
                <ActivityIndicator size="large" color={COLORS.primary} style={{ marginTop: 24 }} />
              ) : tab === 'writeOffs' ? (
                writeOffs.length === 0 ? (
                  <Text style={styles.empty}>{t('stock.emptyWriteOffs')}</Text>
                ) : (
                  writeOffs.map((row) => (
                    <View key={row.id} style={styles.row}>
                      <View style={{ flex: 1, minWidth: 0 }}>
                        <Text style={styles.rowTitle} numberOfLines={2}>{row.item_name}</Text>
                        <Text style={styles.rowSub}>
                          {fullDay(row.date)} · {formatAmount(row.quantity, Number.isInteger(row.quantity) ? 0 : 2)} {row.unit} · {row.reason}
                        </Text>
                      </View>
                      <Text style={styles.rowAmount}>{formatMoney(row.value)}</Text>
                      <TouchableOpacity onPress={() => remove('writeOffs', row.id)} accessibilityLabel={t('common.delete')} style={styles.delete}>
                        <Ionicons name="trash-outline" size={18} color={COLORS.textMuted} />
                      </TouchableOpacity>
                    </View>
                  ))
                )
              ) : counts.length === 0 ? (
                <Text style={styles.empty}>{t('stock.emptyCounts')}</Text>
              ) : (
                counts.map((row) => (
                  <View key={row.id} style={styles.row}>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={styles.rowTitle}>{fullDay(row.date)}</Text>
                      {!!row.lines?.length && (
                        <Text style={styles.rowSub}>{t('stock.countedItems').replace('{count}', String(row.lines.length))}</Text>
                      )}
                      {!!row.note && <Text style={styles.rowSub} numberOfLines={2}>{row.note}</Text>}
                    </View>
                    <Text style={styles.rowAmount}>{formatMoney(row.value)}</Text>
                    <TouchableOpacity onPress={() => remove('counts', row.id)} accessibilityLabel={t('common.delete')} style={styles.delete}>
                      <Ionicons name="trash-outline" size={18} color={COLORS.textMuted} />
                    </TouchableOpacity>
                  </View>
                ))
              )}
            </ScrollView>
            <DateTimePickerModal
              isVisible={picking}
              mode="date"
              date={day}
              maximumDate={new Date()}
              onConfirm={(picked) => {
                setDay(picked);
                setPicking(false);
              }}
              onCancel={() => setPicking(false)}
              confirmTextIOS={t('common.select')}
              cancelTextIOS={t('common.cancel')}
              locale={language}
            />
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
  intro: { fontSize: 13, color: COLORS.textSecondary, lineHeight: 19, marginBottom: 12 },
  card: { backgroundColor: COLORS.surface, borderRadius: 14, padding: 14, marginTop: 12, marginBottom: 14, gap: 10 },
  hint: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17 },
  field: { gap: 5 },
  label: { color: COLORS.textSecondary, fontSize: 12, fontWeight: '600' },
  input: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: COLORS.background,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: COLORS.border,
    paddingHorizontal: 12,
    paddingVertical: 10,
    color: 'white',
    fontSize: 15,
  },
  inputText: { color: 'white', fontSize: 15 },
  pair: { flexDirection: 'row', gap: 10 },
  priceHint: { color: COLORS.textSecondary, fontSize: 12, lineHeight: 17, marginTop: -4 },
  modeRow: { flexDirection: 'row', gap: 8 },
  modeChip: { paddingHorizontal: 14, paddingVertical: 8, borderRadius: 20, backgroundColor: COLORS.background },
  modeChipActive: { backgroundColor: COLORS.primary },
  modeChipText: { color: COLORS.textSecondary, fontSize: 13, fontWeight: '600' },
  modeChipTextActive: { color: 'white' },
  countLine: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  countName: { color: 'white', fontSize: 14, fontWeight: '600' },
  countMeta: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2 },
  countQuantity: { width: 90, textAlign: 'right' },
  countTotal: { color: 'white', fontSize: 15, fontWeight: '700', textAlign: 'right' },
  primaryButton: { backgroundColor: COLORS.primary, borderRadius: 12, padding: 13, alignItems: 'center', marginTop: 4 },
  primaryButtonText: { color: 'white', fontSize: 15, fontWeight: '600' },
  empty: { color: COLORS.textMuted, fontSize: 13, textAlign: 'center', marginTop: 8 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 12,
    marginBottom: 8,
  },
  rowTitle: { color: 'white', fontSize: 14, fontWeight: '600' },
  rowSub: { color: COLORS.textSecondary, fontSize: 12, marginTop: 2, lineHeight: 16 },
  rowAmount: { color: 'white', fontSize: 14, fontWeight: '700' },
  delete: { padding: 4 },
});
