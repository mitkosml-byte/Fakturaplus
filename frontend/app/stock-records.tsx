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
  RefreshControl,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect, useRouter } from 'expo-router';
import { format } from 'date-fns/format';
import { AmbientGlow } from '../src/components/AmbientGlow';
import { AccessDenied, ChipTabs, ScreenEnter } from '../src/components';
import DateTimePickerModal from '../src/components/AppDateTimePicker';
import { api } from '../src/services/api';
import type { StockCount, WriteOff } from '../src/types';
import { useTranslation } from '../src/i18n';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatAmount, formatMoney, readAmount } from '../src/utils/money';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

type Tab = 'writeOffs' | 'counts';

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
  };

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
        await api.createWriteOff({ date, item_name: item.trim(), quantity: howMuch, unit: unit.trim() || 'бр.', value: amount, reason: reason.trim() });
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
    if (Number.isNaN(amount)) {
      Alert.alert(t('common.error'), t('stock.fillCount'));
      return;
    }
    setSaving(true);
    try {
      await api.createStockCount({ date, value: amount, note: note.trim() || null });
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
                      <TextInput style={styles.input} value={item} onChangeText={setItem} placeholder={t('stock.item')}
                        placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.item')} maxLength={120} />
                    ))}
                    <View style={styles.pair}>
                      <View style={{ flex: 1 }}>
                        {field(t('stock.quantity'), (
                          <TextInput style={styles.input} value={quantity} onChangeText={setQuantity} keyboardType="decimal-pad"
                            placeholder="0" placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.quantity')} />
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
                      <TextInput style={styles.input} value={value} onChangeText={setValue} keyboardType="decimal-pad"
                        placeholder="0,00 €" placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.value')} />
                    ))}
                    {field(t('stock.reason'), (
                      <TextInput style={styles.input} value={reason} onChangeText={setReason} placeholder={t('stock.reasonHint')}
                        placeholderTextColor={COLORS.textMuted} accessibilityLabel={t('stock.reason')} maxLength={300} />
                    ))}
                  </>
                ) : (
                  <>
                    {field(t('stock.stockValue'), (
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
