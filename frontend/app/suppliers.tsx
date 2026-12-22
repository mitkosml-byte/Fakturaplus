import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  TextInput,
  ActivityIndicator,
  ImageBackground,
  Linking,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { differenceInCalendarDays } from 'date-fns/differenceInCalendarDays';
import { format } from 'date-fns/format';
import { parseISO } from 'date-fns/parseISO';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import type { SupplierCard, SupplierInput, SupplierListItem } from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter, BottomSheet, AnimatedEmptyIcon, SkeletonRow, itemTitle } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';
import { formatMoney } from '../src/utils/money';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

const EMPTY_FORM: SupplierInput = { eik: '', vat_number: '', address: '', phone: '', email: '', iban: '', notes: '' };
const FIELDS: { key: keyof SupplierInput; label: string; keyboard?: 'number-pad' | 'email-address' | 'phone-pad' }[] = [
  { key: 'eik', label: 'customers.eik', keyboard: 'number-pad' },
  { key: 'vat_number', label: 'customers.vatNumber' },
  { key: 'address', label: 'customers.address' },
  { key: 'phone', label: 'customers.phone', keyboard: 'phone-pad' },
  { key: 'email', label: 'customers.email', keyboard: 'email-address' },
  { key: 'iban', label: 'suppliers.iban' },
  { key: 'notes', label: 'customers.notes' },
];

