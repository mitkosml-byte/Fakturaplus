import React, { useState, useEffect, useCallback } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TextInput,
  TouchableOpacity,
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  ImageBackground,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { Company } from '../src/types';
import { useTranslation } from '../src/i18n';
import { useAuth } from '../src/contexts/AuthContext';
import { AccessDenied, ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';
import { ModulesPicker } from '../src/components/ModulesPicker';
import { useModulesStore, useModules } from '../src/stores/modulesStore';
import { TeamMomentsSettings } from '../src/components/TeamMomentsSettings';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

// "ЕТ" (or the Latin "ET") as a word of the business's name.
const SOLE_TRADER = /(^|[^A-Za-z0-9_\u0400-\u04FF])(ЕТ|ET)(?![A-Za-z0-9_\u0400-\u04FF])/;

export default function CompanySettingsScreen() {
  const { t } = useTranslation();
  const { hasPermission } = useAuth();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [company, setCompany] = useState<Company | null>(null);
  const [hasOtherUsers, setHasOtherUsers] = useState(false);

  // Form fields
  const [name, setName] = useState('');
  const [eik, setEik] = useState('');
  const [vatNumber, setVatNumber] = useState('');
  const [mol, setMol] = useState('');
  const [address, setAddress] = useState('');
  const [city, setCity] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [bankName, setBankName] = useState('');
  const [bankIban, setBankIban] = useState('');
  // Registered for VAT: decides the VAT cards and the VAT on issued
  // invoices. null = not answered yet (a VAT number implies "yes").
  const [vatRegistered, setVatRegistered] = useState<boolean | null>(null);
  // The profit tax rate for the net margin on Home; '' = the law's.
  const [profitTax, setProfitTax] = useState('');
  const canEditModules = useModulesStore((state) => state.canEdit);
  const { uses } = useModules();

  const loadCompany = useCallback(async () => {
    try {
      const data = await api.getCompany();
      if (data) {
        setCompany(data);
        setName(data.name || '');
        setEik(data.eik || '');
        setVatNumber(data.vat_number || '');
        setMol(data.mol || '');
        setAddress(data.address || '');
        setCity(data.city || '');
        setPhone(data.phone || '');
        setEmail(data.email || '');
        setBankName(data.bank_name || '');
        setBankIban(data.bank_iban || '');
        setVatRegistered(typeof data.vat_registered === 'boolean' ? data.vat_registered : (data.vat_number ? true : null));
        setProfitTax(typeof data.profit_tax_percent === 'number' ? String(data.profit_tax_percent) : '');

        // The backend only blocks an EIK change once teammates have joined
        // (it would silently change their company's tax ID too). Mirror
        // that here instead of locking the field for every existing
        // company - otherwise a sole owner could never fix the
        // placeholder EIK the app auto-generates at signup.
        try {
          const users = await api.getCompanyUsers();
          setHasOtherUsers(users.length > 1);
        } catch (error) {
          setHasOtherUsers(false);
        }
      }
    } catch (error) {
      console.error('Error loading company:', error);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCompany();
  }, [loadCompany]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    await loadCompany();
    setRefreshing(false);
  }, [loadCompany]);

  const handleSave = async () => {
    if (!name.trim()) {
      Alert.alert(t('common.error'), t('company.enterNameError'));
      return;
    }
    if (!eik.trim()) {
      Alert.alert(t('common.error'), t('company.enterEikError'));
      return;
    }

    const taxText = profitTax.trim().replace(',', '.');
    const taxValue = taxText === '' ? null : Number(taxText);
    if (taxValue !== null && (!Number.isFinite(taxValue) || taxValue < 0 || taxValue > 50)) {
      Alert.alert(t('common.error'), t('company.profitTaxError'));
      return;
    }

    setSaving(true);
    try {
      const savedCompany = await api.createOrUpdateCompany({
        name: name.trim(),
        eik: eik.trim(),
        vat_number: vatNumber.trim() || undefined,
        mol: mol.trim() || undefined,
        address: address.trim() || undefined,
        city: city.trim() || undefined,
        phone: phone.trim() || undefined,
        email: email.trim() || undefined,
        bank_name: bankName.trim() || undefined,
        bank_iban: bankIban.trim() || undefined,
        ...(vatRegistered !== null ? { vat_registered: vatRegistered } : {}),
        // Emptied: back to the law's rate.
        ...(taxValue !== null
          ? { profit_tax_percent: taxValue }
          : typeof company?.profit_tax_percent === 'number' ? { profit_tax_percent: null } : {}),
      });
      setCompany(savedCompany);
      Haptics.success();
      Toast.success(t('company.saved'));
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSaving(false);
    }
  };

  // The law's rate when none is set (backend services/margins): a sole
  // trader's when the name says ЕТ, a company's otherwise.
  const soleTrader = SOLE_TRADER.test(name);
  const lawTax = soleTrader ? 15 : 10;

  if (loading) {
    return (
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.loadingContainer}>
            <ActivityIndicator size="large" color={COLORS.primary} />
          </SafeAreaView>
        </View>
      </ImageBackground>
    );
  }

  // Owner can always edit; anyone without a company yet needs access to
  // create/join one - same condition profile.tsx uses to show this link.
  if (!hasPermission('manage_company') && company) {
    return <AccessDenied />;
  }

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <KeyboardAvoidingView
            behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
            style={styles.keyboardView}
          >
            {/* Header */}
            <View style={styles.header}>
              <TouchableOpacity style={styles.backButton} onPress={() => router.back()}>
                <Ionicons name="arrow-back" size={24} color="white" />
              </TouchableOpacity>
              <Text style={styles.headerTitle}>{t('company.title')}</Text>
              <View style={styles.headerRight} />
            </View>

            <ScrollView 
              style={styles.scrollView} 
              showsVerticalScrollIndicator={false}
              refreshControl={
                <RefreshControl
                  refreshing={refreshing}
                  onRefresh={onRefresh}
                  colors={[COLORS.primary]}
                  tintColor={COLORS.primary}
                />
              }
            >
              {/* Info Card */}
              <View style={styles.infoCard}>
                <Ionicons name="business" size={24} color={COLORS.primary} />
                <Text style={styles.infoText}>
                  {t('company.infoText')}
                </Text>
              </View>

              {/* What the business uses ("Какво ползвам") - the owner's choice. */}
              {company && canEditModules && (
                <View style={styles.modulesSection}>
                  <Text style={styles.sectionTitle}>{t('modules.title')}</Text>
                  <Text style={styles.modulesHint}>{t('modules.hint')}</Text>
                  <ModulesPicker />
                </View>
              )}

              {/* Birthdays and holidays in the team - the owner's choice. */}
              {company && canEditModules && uses('team') && <TeamMomentsSettings />}

              {/* Join Existing Company via Invitation - always available, not
                  just for users without a company, since an accountant with
                  their own company can still accept invitations to client
                  companies (server-side validation enforces who actually
                  may accept which invitation) */}
              <TouchableOpacity
                style={styles.joinSection}
                onPress={() => router.push('/join-company')}
              >
                <View style={styles.joinToggle}>
                  <Ionicons name="people" size={20} color={COLORS.primary} />
                  <Text style={styles.joinToggleText}>
                    {t('company.joinExisting')}
                  </Text>
                  <Ionicons name="chevron-forward" size={20} color={COLORS.textMuted} />
                </View>
                <Text style={styles.joinHint}>
                  {t('company.joinHint')}
                </Text>
              </TouchableOpacity>

              {/* Company Form */}
              <View style={styles.formContainer}>
                <Text style={styles.sectionTitle}>
                  {company ? t('company.editCompany') : t('company.createNew')}
                </Text>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.name')} *</Text>
                  <TextInput
                    style={styles.input}
                    value={name}
                    onChangeText={setName}
                    placeholder="My Company EOOD"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.eik')} *</Text>
                  <TextInput
                    style={styles.input}
                    value={eik}
                    onChangeText={setEik}
                    placeholder="123456789"
                    placeholderTextColor={COLORS.textMuted}
                    keyboardType="number-pad"
                    editable={!company || !hasOtherUsers}
                  />
                  {company && hasOtherUsers && (
                    <Text style={styles.inputHint}>{t('company.eikCantChange')}</Text>
                  )}
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.vatNumber')}</Text>
                  <TextInput
                    style={styles.input}
                    value={vatNumber}
                    onChangeText={setVatNumber}
                    placeholder="BG123456789"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.vatRegistered')}</Text>
                  <View style={{ flexDirection: 'row', gap: 8 }}>
                    {([true, false] as const).map((value) => (
                      <TouchableOpacity
                        key={String(value)}
                        onPress={() => setVatRegistered(value)}
                        style={[
                          styles.vatChoice,
                          vatRegistered === value && { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
                        ]}
                        accessibilityRole="button"
                      >
                        <Text style={[styles.vatChoiceText, vatRegistered === value && { color: 'white' }]}>
                          {value ? t('common.yes') : t('common.no')}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                  <Text style={styles.inputHint}>
                    {vatRegistered === false ? t('company.vatNotRegisteredHint') : t('company.vatRegisteredHint')}
                  </Text>
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.profitTax')}</Text>
                  <TextInput
                    style={styles.input}
                    value={profitTax}
                    onChangeText={setProfitTax}
                    placeholder={String(lawTax)}
                    placeholderTextColor={COLORS.textMuted}
                    keyboardType="decimal-pad"
                  />
                  <Text style={styles.inputHint}>
                    {t('company.profitTaxHint')
                      .replace('{rate}', String(lawTax))
                      .replace('{form}', soleTrader ? t('company.profitTaxSoleTrader') : t('company.profitTaxCompany'))}
                  </Text>
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.mol')}</Text>
                  <TextInput
                    style={styles.input}
                    value={mol}
                    onChangeText={setMol}
                    placeholder="John Doe"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>

                <View style={styles.row}>
                  <View style={[styles.inputGroup, { flex: 2 }]}>
                    <Text style={styles.inputLabel}>{t('company.address')}</Text>
                    <TextInput
                      style={styles.input}
                      value={address}
                      onChangeText={setAddress}
                      placeholder="Example St. 1"
                      placeholderTextColor={COLORS.textMuted}
                    />
                  </View>
                  <View style={[styles.inputGroup, { flex: 1 }]}>
                    <Text style={styles.inputLabel}>{t('company.city')}</Text>
                    <TextInput
                      style={styles.input}
                      value={city}
                      onChangeText={setCity}
                      placeholder="Sofia"
                      placeholderTextColor={COLORS.textMuted}
                    />
                  </View>
                </View>

                <View style={styles.row}>
                  <View style={[styles.inputGroup, { flex: 1 }]}>
                    <Text style={styles.inputLabel}>{t('company.phone')}</Text>
                    <TextInput
                      style={styles.input}
                      value={phone}
                      onChangeText={setPhone}
                      placeholder="+359 888 123456"
                      placeholderTextColor={COLORS.textMuted}
                      keyboardType="phone-pad"
                    />
                  </View>
                  <View style={[styles.inputGroup, { flex: 1 }]}>
                    <Text style={styles.inputLabel}>{t('company.email')}</Text>
                    <TextInput
                      style={styles.input}
                      value={email}
                      onChangeText={setEmail}
                      placeholder="office@company.com"
                      placeholderTextColor={COLORS.textMuted}
                      keyboardType="email-address"
                      autoCapitalize="none"
                    />
                  </View>
                </View>

                <Text style={styles.sectionSubtitle}>{t('company.bankDetails')}</Text>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.bankName')}</Text>
                  <TextInput
                    style={styles.input}
                    value={bankName}
                    onChangeText={setBankName}
                    placeholder="Bank name"
                    placeholderTextColor={COLORS.textMuted}
                  />
                </View>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>{t('company.iban')}</Text>
                  <TextInput
                    style={styles.input}
                    value={bankIban}
                    onChangeText={setBankIban}
                    placeholder="BG12XXXX00001234567890"
                    placeholderTextColor={COLORS.textMuted}
                    autoCapitalize="characters"
                  />
                </View>

                <TouchableOpacity
                  style={[styles.saveButton, saving && styles.buttonDisabled]}
                  onPress={handleSave}
                  disabled={saving}
                >
                  {saving ? (
                    <ActivityIndicator color="white" />
                  ) : (
                    <>
                      <Ionicons name="checkmark-circle" size={24} color="white" />
                      <Text style={styles.saveButtonText}>{t('common.save')}</Text>
                    </>
                  )}
                </TouchableOpacity>
              </View>
            </ScrollView>
          </KeyboardAvoidingView>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  modulesSection: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 16,
    marginBottom: 20,
  },
  modulesHint: { fontSize: 13, color: COLORS.textSecondary, lineHeight: 18, marginBottom: 8 },
  vatChoice: {
    flex: 1,
    paddingVertical: 10,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: COLORS.border,
    alignItems: 'center',
  },
  vatChoiceText: { color: COLORS.textSecondary, fontWeight: '600' },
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
  keyboardView: {
    flex: 1,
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
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    borderRadius: 12,
    padding: 16,
    marginBottom: 20,
    gap: 12,
    alignItems: 'flex-start',
    borderWidth: 1,
    borderColor: withAlpha(COLORS.primary, 0.3),
  },
  infoText: {
    flex: 1,
    fontSize: 14,
    color: COLORS.textSubtle,
    lineHeight: 20,
  },
  joinSection: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    marginBottom: 20,
    padding: 16,
  },
  joinToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  joinToggleText: {
    flex: 1,
    fontSize: 15,
    color: 'white',
    fontWeight: '500',
  },
  joinHint: {
    fontSize: 13,
    color: COLORS.textSecondary,
    marginTop: 8,
  },
  formContainer: {
    backgroundColor: COLORS.surface,
    borderRadius: 16,
    padding: 20,
    marginBottom: 32,
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: 'white',
    marginBottom: 20,
  },
  sectionSubtitle: {
    fontSize: 15,
    fontWeight: '600',
    color: COLORS.textSecondary,
    marginTop: 16,
    marginBottom: 12,
  },
  inputGroup: {
    marginBottom: 16,
  },
  inputLabel: {
    fontSize: 14,
    color: COLORS.textSecondary,
    marginBottom: 8,
  },
  input: {
    backgroundColor: COLORS.background,
    borderRadius: 12,
    padding: 16,
    color: 'white',
    fontSize: 16,
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  inputHint: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginTop: 6,
  },
  row: {
    flexDirection: 'row',
    gap: 12,
  },
  saveButton: {
    flexDirection: 'row',
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    padding: 16,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    marginTop: 12,
  },
  buttonDisabled: {
    opacity: 0.6,
  },
  saveButtonText: {
    color: 'white',
    fontSize: 16,
    fontWeight: '600',
  },
});