// The business's suppliers, each once - remembered from its own invoices,
// as customers are from the invoices issued to them - and one card per
// supplier with what was bought from it, what is left to pay, its prices,
// the days it delivers on, its recurring expenses and what was ordered
// from it and still waits (server: routers/suppliers.py). Opened from an
// invoice or the statistics with ?name=, from an order with ?id=. Its phone
// and email are a tap from a call or an email.
export default function SuppliersScreen() {
  const { t, dateLocale } = useTranslation();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const canSee = hasPermission('manage_invoices') || hasPermission('view_statistics');
  const canEdit = hasPermission('manage_invoices');
  const params = useLocalSearchParams<{ name?: string; id?: string }>();

  const [suppliers, setSuppliers] = useState<SupplierListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [search, setSearch] = useState('');
  const [card, setCard] = useState<SupplierCard | null>(null);
  const [cardLoading, setCardLoading] = useState(false);
  const [formVisible, setFormVisible] = useState(false);
  const [form, setForm] = useState<SupplierInput>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const openedByName = useRef(false);

  const loadData = useCallback(async () => {
    if (!canSee) {
      setLoading(false);
      return [] as SupplierListItem[];
    }
    try {
      const list = await api.getSuppliers();
      setSuppliers(list);
      return list;
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
      return [] as SupplierListItem[];
    } finally {
      setLoading(false);
    }
  }, [canSee, t]);

  const openCard = useCallback(async (id: string) => {
    setCardLoading(true);
    try {
      setCard(await api.getSupplierCard(id));
    } catch (error: any) {
      Alert.alert(t('common.error'), error?.message || '');
    } finally {
      setCardLoading(false);
    }
  }, [t]);

  useEffect(() => {
    loadData().then((list) => {
      // From an invoice, the statistics or an order: that supplier's card.
      if (openedByName.current || !(params.name || params.id)) return;
      openedByName.current = true;
      if (params.id) {
        openCard(params.id);
        return;
      }
      const wanted = (params.name || '').trim().toLowerCase();
      const found = list.find((s) => s.name.trim().toLowerCase() === wanted);
      if (found) openCard(found.id);
    });
  }, [loadData, openCard, params.name, params.id]);

  const shown = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) return suppliers;
    return suppliers.filter((s) => [s.name, s.eik, s.email].some((value) => (value || '').toLowerCase().includes(query)));
  }, [suppliers, search]);

  const openForm = () => {
    if (!card) return;
    const s = card.supplier;
    setForm({
      eik: s.eik || '', vat_number: s.vat_number || '', address: s.address || '', phone: s.phone || '',
      email: s.email || '', iban: s.iban || '', notes: s.notes || '',
    });
    setFormVisible(true);
  };

  const save = async () => {
    if (!card) return;
    setSaving(true);
    try {
      await api.updateSupplier(card.supplier.id, form);
      Haptics.success();
      Toast.success(t('suppliers.saved'));
      setFormVisible(false);
      await openCard(card.supplier.id);
      loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error?.message || '');
    } finally {
      setSaving(false);
    }
  };

  const day = (iso?: string | null) => (iso ? format(parseISO(iso), 'd MMM yyyy', { locale: dateLocale }) : '—');
  const openInvoice = (id: string) => {
    setCard(null);
    router.push({ pathname: '/invoices', params: { invoiceId: id } });
  };
  const weekdays = (days: number[]) =>
    days.map((d) => format(new Date(2024, 0, 1 + d), 'EEEE', { locale: dateLocale })).join(', ');
  // "пт, 13.12" - a delivery's day.
  const shortDay = (iso: string) => format(parseISO(iso), 'EEE, dd.MM', { locale: dateLocale });
  // "поръчано вчера от Радка · за пт, 13.12".
  const orderedText = (entry: { ordered_at: string; ordered_by: string | null; delivery: string | null }) => {
    const days = Math.max(0, differenceInCalendarDays(new Date(), parseISO(entry.ordered_at)));
    const when = days === 0 ? t('reorder.today') : days === 1 ? t('reorder.yesterday') : t('reorder.daysAgo').replace('{count}', String(days));
    const text = (entry.ordered_by ? t('reorder.orderedWhenBy') : t('reorder.orderedWhen'))
      .replace('{when}', when).replace('{name}', entry.ordered_by || '');
    return entry.delivery ? `${text} · ${t('reorder.forDay').replace('{day}', shortDay(entry.delivery))}` : text;
  };
  const call = (phone: string) => {
    Linking.openURL(`tel:${phone.replace(/[^\d+]/g, '')}`).catch(() => Alert.alert(t('reorder.call'), phone));
  };
  const writeTo = (email: string) => {
    Linking.openURL(`mailto:${email}`).catch(() => Alert.alert(t('customers.email'), email));
  };

  if (!canSee) {
    return <AccessDenied />;
  }

  return (
    <ScreenEnter>
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.container} edges={['top']}>
            <View style={styles.header}>
              <TouchableOpacity onPress={() => router.back()} style={styles.headerButton}>
                <Ionicons name="arrow-back" size={24} color="white" />
              </TouchableOpacity>
              <Text style={styles.title}>{t('suppliers.title')}</Text>
              <View style={styles.headerButton} />
            </View>

            <View style={styles.searchBox}>
              <Ionicons name="search" size={16} color={COLORS.textMuted} />
              <TextInput
                style={styles.searchInput}
                value={search}
                onChangeText={setSearch}
                placeholder={t('suppliers.search')}
                placeholderTextColor={COLORS.textMuted}
              />
            </View>

            {loading ? (
              <View style={{ paddingHorizontal: 16, paddingTop: 12 }}>
                <SkeletonRow /><SkeletonRow /><SkeletonRow />
              </View>
            ) : (
              <ScrollView
                style={styles.content}
                contentContainerStyle={{ paddingBottom: 32 }}
                refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await loadData(); setRefreshing(false); }} tintColor={COLORS.primary} />}
              >
                {shown.length === 0 && (
                  <View style={styles.emptyContainer}>
                    <AnimatedEmptyIcon name="business-outline" size={64} color={COLORS.border} />
                    <Text style={styles.emptyText}>{search ? t('suppliers.noMatch') : t('suppliers.empty')}</Text>
                    {!search && <Text style={styles.emptyHint}>{t('suppliers.emptyHint')}</Text>}
                  </View>
                )}
                {shown.map((supplier) => (
                  <TouchableOpacity key={supplier.id} style={styles.card} onPress={() => openCard(supplier.id)}>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={styles.name} numberOfLines={1}>{supplier.name}</Text>
                      <Text style={styles.meta} numberOfLines={1}>
                        {[
                          t('suppliers.bought').replace('{amount}', formatMoney(supplier.total)),
                          supplier.last_date && t('suppliers.lastOn').replace('{date}', day(supplier.last_date)),
                        ].filter(Boolean).join(' · ')}
                      </Text>
                      {supplier.unpaid > 0 && (
                        <Text style={[styles.meta, { color: supplier.overdue > 0 ? COLORS.danger : COLORS.warning }]}>
                          {t('suppliers.toPay').replace('{amount}', formatMoney(supplier.unpaid))}
                          {supplier.overdue > 0 ? ` · ${t('suppliers.overdue').replace('{amount}', formatMoney(supplier.overdue))}` : ''}
                        </Text>
                      )}
                    </View>
                    <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
                  </TouchableOpacity>
                ))}
              </ScrollView>
            )}

            {cardLoading && (
              <View style={styles.cardLoading}><ActivityIndicator color={COLORS.primary} /></View>
            )}

            <BottomSheet visible={!!card} onClose={() => setCard(null)}>
              {card && (
                <ScrollView style={styles.sheet} contentContainerStyle={{ paddingBottom: 30 }}>
                  <View style={styles.sheetHeader}>
                    <Text style={styles.sheetTitle} numberOfLines={2}>{card.supplier.name}</Text>
                    {canEdit && (
                      <TouchableOpacity onPress={openForm} accessibilityLabel={t('suppliers.edit')}>
                        <Ionicons name="create-outline" size={20} color={COLORS.primary} />
                      </TouchableOpacity>
                    )}
                  </View>
                  {[card.supplier.eik && `${t('customers.eikShort')} ${card.supplier.eik}`,
                    card.supplier.vat_number && `${t('customers.vatShort')} ${card.supplier.vat_number}`,
                    card.supplier.address]
                    .filter(Boolean).map((line) => <Text key={String(line)} style={styles.detail}>{line}</Text>)}
                  {/* A tap calls the supplier or writes to it. */}
                  {card.supplier.phone && (
                    <TouchableOpacity
                      style={styles.contactRow}
                      onPress={() => call(card.supplier.phone as string)}
                      accessibilityRole="link"
                      accessibilityLabel={`${t('reorder.call')}: ${card.supplier.phone}`}
                    >
                      <Ionicons name="call-outline" size={15} color={COLORS.primary} />
                      <Text style={styles.contactText}>{card.supplier.phone}</Text>
                    </TouchableOpacity>
                  )}
                  {card.supplier.email && (
                    <TouchableOpacity
                      style={styles.contactRow}
                      onPress={() => writeTo(card.supplier.email as string)}
                      accessibilityRole="link"
                    >
                      <Ionicons name="mail-outline" size={15} color={COLORS.primary} />
                      <Text style={styles.contactText}>{card.supplier.email}</Text>
                    </TouchableOpacity>
                  )}
                  {[card.supplier.iban && `IBAN ${card.supplier.iban}`, card.supplier.notes]
                    .filter(Boolean).map((line) => <Text key={String(line)} style={styles.detail}>{line}</Text>)}
                  {canEdit && !card.supplier.phone && !card.supplier.email && !card.supplier.iban && (
                    <TouchableOpacity onPress={openForm}>
                      <Text style={styles.addDetails}>{t('suppliers.addDetails')}</Text>
                    </TouchableOpacity>
                  )}

                  <View style={styles.statsRow}>
                    <View style={styles.stat}>
                      <Text style={styles.statLabel}>{t('suppliers.boughtLabel')}</Text>
                      <Text style={styles.statValue}>{formatMoney(card.totals.total)}</Text>
                      <Text style={styles.statHint}>{t('customers.invoiceCount').replace('{count}', String(card.totals.invoice_count))}</Text>
                    </View>
                    <View style={styles.stat}>
                      <Text style={styles.statLabel}>{t('suppliers.toPayLabel')}</Text>
                      <Text style={[styles.statValue, card.totals.unpaid > 0 && { color: COLORS.warning }]}>{formatMoney(card.totals.unpaid)}</Text>
                      {card.totals.overdue > 0 && (
                        <Text style={[styles.statHint, { color: COLORS.danger }]}>
                          {t('suppliers.overdue').replace('{amount}', formatMoney(card.totals.overdue))}
                        </Text>
                      )}
                    </View>
                  </View>
                  {card.delivery_weekdays.length > 0 && (
                    <View style={styles.deliveryRow}>
                      <Ionicons name="car-outline" size={16} color={COLORS.info} />
                      <Text style={styles.deliveryText}>{t('suppliers.delivers').replace('{days}', weekdays(card.delivery_weekdays))}</Text>
                    </View>
                  )}

                  {/* What was ordered from it and still waits - from the
                      ordering plan, for whoever sees it. */}
                  {card.orders && (card.orders.waiting.length > 0 || card.orders.missing) && (
                    <View testID="supplier-orders">
                      <Text style={styles.sectionTitle}>
                        {card.orders.waiting.length > 0 ? t('suppliers.waiting') : t('suppliers.orders')}
                      </Text>
                      {card.orders.missing && (
                        <View style={styles.missingRow}>
                          <Ionicons name="alert-circle" size={16} color={COLORS.danger} />
                          <Text style={styles.missingText}>
                            {t('reorder.missing').replace('{day}', shortDay(card.orders.missing.date))
                              .replace('{items}', card.orders.missing.items.map(itemTitle).join(', '))}
                          </Text>
                        </View>
                      )}
                      {card.orders.waiting.map((entry) => (
                        <View key={entry.item_name} style={styles.waitingLine}>
                          <Text style={styles.waitingName} numberOfLines={2}>{itemTitle(entry.item_name)}</Text>
                          <Text style={styles.waitingMeta}>{orderedText(entry)}</Text>
                        </View>
                      ))}
                    </View>
                  )}

                  {card.open_invoices.length > 0 && (
                    <>
                      <Text style={styles.sectionTitle}>{t('suppliers.openInvoices')}</Text>
                      {card.open_invoices.map((invoice) => (
                        <TouchableOpacity key={invoice.id} style={styles.line} onPress={() => openInvoice(invoice.id)}>
                          <Text style={[styles.lineText, { flex: 1 }]} numberOfLines={1}>№ {invoice.invoice_number || '—'}</Text>
                          <Text style={[styles.lineText, invoice.overdue && { color: COLORS.danger }]}>
                            {formatMoney(invoice.left)}{invoice.due_date ? ` · ${t('suppliers.dueOn').replace('{date}', day(invoice.due_date))}` : ''}
                          </Text>
                          <Ionicons name="chevron-forward" size={14} color={COLORS.textMuted} />
                        </TouchableOpacity>
                      ))}
                    </>
                  )}

                  {card.items.length > 0 && (
                    <>
                      <Text style={styles.sectionTitle}>{t('suppliers.prices')}</Text>
                      {card.items.map((item) => (
                        <View key={`${item.item_name}|${item.unit || ''}`} style={styles.line}>
                          <Text style={[styles.lineText, { flex: 1 }]} numberOfLines={1}>{itemTitle(item.item_name)}</Text>
                          <Text style={styles.lineText}>{formatMoney(item.unit_price)}{item.unit ? ` / ${item.unit}` : ''}</Text>
                          {item.change_percent != null && item.change_percent !== 0 && (
                            <Text style={[styles.change, { color: item.change_percent > 0 ? COLORS.danger : COLORS.success }]}>
                              {item.change_percent > 0 ? '+' : ''}{item.change_percent.toFixed(1).replace('.', ',')}%
                            </Text>
                          )}
                        </View>
                      ))}
                    </>
                  )}

                  {card.recurring.length > 0 && (
                    <>
                      <Text style={styles.sectionTitle}>{t('suppliers.recurring')}</Text>
                      {card.recurring.map((item) => (
                        <TouchableOpacity key={item.id} style={styles.line} onPress={() => { setCard(null); router.push('/budget'); }}>
                          <Text style={[styles.lineText, { flex: 1 }]} numberOfLines={1}>{item.description}</Text>
                          <Text style={styles.lineText}>
                            {formatMoney(item.amount)} · {t('suppliers.onDay').replace('{day}', String(item.day_of_month))}
                          </Text>
                          <Ionicons name="chevron-forward" size={14} color={COLORS.textMuted} />
                        </TouchableOpacity>
                      ))}
                    </>
                  )}

                  <Text style={styles.sectionTitle}>{t('suppliers.lastInvoices')}</Text>
                  {card.recent_invoices.map((invoice) => (
                    <TouchableOpacity key={invoice.id} style={styles.line} onPress={() => openInvoice(invoice.id)}>
                      <Text style={[styles.lineText, { flex: 1 }]} numberOfLines={1}>
                        {invoice.document_type === 'credit_note' ? t('suppliers.creditNote') : '№'} {invoice.invoice_number || '—'}
                      </Text>
                      <Text style={styles.lineText}>{formatMoney(invoice.total_amount)} · {day(invoice.date)}</Text>
                      <Ionicons name="chevron-forward" size={14} color={COLORS.textMuted} />
                    </TouchableOpacity>
                  ))}

                  {hasPermission('view_statistics') && (
                    <TouchableOpacity style={styles.linkButton} onPress={() => { setCard(null); router.push('/stats?tab=suppliers'); }}>
                      <Ionicons name="stats-chart-outline" size={16} color={COLORS.primary} />
                      <Text style={styles.linkText}>{t('suppliers.toStats')}</Text>
                    </TouchableOpacity>
                  )}
                </ScrollView>
              )}
            </BottomSheet>

            <BottomSheet visible={formVisible} onClose={() => setFormVisible(false)}>
              <View style={styles.formSheet}>
                <ScrollView style={styles.sheet} contentContainerStyle={{ paddingBottom: 8 }} keyboardShouldPersistTaps="handled">
                  <Text style={styles.sheetTitle}>{card?.supplier.name}</Text>
                  <Text style={styles.formHint}>{t('suppliers.nameHint')}</Text>
                  {FIELDS.map((field) => (
                    <View key={field.key}>
                      <Text style={styles.inputLabel}>{t(field.label)}</Text>
                      <TextInput
                        style={[styles.input, field.key === 'notes' && { minHeight: 60 }]}
                        value={String(form[field.key] || '')}
                        onChangeText={(value) => setForm((prev) => ({ ...prev, [field.key]: value }))}
                        keyboardType={field.keyboard}
                        autoCapitalize={field.key === 'email' || field.key === 'iban' ? 'none' : 'sentences'}
                        multiline={field.key === 'notes'}
                        placeholderTextColor={COLORS.textMuted}
                      />
                    </View>
                  ))}
                </ScrollView>
                <View style={styles.formFooter}>
                  <TouchableOpacity style={styles.saveButton} onPress={save} disabled={saving}>
                    {saving ? <ActivityIndicator color="white" /> : <Text style={styles.saveButtonText}>{t('common.save')}</Text>}
                  </TouchableOpacity>
                  <TouchableOpacity style={styles.cancelButton} onPress={() => setFormVisible(false)}>
                    <Text style={styles.cancelButtonText}>{t('common.cancel')}</Text>
                  </TouchableOpacity>
                </View>
              </View>
            </BottomSheet>
          </SafeAreaView>
        </View>
      </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: { flex: 1 },
  overlay: { flex: 1, backgroundColor: withAlpha(COLORS.backgroundDeep, 0.88) },
  container: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 16, paddingVertical: 12 },
  headerButton: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' },
  title: { fontSize: 18, fontWeight: 'bold', color: 'white', flex: 1, textAlign: 'center' },
  searchBox: {
    flexDirection: 'row', alignItems: 'center', gap: 8, marginHorizontal: 16, marginBottom: 10,
    backgroundColor: COLORS.surface, borderRadius: 10, paddingHorizontal: 12, borderWidth: 1, borderColor: COLORS.border,
  },
  searchInput: { flex: 1, color: 'white', paddingVertical: 10, fontSize: 14 },
  content: { flex: 1, paddingHorizontal: 16 },
  emptyContainer: { alignItems: 'center', paddingVertical: 60, paddingHorizontal: 20 },
  emptyText: { color: COLORS.textMuted, fontSize: 14, marginTop: 12 },
  emptyHint: { color: COLORS.textMuted, fontSize: 12, marginTop: 6, textAlign: 'center', lineHeight: 17 },
  card: {
    flexDirection: 'row', alignItems: 'center', gap: 10, backgroundColor: COLORS.surface, borderRadius: 12, padding: 14, marginBottom: 8,
  },
  name: { color: 'white', fontSize: 15, fontWeight: '600' },
  meta: { color: COLORS.textMuted, fontSize: 12, marginTop: 3 },
  cardLoading: { position: 'absolute', top: '50%', alignSelf: 'center' },
  sheet: { padding: 20 },
  formSheet: { flexShrink: 1 },
  formFooter: { paddingHorizontal: 20, paddingBottom: 30 },
  formHint: { color: COLORS.textMuted, fontSize: 12, lineHeight: 17 },
  sheetHeader: { flexDirection: 'row', alignItems: 'center', gap: 16, marginBottom: 6 },
  sheetTitle: { flex: 1, fontSize: 18, fontWeight: 'bold', color: 'white', marginBottom: 6 },
  detail: { color: COLORS.textSecondary, fontSize: 13, marginTop: 3 },
  contactRow: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 5, alignSelf: 'flex-start' },
  contactText: { color: COLORS.primary, fontSize: 13, fontWeight: '600' },
  missingRow: {
    flexDirection: 'row', alignItems: 'flex-start', gap: 8, backgroundColor: COLORS.background,
    borderRadius: 10, paddingVertical: 8, paddingHorizontal: 10, marginBottom: 6,
  },
  missingText: { flex: 1, color: 'white', fontSize: 13, lineHeight: 18 },
  waitingLine: { paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  waitingName: { color: 'white', fontSize: 13, fontWeight: '600' },
  waitingMeta: { color: COLORS.info, fontSize: 12, marginTop: 2 },
  addDetails: { color: COLORS.primary, fontSize: 13, fontWeight: '600', marginTop: 6 },
  statsRow: { flexDirection: 'row', gap: 10, marginTop: 14, marginBottom: 6 },
  stat: { flex: 1, backgroundColor: COLORS.background, borderRadius: 10, padding: 12 },
  statLabel: { color: COLORS.textMuted, fontSize: 12 },
  statValue: { color: 'white', fontSize: 17, fontWeight: 'bold', marginTop: 4 },
  statHint: { color: COLORS.textMuted, fontSize: 12, marginTop: 2 },
  deliveryRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 8 },
  deliveryText: { color: COLORS.textSecondary, fontSize: 13, flex: 1 },
  sectionTitle: { color: 'white', fontSize: 14, fontWeight: '700', marginTop: 16, marginBottom: 6 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  lineText: { color: COLORS.textSecondary, fontSize: 13 },
  change: { fontSize: 12, fontWeight: '700' },
  linkButton: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 16 },
  linkText: { color: COLORS.primary, fontSize: 13, fontWeight: '600' },
  inputLabel: { fontSize: 13, color: COLORS.textSecondary, marginBottom: 6, marginTop: 10 },
  input: {
    backgroundColor: COLORS.surface, borderRadius: 10, padding: 12, color: 'white', fontSize: 14, borderWidth: 1, borderColor: COLORS.border,
  },
  saveButton: { backgroundColor: COLORS.primary, borderRadius: 10, paddingVertical: 14, alignItems: 'center', marginTop: 20 },
  saveButtonText: { color: 'white', fontWeight: 'bold', fontSize: 15 },
  cancelButton: { paddingVertical: 12, alignItems: 'center', marginTop: 6 },
  cancelButtonText: { color: COLORS.textSecondary, fontSize: 14 },
});
