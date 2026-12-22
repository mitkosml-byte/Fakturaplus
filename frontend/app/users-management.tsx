import React, { useState, useEffect, useCallback } from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  TextInput,
  Modal,
  ImageBackground,
  Platform,
  Switch,
} from 'react-native';
import { RefreshControl } from '../src/components/RefreshControl';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router, useLocalSearchParams } from 'expo-router';
import { Alert } from '../src/utils/alert';
import { Toast } from '../src/utils/toast';
import { Haptics } from '../src/utils/haptics';
import { api } from '../src/services/api';
import { User, Invitation, OwnerAction, Employee, HourlyBasis, PayrollAgreementType } from '../src/types';
import { parseAmount } from '../src/utils/money';
import { hasPay, payLine } from '../src/utils/pay';
import { useAuth } from '../src/contexts/AuthContext';
import { useTranslation, useLanguageStore } from '../src/i18n';
import * as Clipboard from 'expo-clipboard';
import { shareOrCopy } from '../src/utils/share';
import { getRoleName as sharedGetRoleName, getRoleColor } from '../src/utils/roles';
import { ROLE_DEFAULT_PERMISSIONS, ConfigurableRole } from '../src/utils/permissions';

// The role pickers below offer "owner" alongside the three configurable
// roles, but an owner's permission set is always the full fixed set (see
// ROLE_PERMISSIONS in backend/server.py) - never checklist-configurable -
// so it's handled as a distinct branch wherever ConfigurableRole drives UI.
type PickableRole = ConfigurableRole | 'owner';
import { PermissionsChecklist, ScreenEnter, BottomSheet, RoleBadge, PressableScale, Avatar } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

// Екип: the one list of the people who work here (server: services/people)
// - with their access to the app and their pay, both things a person has,
// not lists of their own. A person is added here only; every other screen
// (leave, schedule, pay run, payroll) picks from this list.
export default function UsersManagementScreen() {
  const { t } = useTranslation();
  const { language } = useLanguageStore();
  const { user: currentUser, refreshUser, hasPermission } = useAuth();
  const isOwner = currentUser?.role === 'owner';
  // Who sees the team, who adds a person to it, who sets pay; access to the
  // app (invitations, roles) stays with the owner.
  const canSee = isOwner || hasPermission('manage_users') || hasPermission('manage_payroll') || hasPermission('manage_budget');
  const canAdd = isOwner || hasPermission('manage_users') || hasPermission('manage_payroll');
  const canPay = hasPermission('manage_payroll');
  const canLink = hasPermission('manage_users');

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [people, setPeople] = useState<Employee[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [ownerActions, setOwnerActions] = useState<OwnerAction[]>([]);

  // The add form: a new person (access and pay optional), access for a
  // person already here, or an accountant from outside. Opens on arrival
  // from elsewhere: ?add=1 (payroll), ?invite=1 (messages: with access).
  const params = useLocalSearchParams<{ invite?: string; add?: string }>();
  const [showInviteModal, setShowInviteModal] = useState(params.invite === '1' || params.add === '1');
  const [addMode, setAddMode] = useState<'person' | 'access' | 'accountant'>('person');
  const [accessFor, setAccessFor] = useState<Employee | null>(null);
  const [addName, setAddName] = useState('');
  const [addPosition, setAddPosition] = useState('');
  const [addWithAccess, setAddWithAccess] = useState(params.invite === '1' && isOwner);
  const [addWithPay, setAddWithPay] = useState(false);
  const [addAgreement, setAddAgreement] = useState<PayrollAgreementType>('gross');
  // The monthly salary - or, by the hour, the rate.
  const [addSalary, setAddSalary] = useState('');
  const [addHourlyBasis, setAddHourlyBasis] = useState<HourlyBasis>('gross');
  // A person opened: their name, position, birthday, access and pay.
  const [openPerson, setOpenPerson] = useState<Employee | null>(null);
  const [personName, setPersonName] = useState('');
  const [personPosition, setPersonPosition] = useState('');
  const [personBirthday, setPersonBirthday] = useState('');
  const [savingPerson, setSavingPerson] = useState(false);
  const [inviteEmail, setInviteEmail] = useState('');
  const [invitePhone, setInvitePhone] = useState('');
  const [inviteRole, setInviteRole] = useState<PickableRole>('staff');
  const [invitePermissions, setInvitePermissions] = useState<string[]>(ROLE_DEFAULT_PERMISSIONS.staff);
  const [inviting, setInviting] = useState(false);

  // Invitation code modal
  const [showCodeModal, setShowCodeModal] = useState(false);
  const [invitationCode, setInvitationCode] = useState('');
  const [invitationLink, setInvitationLink] = useState('');
  const [companyName, setCompanyName] = useState('');
  // The owner's choice: each person sees their own pay in „Моите пари“.
  const [payVisible, setPayVisible] = useState(false);

  const loadData = useCallback(async () => {
    try {
      // Access to the app is the owner's to see and change.
      const [peopleData, usersData, invitationsData, ownerActionsData, company] = await Promise.all([
        api.getEmployees(true).catch(() => [] as Employee[]),
        isOwner ? api.getCompanyUsers() : Promise.resolve([] as User[]),
        isOwner ? api.getInvitations() : Promise.resolve([] as Invitation[]),
        isOwner ? api.getOwnerActions() : Promise.resolve([] as OwnerAction[]),
        // Its name goes in the invitation's message.
        isOwner ? api.getCompany().catch(() => null) : Promise.resolve(null),
      ]);
      if (company?.name) setCompanyName(company.name);
      setPayVisible(!!company?.my_money_pay_visible);
      setPeople(peopleData);
      setUsers(usersData);
      setInvitations(invitationsData);
      setOwnerActions(ownerActionsData);
    } catch (error) {
      console.error('Error loading data:', error);
    } finally {
      setLoading(false);
    }
  }, [isOwner]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    await loadData();
    setRefreshing(false);
  }, [loadData]);

  // Switching role resets the checklist to that role's defaults - fine-tuning
  // is meant to start from a sensible baseline each time, not carry over
  // ticks that may not even apply to the newly-picked role. "owner" has no
  // checklist at all - the role always carries the full fixed permission set.
  const handleSelectInviteRole = (role: PickableRole) => {
    setInviteRole(role);
    setInvitePermissions(role === 'owner' ? [] : ROLE_DEFAULT_PERMISSIONS[role]);
  };

  const toggleInvitePermission = (permission: string) => {
    setInvitePermissions(prev =>
      prev.includes(permission) ? prev.filter(p => p !== permission) : [...prev, permission]
    );
  };

  // A person who cannot get into their account any more: a new one for
  // them - the old leaves the company, the person and history stay.
  const [newAccountFor, setNewAccountFor] = useState<Employee | null>(null);
  const [newAccountEmail, setNewAccountEmail] = useState('');
  const [newAccountBusy, setNewAccountBusy] = useState(false);

  const giveNewAccount = async () => {
    if (!newAccountFor) return;
    const email = newAccountEmail.trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      Alert.alert(t('common.error'), t('team.newAccountEmailError'));
      return;
    }
    setNewAccountBusy(true);
    try {
      const result = await api.giveNewAccount(newAccountFor.id, email);
      setNewAccountFor(null);
      setInvitationCode(result.invitation.code);
      setInvitationLink(result.invitation.link);
      setCompanyName(result.invitation.company_name);
      setShowCodeModal(true);
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setNewAccountBusy(false);
    }
  };

  // The add form, opened for one of its three uses.
  const openAdd = (mode: 'person' | 'access' | 'accountant', person: Employee | null = null) => {
    setAddMode(mode);
    setAccessFor(person);
    setAddName('');
    setAddPosition('');
    setAddWithAccess(mode !== 'person');
    setAddWithPay(false);
    setAddAgreement('gross');
    setAddSalary('');
    setAddHourlyBasis('gross');
    setInviteEmail('');
    setInvitePhone('');
    handleSelectInviteRole(mode === 'accountant' ? 'accountant' : 'staff');
    setOpenPerson(null);
    setShowInviteModal(true);
  };

  const resetAddForm = () => {
    setInviteEmail('');
    setInvitePhone('');
    setInviteRole('staff');
    setInvitePermissions(ROLE_DEFAULT_PERMISSIONS.staff);
    setAddName('');
    setAddPosition('');
    setAddSalary('');
    setAccessFor(null);
  };

  // A person added once, here: the person first (with their pay, when
  // given), then the invitation for them - the account becomes theirs.
  // An accountant from outside gets access only, not a place in the team.
  const handleInvite = async () => {
    const withAccess = addMode !== 'person' || addWithAccess;
    if (addMode === 'person' && !addName.trim()) {
      Alert.alert(t('common.error'), t('team.enterName'));
      return;
    }
    if (withAccess && !inviteEmail && !invitePhone) {
      Alert.alert(t('common.error'), t('users.enterEmailOrPhone'));
      return;
    }
    if (addMode === 'person' && addWithPay && !(parseAmount(addSalary) > 0)) {
      Alert.alert(t('common.error'), t('msg.fillRequired'));
      return;
    }

    setInviting(true);
    try {
      let personId: string | undefined = accessFor?.id;
      if (addMode === 'person') {
        const person = await api.createEmployee({
          name: addName.trim(),
          position: addPosition.trim() || undefined,
          ...(addWithPay
            ? addAgreement === 'hourly'
              ? { agreement_type: addAgreement, hourly_rate: parseAmount(addSalary), hourly_basis: addHourlyBasis }
              : { base_salary: parseAmount(addSalary), agreement_type: addAgreement }
            : {}),
        });
        personId = person.id;
      }
      if (withAccess) {
        const result = await api.createInvitation({
          email: inviteEmail || undefined,
          phone: invitePhone || undefined,
          role: inviteRole,
          // Owner always carries the full fixed permission set server-side -
          // omitting the field (not sending []) is what tells resolve_permissions
          // to use that default instead of intersecting against an empty ceiling.
          permissions: inviteRole === 'owner' ? undefined : invitePermissions,
          employee_id: addMode === 'accountant' ? undefined : personId,
        });
        setInvitationCode(result.invitation.code);
        setInvitationLink(result.invitation.link);
        setCompanyName(result.invitation.company_name);
        setShowCodeModal(true);
      } else {
        Toast.success(t('team.added').replace('{name}', addName.trim()));
        Haptics.success();
      }
      setShowInviteModal(false);
      resetAddForm();
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setInviting(false);
    }
  };

  // A person opened, to correct their name and position (and the birthday
  // of one without an account), give them access or see their pay.
  const showPerson = (person: Employee) => {
    setOpenPerson(person);
    setPersonName(person.name);
    setPersonPosition(person.position || '');
    const day = person.birthday ? person.birthday.split('-') : null;
    setPersonBirthday(day && day.length === 2 ? `${day[1]}.${day[0]}` : '');
  };

  const savePerson = async () => {
    if (!openPerson) return;
    if (!personName.trim()) {
      Alert.alert(t('common.error'), t('team.enterName'));
      return;
    }
    let birthday: string | null | undefined;
    if (!openPerson.has_account) {
      const match = personBirthday.trim().match(/^(\d{1,2})[.\/-](\d{1,2})$/);
      if (personBirthday.trim() && !match) {
        Alert.alert(t('common.error'), t('team.birthdayFormat'));
        return;
      }
      birthday = match ? `${match[2].padStart(2, '0')}-${match[1].padStart(2, '0')}` : undefined;
    }
    setSavingPerson(true);
    try {
      await api.updateEmployee(openPerson.id, {
        name: personName.trim(),
        position: personPosition.trim(),
        ...(birthday ? { birthday } : {}),
      });
      setOpenPerson(null);
      await loadData();
      Toast.success(t('team.saved'));
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSavingPerson(false);
    }
  };

  // A card and an account that are the same person under two names
  // ("Мария" in payroll, "Мария Примерова" signing in): made one.
  const joinAccount = (card: Employee, account: Employee) => {
    const userId = account.key || account.linked_user_id;
    if (!userId) return;
    Alert.alert(
      t('team.sameAs'),
      t('team.sameAsConfirm').replace('{card}', card.name).replace('{account}', account.name),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('team.sameAsJoin'),
          onPress: async () => {
            try {
              await api.joinEmployeeAccount(card.id, userId);
              setOpenPerson(null);
              await loadData();
              Toast.success(t('team.sameAsDone'));
              Haptics.success();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            }
          },
        },
      ],
    );
  };

  // One without an account who no longer works here: out of every list,
  // their history kept.
  // The account of a person of the team, when the owner manages it here:
  // its role and rights are changed, and it can be taken out.
  const accountOf = (person: Employee): User | undefined =>
    isOwner && person.has_account && person.key !== currentUser?.user_id
      ? users.find((u) => u.user_id === person.key)
      : undefined;

  // Who may take this person out of the team: the owner anyone but
  // themselves; who manages the team, a person without an account.
  const canRemove = (person: Employee) => (person.has_account ? !!accountOf(person) : canAdd);

  // Out of the team in one step: access ends (when they have an account)
  // and the person is marked as gone - their shifts, leave and pay stay in
  // the history. A co-owner goes only with the other owners' approval.
  const removeFromTeam = (person: Employee) => {
    const account = accountOf(person);
    if (account?.role === 'owner') {
      handleRemoveUser(account);
      return;
    }
    Alert.alert(
      t('team.removeFromTeam'),
      t(account ? 'team.removeConfirmAccount' : 'team.removeConfirmPerson').replace('{name}', person.name),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('team.removeFromTeam'),
          style: 'destructive',
          onPress: async () => {
            try {
              if (account) await api.removeUserFromCompany(account.user_id);
              await api.updateEmployee(person.id, { active: false });
              setOpenPerson(null);
              Toast.success(t('team.removed').replace('{name}', person.name));
              Haptics.notify();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            } finally {
              await loadData();
            }
          },
        },
      ],
    );
  };

  // The invitation goes as a link: it opens the sign-up with the code in
  // it (or the sign-in, for an email that has an account) - nothing to type.
  const inviteMessage = (link: string, code: string) => t('users.shareInviteMessage')
    .replace('{company}', companyName)
    .replace('{link}', link)
    .replace('{code}', code);

  const sendInvitation = async (link: string, code: string) => {
    if (await shareOrCopy(inviteMessage(link, code)) === 'copied') Toast.success(t('users.messageCopied'));
  };

  const copyLink = async (link: string) => {
    await Clipboard.setStringAsync(link);
    Toast.success(t('users.linkCopied'));
  };

  const handleCancelInvitation = async (invitationId: string) => {
    Alert.alert(
      t('users.cancelInvitationTitle'),
      t('common.areYouSure'),
      [
        { text: t('common.no'), style: 'cancel' },
        {
          text: t('common.yes'),
          style: 'destructive',
          onPress: async () => {
            try {
              await api.cancelInvitation(invitationId);
              await loadData();
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            }
          },
        },
      ]
    );
  };

  // Edit access modal (role + permissions checklist) for an existing member
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [editRole, setEditRole] = useState<PickableRole>('staff');
  const [editPermissions, setEditPermissions] = useState<string[]>([]);
  const [savingAccess, setSavingAccess] = useState(false);

  const openEditAccess = (user: User) => {
    const role = user.role as PickableRole;
    setEditingUser(user);
    setEditRole(role);
    setEditPermissions(
      role === 'owner' ? [] : (user.permissions && user.permissions.length > 0 ? user.permissions : ROLE_DEFAULT_PERMISSIONS[role])
    );
  };

  // Same as at invite time - switching role starts the checklist over at
  // that role's defaults, since a permission ticked for the old role may
  // not even be offered for the new one. "owner" has no checklist.
  const handleSelectEditRole = (role: PickableRole) => {
    setEditRole(role);
    setEditPermissions(role === 'owner' ? [] : ROLE_DEFAULT_PERMISSIONS[role]);
  };

  const toggleEditPermission = (permission: string) => {
    setEditPermissions(prev =>
      prev.includes(permission) ? prev.filter(p => p !== permission) : [...prev, permission]
    );
  };

  const handleSaveAccess = async () => {
    if (!editingUser) return;
    setSavingAccess(true);
    try {
      const result = await api.updateUserRole(
        editingUser.user_id,
        editRole,
        editRole === 'owner' ? undefined : editPermissions
      );
      await loadData();
      setEditingUser(null);
      if (result.status === 'pending_approval') {
        Alert.alert(t('users.approvalRequired'), result.message);
      } else {
        Toast.success(t('users.accessUpdated'));
        Haptics.notify();
      }
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    } finally {
      setSavingAccess(false);
    }
  };

  // An outside accountant simply leaves; a co-owner goes with the other
  // owners' approval (a person of the team goes by removeFromTeam).
  const handleRemoveUser = async (user: User) => {
    const isOwnerTarget = user.role === 'owner';
    Alert.alert(
      t('users.removeTitle'),
      isOwnerTarget
        ? t('users.removeOwnerWarning').replace('{name}', user.name)
        : t('users.removeConfirmNamed').replace('{name}', user.name),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: isOwnerTarget ? t('users.sendRequest') : t('users.remove'),
          style: 'destructive',
          onPress: async () => {
            try {
              const result = await api.removeUserFromCompany(user.user_id);
              await loadData();
              if (result.status === 'pending_approval') {
                Alert.alert(t('users.approvalRequired'), result.message);
              }
            } catch (error: any) {
              Alert.alert(t('common.error'), error.message);
            }
          },
        },
      ]
    );
  };

  const handleApproveOwnerAction = async (action: OwnerAction) => {
    try {
      const result = await api.approveOwnerAction(action.id);
      await loadData();
      if (result.status === 'executed') {
        Alert.alert(t('users.executed'), t('users.executedMessage'));
      }
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    }
  };

  const handleRejectOwnerAction = async (action: OwnerAction) => {
    try {
      await api.rejectOwnerAction(action.id);
      await loadData();
    } catch (error: any) {
      Alert.alert(t('common.error'), error.message);
    }
  };

  const getRoleName = (role: string) => sharedGetRoleName(role, language);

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

  // The team is seen by who works with people (access, pay, schedule).
  if (!canSee) {
    return (
      <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
        <View style={styles.overlay}>
          <AmbientGlow />
          <SafeAreaView style={styles.container}>
            <View style={styles.header}>
              <TouchableOpacity style={styles.backButton} onPress={() => router.back()}>
                <Ionicons name="arrow-back" size={24} color="white" />
              </TouchableOpacity>
              <Text style={styles.headerTitle}>
                {t('team.people')}
              </Text>
              <View style={styles.headerRight} />
            </View>
            <View style={styles.noAccessContainer}>
              <Ionicons name="lock-closed" size={64} color={COLORS.danger} />
              <Text style={styles.noAccessText}>
                {t('team.noAccess')}
              </Text>
            </View>
          </SafeAreaView>
        </View>
      </ImageBackground>
    );
  }

  const pendingInvitations = invitations.filter(i => i.status === 'pending');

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
            <Text style={styles.headerTitle}>
              {t('team.people')}
            </Text>
            {canAdd ? (
              <TouchableOpacity style={styles.addButton} onPress={() => openAdd('person')} accessibilityLabel={t('team.addPerson')}>
                <Ionicons name="person-add" size={24} color={COLORS.primary} />
              </TouchableOpacity>
            ) : (
              <View style={styles.headerRight} />
            )}
          </View>

          <ScrollView
            style={styles.scrollView}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={onRefresh}
                colors={[COLORS.primary]}
                tintColor={COLORS.primary}
              />
            }
          >
            {/* The people of the team: each once, with their access and pay. */}
            <View style={styles.section}>
              <Text style={styles.sectionHint}>{t('team.peopleHint')}</Text>

              {people.map((person) => (
                <TouchableOpacity key={person.id} style={styles.userCard} onPress={() => showPerson(person)} activeOpacity={0.85}>
                  <View style={styles.userInfo}>
                    <View style={styles.avatarContainer}>
                      <Avatar uri={person.picture} name={person.name} size={40} />
                    </View>
                    <View style={styles.userDetails}>
                      <Text style={styles.userName}>{person.name}</Text>
                      <Text style={styles.userEmail} numberOfLines={1}>
                        {[person.position, person.email].filter(Boolean).join(' · ') || (person.has_account ? '' : t('team.noAccountLine'))}
                      </Text>
                      {canPay && (
                        <Text style={styles.personPay}>
                          {hasPay(person) ? payLine(person, t) : t('team.noSalary')}
                        </Text>
                      )}
                    </View>
                  </View>
                  <View style={styles.userActions}>
                    {person.has_account && person.role ? (
                      <RoleBadge
                        label={getRoleName(person.role)}
                        color={getRoleColor(person.role)}
                        style={[styles.roleBadge, { backgroundColor: getRoleColor(person.role) + '20' }]}
                        textStyle={[styles.roleText, { color: getRoleColor(person.role) }]}
                      />
                    ) : (
                      <View style={[styles.roleBadge, { backgroundColor: withAlpha(person.invited ? COLORS.warning : COLORS.textMuted, 0.15) }]}>
                        <Text style={[styles.roleText, { color: person.invited ? COLORS.warning : COLORS.textMuted }]}>
                          {person.invited ? t('team.invited') : t('team.noAccount')}
                        </Text>
                      </View>
                    )}
                    {accountOf(person) || canRemove(person) ? (
                      <View style={styles.actionButtons}>
                        {accountOf(person) && (
                          <TouchableOpacity
                            style={styles.actionButton}
                            onPress={() => openEditAccess(accountOf(person) as User)}
                            accessibilityRole="button"
                            accessibilityLabel={`${t('users.editAccess')}: ${person.name}`}
                          >
                            <Ionicons name="create" size={18} color={COLORS.primary} />
                          </TouchableOpacity>
                        )}
                        {canRemove(person) && (
                          <TouchableOpacity
                            style={styles.actionButton}
                            onPress={() => removeFromTeam(person)}
                            accessibilityRole="button"
                            accessibilityLabel={`${t('team.removeFromTeam')}: ${person.name}`}
                          >
                            <Ionicons name="person-remove" size={18} color={COLORS.danger} />
                          </TouchableOpacity>
                        )}
                      </View>
                    ) : (
                      <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
                    )}
                  </View>
                </TouchableOpacity>
              ))}
            </View>

            {/* An accountant from outside: access, not a place in the team. */}
            {isOwner && (
              <View style={styles.section}>
                <Text style={styles.sectionTitle}>{t('team.outside')}</Text>
                {users.filter((u) => u.role === 'accountant').map((user) => (
                  <View key={user.user_id} style={styles.userCard}>
                    <View style={styles.userInfo}>
                      <View style={styles.avatarContainer}>
                        <Avatar uri={user.picture} name={user.name} size={40} />
                      </View>
                      <View style={styles.userDetails}>
                        <Text style={styles.userName}>{user.name}</Text>
                        <Text style={styles.userEmail}>{user.email}</Text>
                      </View>
                    </View>
                    <View style={styles.userActions}>
                      <RoleBadge
                        label={getRoleName(user.role)}
                        color={getRoleColor(user.role)}
                        style={[styles.roleBadge, { backgroundColor: getRoleColor(user.role) + '20' }]}
                        textStyle={[styles.roleText, { color: getRoleColor(user.role) }]}
                      />
                      <View style={styles.actionButtons}>
                        <TouchableOpacity style={styles.actionButton} onPress={() => openEditAccess(user)}>
                          <Ionicons name="create" size={18} color={COLORS.primary} />
                        </TouchableOpacity>
                        <TouchableOpacity style={styles.actionButton} onPress={() => handleRemoveUser(user)}>
                          <Ionicons name="person-remove" size={18} color={COLORS.danger} />
                        </TouchableOpacity>
                      </View>
                    </View>
                  </View>
                ))}
                <TouchableOpacity style={styles.outsideButton} onPress={() => openAdd('accountant')} accessibilityRole="button">
                  <Ionicons name="briefcase-outline" size={16} color={COLORS.primary} />
                  <Text style={styles.outsideButtonText}>{t('team.inviteAccountant')}</Text>
                </TouchableOpacity>
              </View>
            )}

            {/* „Моите пари“: whether each person sees their own pay there. */}
            {isOwner && (
              <View style={styles.section}>
                <Text style={styles.sectionTitle}>{t('myMoney.title')}</Text>
                <View style={styles.payVisibleRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.userName}>{t('myMoney.payVisibleTitle')}</Text>
                    <Text style={styles.userEmail}>{t('myMoney.payVisibleHint')}</Text>
                  </View>
                  <Switch
                    value={payVisible}
                    onValueChange={async (value) => {
                      setPayVisible(value);
                      try {
                        await api.setMyMoneyPayVisible(value);
                      } catch (error) {
                        setPayVisible(!value);
                        Alert.alert(t('common.error'), (error as Error).message);
                      }
                    }}
                    accessibilityLabel={t('myMoney.payVisibleTitle')}
                  />
                </View>
              </View>
            )}

            {/* Pending owner removal/demotion requests - visible to every
                owner, including the target, per the transparency-as-a-
                safeguard design (see request_owner_status_change). */}
            {ownerActions.length > 0 && (
              <View style={styles.section}>
                <Text style={styles.sectionTitle}>
                  {t('users.pendingOwnerActions')} ({ownerActions.length})
                </Text>
                {ownerActions.map((action) => {
                  const canDecide = !!currentUser && action.required_approver_ids.includes(currentUser.user_id);
                  const canReject = canDecide || currentUser?.user_id === action.target_user_id || currentUser?.user_id === action.requested_by;
                  const alreadyApproved = !!currentUser && action.approved_by.includes(currentUser.user_id);
                  const actionLabel = action.action === 'remove' ? t('users.ownerActionRemove') : getRoleName(action.action);
                  return (
                    <View key={action.id} style={styles.ownerActionCard}>
                      <Text style={styles.ownerActionText}>
                        {t('users.ownerActionSummary')
                          .replace('{requester}', action.requested_by_name)
                          .replace('{target}', action.target_name)
                          .replace('{action}', actionLabel)}
                      </Text>
                      <Text style={styles.ownerActionProgress}>
                        {t('users.ownerActionApprovals')}: {action.approved_by.length} / {action.required_approver_ids.length + 1}
                      </Text>
                      <View style={styles.ownerActionButtons}>
                        {canDecide && !alreadyApproved && (
                          <TouchableOpacity style={styles.ownerActionApprove} onPress={() => handleApproveOwnerAction(action)}>
                            <Text style={styles.ownerActionApproveText}>{t('users.approve')}</Text>
                          </TouchableOpacity>
                        )}
                        {canReject && (
                          <TouchableOpacity style={styles.ownerActionReject} onPress={() => handleRejectOwnerAction(action)}>
                            <Text style={styles.ownerActionRejectText}>{t('users.reject')}</Text>
                          </TouchableOpacity>
                        )}
                      </View>
                    </View>
                  );
                })}
              </View>
            )}

            {/* Pending Invitations */}
            {pendingInvitations.length > 0 && (
              <View style={styles.section}>
                <Text style={styles.sectionTitle}>
                  {t('users.pendingInvitations')} ({pendingInvitations.length})
                </Text>
                
                {pendingInvitations.map((invitation) => (
                  <View key={invitation.id} style={styles.invitationCard}>
                    <View style={styles.invitationInfo}>
                      <Ionicons name="mail" size={20} color={COLORS.warning} />
                      <View style={styles.invitationDetails}>
                        <Text style={styles.invitationContact}>
                          {invitation.email || invitation.phone}
                        </Text>
                        <Text style={styles.invitationCode}>
                          {t('users.code')}: {invitation.code}
                        </Text>
                      </View>
                    </View>
                    <View style={styles.invitationActions}>
                      <View style={[styles.roleBadge, { backgroundColor: getRoleColor(invitation.role) + '20' }]}>
                        <Text style={[styles.roleText, { color: getRoleColor(invitation.role) }]}>
                          {getRoleName(invitation.role)}
                        </Text>
                      </View>
                      {invitation.link && (
                        <TouchableOpacity
                          style={styles.cancelButton}
                          onPress={() => sendInvitation(invitation.link || '', invitation.code)}
                          accessibilityLabel={t('users.sendLink')}
                        >
                          <Ionicons name="share-social" size={22} color={COLORS.primary} />
                        </TouchableOpacity>
                      )}
                      <TouchableOpacity
                        style={styles.cancelButton}
                        onPress={() => handleCancelInvitation(invitation.id)}
                      >
                        <Ionicons name="close-circle" size={24} color={COLORS.danger} />
                      </TouchableOpacity>
                    </View>
                  </View>
                ))}
              </View>
            )}

            <View style={{ height: 40 }} />
          </ScrollView>

          {/* The add form: a new person (access and pay optional), access for
              a person already here, or an accountant from outside. */}
          <BottomSheet visible={showInviteModal} onClose={() => setShowInviteModal(false)}>
              <View style={[styles.modalContent, styles.modalContentScrollable]}>
                <View style={styles.modalHeader}>
                  <Text style={styles.modalTitle}>
                    {addMode === 'access' && accessFor
                      ? t('team.accessFor').replace('{name}', accessFor.name)
                      : addMode === 'accountant' ? t('team.inviteAccountant') : t('team.addPerson')}
                  </Text>
                  <TouchableOpacity onPress={() => setShowInviteModal(false)}>
                    <Ionicons name="close" size={28} color={COLORS.textSecondary} />
                  </TouchableOpacity>
                </View>

                <ScrollView showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">

                {addMode === 'person' && (
                  <>
                    <View style={styles.inputGroup}>
                      <Text style={styles.inputLabel}>{t('payroll.name')} *</Text>
                      <TextInput
                        style={styles.input}
                        value={addName}
                        onChangeText={setAddName}
                        placeholder={t('payroll.namePlaceholder')}
                        placeholderTextColor={COLORS.textMuted}
                      />
                    </View>
                    <View style={styles.inputGroup}>
                      <Text style={styles.inputLabel}>{t('payroll.position')}</Text>
                      <TextInput
                        style={styles.input}
                        value={addPosition}
                        onChangeText={setAddPosition}
                        placeholder={t('payroll.positionPlaceholder')}
                        placeholderTextColor={COLORS.textMuted}
                      />
                    </View>

                    {canPay && (
                      <TouchableOpacity style={styles.toggleRow} onPress={() => setAddWithPay((on) => !on)} accessibilityRole="checkbox" accessibilityState={{ checked: addWithPay }}>
                        <Ionicons name={addWithPay ? 'checkbox' : 'square-outline'} size={22} color={COLORS.primary} />
                        <View style={{ flex: 1 }}>
                          <Text style={styles.toggleTitle}>{t('team.withPay')}</Text>
                          <Text style={styles.toggleHint}>{t('team.withPayHint')}</Text>
                        </View>
                      </TouchableOpacity>
                    )}
                    {canPay && addWithPay && (
                      <View style={styles.inputGroup}>
                        <View style={styles.agreementRow}>
                          {(['gross', 'net', 'hourly'] as PayrollAgreementType[]).map((kind) => (
                            <TouchableOpacity
                              key={kind}
                              style={[styles.agreementChip, addAgreement === kind && styles.agreementChipActive]}
                              onPress={() => setAddAgreement(kind)}
                            >
                              <Text style={[styles.agreementChipText, addAgreement === kind && styles.agreementChipTextActive]}>
                                {t(kind === 'gross' ? 'payroll.grossAgreement' : kind === 'net' ? 'payroll.netAgreement' : 'payroll.hourlyAgreement')}
                              </Text>
                            </TouchableOpacity>
                          ))}
                        </View>
                        <TextInput
                          style={[styles.input, { marginTop: 10 }]}
                          value={addSalary}
                          onChangeText={setAddSalary}
                          keyboardType="decimal-pad"
                          placeholder={t(addAgreement === 'hourly' ? 'payroll.hourlyRate' : addAgreement === 'net' ? 'payroll.netSalary' : 'payroll.grossSalary')}
                          placeholderTextColor={COLORS.textMuted}
                          accessibilityLabel={t(addAgreement === 'hourly' ? 'payroll.hourlyRate' : addAgreement === 'net' ? 'payroll.netSalary' : 'payroll.grossSalary')}
                        />
                        {addAgreement === 'hourly' && (
                          <View style={[styles.agreementRow, { marginTop: 10 }]}>
                            {(['gross', 'net'] as HourlyBasis[]).map((basis) => (
                              <TouchableOpacity
                                key={basis}
                                style={[styles.agreementChip, addHourlyBasis === basis && styles.agreementChipActive]}
                                onPress={() => setAddHourlyBasis(basis)}
                              >
                                <Text style={[styles.agreementChipText, addHourlyBasis === basis && styles.agreementChipTextActive]}>
                                  {t(basis === 'gross' ? 'payroll.rateGross' : 'payroll.rateNet')}
                                </Text>
                              </TouchableOpacity>
                            ))}
                          </View>
                        )}
                      </View>
                    )}

                    {isOwner && (
                      <TouchableOpacity style={styles.toggleRow} onPress={() => setAddWithAccess((on) => !on)} accessibilityRole="checkbox" accessibilityState={{ checked: addWithAccess }}>
                        <Ionicons name={addWithAccess ? 'checkbox' : 'square-outline'} size={22} color={COLORS.primary} />
                        <View style={{ flex: 1 }}>
                          <Text style={styles.toggleTitle}>{t('team.withAccess')}</Text>
                          <Text style={styles.toggleHint}>{t('team.withAccessHint')}</Text>
                        </View>
                      </TouchableOpacity>
                    )}
                  </>
                )}

                {(addMode !== 'person' || addWithAccess) && (
                <>
                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>
                    {t('users.emailLabel')}
                  </Text>
                  <TextInput
                    style={styles.input}
                    value={inviteEmail}
                    onChangeText={setInviteEmail}
                    placeholder="user@example.com"
                    placeholderTextColor={COLORS.textMuted}
                    keyboardType="email-address"
                    autoCapitalize="none"
                  />
                </View>

                <Text style={styles.orText}>
                  {t('users.or')}
                </Text>

                <View style={styles.inputGroup}>
                  <Text style={styles.inputLabel}>
                    {t('users.phoneLabel')}
                  </Text>
                  <TextInput
                    style={styles.input}
                    value={invitePhone}
                    onChangeText={setInvitePhone}
                    placeholder="+359 888 123456"
                    placeholderTextColor={COLORS.textMuted}
                    keyboardType="phone-pad"
                  />
                </View>

                <View style={styles.inputGroup}>
                  {addMode !== 'accountant' && (
                    <Text style={styles.inputLabel}>
                      {t('users.role')}
                    </Text>
                  )}
                  {addMode !== 'accountant' && (
                  <View style={styles.roleSelector}>
                    <TouchableOpacity
                      style={[styles.roleOption, inviteRole === 'staff' && styles.roleOptionActive]}
                      onPress={() => handleSelectInviteRole('staff')}
                    >
                      <Text style={[styles.roleOptionText, inviteRole === 'staff' && styles.roleOptionTextActive]}>
                        {getRoleName('staff')}
                      </Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      style={[styles.roleOption, inviteRole === 'manager' && styles.roleOptionActive]}
                      onPress={() => handleSelectInviteRole('manager')}
                    >
                      <Text style={[styles.roleOptionText, inviteRole === 'manager' && styles.roleOptionTextActive]}>
                        {getRoleName('manager')}
                      </Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      style={[styles.roleOption, inviteRole === 'owner' && styles.roleOptionActive]}
                      onPress={() => handleSelectInviteRole('owner')}
                    >
                      <Text style={[styles.roleOptionText, inviteRole === 'owner' && styles.roleOptionTextActive]}>
                        {getRoleName('owner')}
                      </Text>
                    </TouchableOpacity>
                  </View>
                  )}
                  {inviteRole === 'accountant' && (
                    <Text style={styles.accountantHint}>{t('invitations.accountantHint')}</Text>
                  )}
                  {inviteRole === 'owner' && (
                    <Text style={styles.accountantHint}>{t('users.ownerInviteHint')}</Text>
                  )}
                </View>

                {inviteRole !== 'owner' && (
                  <View style={styles.inputGroup}>
                    <Text style={styles.inputLabel}>{t('invitations.permissionsTitle')}</Text>
                    <Text style={styles.permissionsHint}>{t('invitations.permissionsHint')}</Text>
                    <PermissionsChecklist
                      role={inviteRole}
                      selected={invitePermissions}
                      onToggle={toggleInvitePermission}
                    />
                  </View>
                )}
                </>
                )}

                </ScrollView>
              <PressableScale
                style={[styles.inviteButton, inviting && styles.buttonDisabled]}
                onPress={handleInvite}
                disabled={inviting}
              >
                {inviting ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <>
                    <Ionicons name={addMode !== 'person' || addWithAccess ? 'send' : 'person-add'} size={20} color="white" />
                    <Text style={styles.inviteButtonText}>
                      {addMode !== 'person' || addWithAccess ? t('users.createInvitation') : t('team.addPersonSave')}
                    </Text>
                  </>
                )}
              </PressableScale>
              </View>
          </BottomSheet>

          {/* Edit Access Modal - role + permissions checklist for an existing member */}
          <BottomSheet visible={!!editingUser} onClose={() => setEditingUser(null)}>
              <View style={[styles.modalContent, styles.modalContentScrollable]}>
                <View style={styles.modalHeader}>
                  <Text style={styles.modalTitle}>{t('users.editAccess')}</Text>
                  <TouchableOpacity onPress={() => setEditingUser(null)}>
                    <Ionicons name="close" size={28} color={COLORS.textSecondary} />
                  </TouchableOpacity>
                </View>

                <ScrollView showsVerticalScrollIndicator={false}>
                  {editingUser && (
                    <>
                      <Text style={styles.editingUserName}>{editingUser.name}</Text>
                      <Text style={styles.editingUserEmail}>{editingUser.email}</Text>

                      <View style={styles.inputGroup}>
                        <Text style={styles.inputLabel}>{t('users.role')}</Text>
                        <View style={styles.roleSelector}>
                          <TouchableOpacity
                            style={[styles.roleOption, editRole === 'staff' && styles.roleOptionActive]}
                            onPress={() => handleSelectEditRole('staff')}
                          >
                            <Text style={[styles.roleOptionText, editRole === 'staff' && styles.roleOptionTextActive]}>
                              {getRoleName('staff')}
                            </Text>
                          </TouchableOpacity>
                          <TouchableOpacity
                            style={[styles.roleOption, editRole === 'manager' && styles.roleOptionActive]}
                            onPress={() => handleSelectEditRole('manager')}
                          >
                            <Text style={[styles.roleOptionText, editRole === 'manager' && styles.roleOptionTextActive]}>
                              {getRoleName('manager')}
                            </Text>
                          </TouchableOpacity>
                          <TouchableOpacity
                            style={[styles.roleOption, editRole === 'accountant' && styles.roleOptionActive]}
                            onPress={() => handleSelectEditRole('accountant')}
                          >
                            <Text style={[styles.roleOptionText, editRole === 'accountant' && styles.roleOptionTextActive]}>
                              {getRoleName('accountant')}
                            </Text>
                          </TouchableOpacity>
                          <TouchableOpacity
                            style={[styles.roleOption, editRole === 'owner' && styles.roleOptionActive]}
                            onPress={() => handleSelectEditRole('owner')}
                          >
                            <Text style={[styles.roleOptionText, editRole === 'owner' && styles.roleOptionTextActive]}>
                              {getRoleName('owner')}
                            </Text>
                          </TouchableOpacity>
                        </View>
                        {editRole === 'accountant' && (
                          <Text style={styles.accountantHint}>{t('invitations.accountantHint')}</Text>
                        )}
                        {editRole === 'owner' && editingUser?.role !== 'owner' && (
                          <Text style={styles.accountantHint}>{t('users.ownerInviteHint')}</Text>
                        )}
                        {editingUser?.role === 'owner' && editRole !== 'owner' && (
                          <Text style={styles.accountantHint}>{t('users.ownerDemoteHint')}</Text>
                        )}
                      </View>

                      {editRole !== 'owner' && (
                        <View style={styles.inputGroup}>
                          <Text style={styles.inputLabel}>{t('invitations.permissionsTitle')}</Text>
                          <Text style={styles.permissionsHint}>{t('invitations.permissionsHint')}</Text>
                          <PermissionsChecklist
                            role={editRole}
                            selected={editPermissions}
                            onToggle={toggleEditPermission}
                          />
                        </View>
                      )}

                    </>
                  )}
                </ScrollView>
                {editingUser && (
                  <PressableScale
                    style={[styles.inviteButton, savingAccess && styles.buttonDisabled]}
                    onPress={handleSaveAccess}
                    disabled={savingAccess}
                  >
                    {savingAccess ? (
                      <ActivityIndicator color="white" />
                    ) : (
                      <Text style={styles.inviteButtonText}>{t('users.saveChanges')}</Text>
                    )}
                  </PressableScale>
                )}
              </View>
          </BottomSheet>

          {/* A person of the team: their name, position and (without an
              account) birthday; their access to the app; their pay. */}
          <BottomSheet visible={!!openPerson} onClose={() => setOpenPerson(null)}>
            <View style={[styles.modalContent, styles.modalContentScrollable]}>
              <View style={styles.modalHeader}>
                <Text style={styles.modalTitle} numberOfLines={1}>{openPerson?.name}</Text>
                <TouchableOpacity onPress={() => setOpenPerson(null)}>
                  <Ionicons name="close" size={28} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>
              <ScrollView showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
                {openPerson && (
                  <>
                    <View style={styles.personBlock}>
                      <Text style={styles.personBlockTitle}>{t('team.access')}</Text>
                      {openPerson.has_account ? (
                        <>
                          <Text style={styles.personBlockText}>
                            {t('team.hasAccess').replace('{role}', getRoleName(openPerson.role || 'staff'))}
                          </Text>
                          {(() => {
                            const account = accountOf(openPerson);
                            return account ? (
                              <View style={styles.personActions}>
                                <TouchableOpacity style={styles.personAction} onPress={() => { setOpenPerson(null); openEditAccess(account); }}>
                                  <Ionicons name="create" size={16} color={COLORS.primary} />
                                  <Text style={styles.personActionText}>{t('users.editAccess')}</Text>
                                </TouchableOpacity>
                                {/* Locked out of their account: a new one, the person kept. */}
                                {account.role !== 'owner' && (
                                  <TouchableOpacity
                                    style={styles.personAction}
                                    onPress={() => { setNewAccountEmail(''); setNewAccountFor(openPerson); setOpenPerson(null); }}
                                  >
                                    <Ionicons name="key" size={16} color={COLORS.primary} />
                                    <Text style={styles.personActionText}>{t('team.newAccount')}</Text>
                                  </TouchableOpacity>
                                )}
                              </View>
                            ) : null;
                          })()}
                        </>
                      ) : openPerson.invited ? (
                        <>
                          <Text style={styles.personBlockText}>{t('team.invitedText')}</Text>
                          {(() => {
                            const waiting = invitations.find((i) => i.status === 'pending' && i.employee_id === openPerson.id && i.link);
                            return waiting ? (
                              <View style={styles.personActions}>
                                <TouchableOpacity style={styles.personAction} onPress={() => sendInvitation(waiting.link || '', waiting.code)}>
                                  <Ionicons name="share-social" size={16} color={COLORS.primary} />
                                  <Text style={styles.personActionText}>{t('team.sendAgain')}</Text>
                                </TouchableOpacity>
                                <TouchableOpacity style={styles.personAction} onPress={() => copyLink(waiting.link || '')}>
                                  <Ionicons name="link" size={16} color={COLORS.primary} />
                                  <Text style={styles.personActionText}>{t('users.copyLink')}</Text>
                                </TouchableOpacity>
                              </View>
                            ) : null;
                          })()}
                        </>
                      ) : (
                        <>
                          <Text style={styles.personBlockText}>{t('team.noAccessText')}</Text>
                          {isOwner && (
                            <TouchableOpacity style={styles.personAction} onPress={() => openAdd('access', openPerson)}>
                              <Ionicons name="send" size={16} color={COLORS.primary} />
                              <Text style={styles.personActionText}>{t('team.giveAccess')}</Text>
                            </TouchableOpacity>
                          )}
                          {canLink && people.some((p) => p.has_account && p.from_account) && (
                            <View style={styles.sameAs}>
                              <Text style={styles.personBlockTitle}>{t('team.sameAs')}</Text>
                              <Text style={styles.sameAsHint}>{t('team.sameAsHint')}</Text>
                              <View style={styles.personActions}>
                                {people.filter((p) => p.has_account && p.from_account).map((p) => (
                                  <TouchableOpacity key={p.id} style={styles.personAction} onPress={() => joinAccount(openPerson, p)}>
                                    <Ionicons name="link" size={16} color={COLORS.primary} />
                                    <Text style={styles.personActionText}>{p.name}</Text>
                                  </TouchableOpacity>
                                ))}
                              </View>
                            </View>
                          )}
                        </>
                      )}
                      {canRemove(openPerson) && (
                        <TouchableOpacity style={styles.leftButton} onPress={() => removeFromTeam(openPerson)}>
                          <Ionicons name="person-remove" size={16} color={COLORS.danger} />
                          <Text style={styles.leftButtonText}>{t('team.removeFromTeam')}</Text>
                        </TouchableOpacity>
                      )}
                    </View>

                    <View style={styles.inputGroup}>
                      <Text style={styles.inputLabel}>{t('payroll.name')}</Text>
                      <TextInput style={styles.input} value={personName} onChangeText={setPersonName} editable={canAdd} />
                    </View>
                    <View style={styles.inputGroup}>
                      <Text style={styles.inputLabel}>{t('payroll.position')}</Text>
                      <TextInput
                        style={styles.input}
                        value={personPosition}
                        onChangeText={setPersonPosition}
                        placeholder={t('payroll.positionPlaceholder')}
                        placeholderTextColor={COLORS.textMuted}
                        editable={canAdd}
                      />
                    </View>
                    {!openPerson.has_account && (
                      <View style={styles.inputGroup}>
                        <Text style={styles.inputLabel}>{t('team.birthday')}</Text>
                        <TextInput
                          style={styles.input}
                          value={personBirthday}
                          onChangeText={setPersonBirthday}
                          placeholder={t('team.birthdayPlaceholder')}
                          placeholderTextColor={COLORS.textMuted}
                          keyboardType="numbers-and-punctuation"
                          editable={canAdd}
                        />
                        <Text style={styles.permissionsHint}>{t('team.birthdayHint')}</Text>
                      </View>
                    )}

                    {canPay && (
                      <View style={styles.personBlock}>
                        <Text style={styles.personBlockTitle}>{t('team.pay')}</Text>
                        <Text style={styles.personBlockText}>
                          {hasPay(openPerson) ? payLine(openPerson, t) : t('team.noSalaryText')}
                        </Text>
                        <TouchableOpacity
                          style={styles.personAction}
                          onPress={() => { const id = openPerson.id; setOpenPerson(null); router.push(`/payroll?person=${id}`); }}
                        >
                          <Ionicons name="wallet-outline" size={16} color={COLORS.primary} />
                          <Text style={styles.personActionText}>{hasPay(openPerson) ? t('team.payInPayroll') : t('team.setPay')}</Text>
                        </TouchableOpacity>
                      </View>
                    )}

                  </>
                )}
              </ScrollView>
              {openPerson && canAdd && (
                <PressableScale style={[styles.inviteButton, savingPerson && styles.buttonDisabled]} onPress={savePerson} disabled={savingPerson}>
                  {savingPerson ? <ActivityIndicator color="white" /> : <Text style={styles.inviteButtonText}>{t('users.saveChanges')}</Text>}
                </PressableScale>
              )}
            </View>
          </BottomSheet>

          {/* A person locked out of their account: a new account for the
              same person - the old one leaves, the history stays. */}
          <BottomSheet visible={!!newAccountFor} onClose={() => setNewAccountFor(null)}>
            <View style={styles.modalContent}>
              <View style={styles.modalHeader}>
                <Text style={styles.modalTitle} numberOfLines={1}>
                  {t('team.newAccountTitle').replace('{name}', newAccountFor?.name || '')}
                </Text>
                <TouchableOpacity onPress={() => setNewAccountFor(null)} accessibilityLabel={t('common.close')}>
                  <Ionicons name="close" size={28} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>
              <Text style={styles.personBlockText}>{t('team.newAccountText').replace('{name}', newAccountFor?.name || '')}</Text>
              <View style={[styles.inputGroup, { marginTop: 16 }]}>
                <Text style={styles.inputLabel}>{t('team.newAccountEmail')}</Text>
                <TextInput
                  style={styles.input}
                  value={newAccountEmail}
                  onChangeText={setNewAccountEmail}
                  placeholder="user@example.com"
                  placeholderTextColor={COLORS.textMuted}
                  keyboardType="email-address"
                  autoCapitalize="none"
                  autoCorrect={false}
                  accessibilityLabel={t('team.newAccountEmail')}
                />
              </View>
              <Text style={styles.sameAsHint}>
                {t('team.newAccountSameAccess').replace('{role}', getRoleName(newAccountFor?.role || 'staff'))}
              </Text>
              <Text style={[styles.sameAsHint, { marginBottom: 16 }]}>{t('team.newAccountExisting')}</Text>
              <PressableScale
                style={[styles.inviteButton, newAccountBusy && styles.buttonDisabled]}
                onPress={giveNewAccount}
                disabled={newAccountBusy}
              >
                {newAccountBusy ? (
                  <ActivityIndicator color="white" />
                ) : (
                  <>
                    <Ionicons name="send" size={20} color="white" />
                    <Text style={styles.inviteButtonText}>{t('users.createInvitation')}</Text>
                  </>
                )}
              </PressableScale>
            </View>
          </BottomSheet>

          {/* Invitation Code Modal */}
          <Modal visible={showCodeModal} animationType="fade" transparent>
            <View style={styles.modalOverlay}>
              <View style={styles.codeModalContent}>
                <Ionicons name="checkmark-circle" size={64} color={COLORS.success} />
                <Text style={styles.codeModalTitle}>
                  {t('users.invitationCreated')}
                </Text>
                <Text style={styles.codeModalSubtitle}>
                  {t('users.shareCodeHint')}
                </Text>
                
                <View style={styles.codeBox}>
                  <Text style={styles.linkText} selectable numberOfLines={2}>{invitationLink}</Text>
                  <Text style={styles.codeSmall} testID="invitation-code">{t('users.code')}: {invitationCode}</Text>
                </View>

                <View style={styles.codeActions}>
                  <TouchableOpacity style={styles.codeActionButton} onPress={() => sendInvitation(invitationLink, invitationCode)}>
                    <Ionicons name="share-social" size={20} color={COLORS.primary} />
                    <Text style={styles.codeActionText}>
                      {t('users.sendLink')}
                    </Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={styles.codeActionButton} onPress={() => copyLink(invitationLink)}>
                    <Ionicons name="link" size={20} color={COLORS.primary} />
                    <Text style={styles.codeActionText}>
                      {t('users.copyLink')}
                    </Text>
                  </TouchableOpacity>
                </View>

                <TouchableOpacity
                  style={styles.closeCodeButton}
                  onPress={() => setShowCodeModal(false)}
                >
                  <Text style={styles.closeCodeButtonText}>
                    {t('users.done')}
                  </Text>
                </TouchableOpacity>
              </View>
            </View>
          </Modal>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  payVisibleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: COLORS.surface,
    borderRadius: 12,
    padding: 14,
  },
  sectionHint: { fontSize: 13, color: COLORS.textMuted, lineHeight: 19, marginBottom: 12 },
  personPay: { fontSize: 12, color: COLORS.textSecondary, marginTop: 2 },
  outsideButton: {
    flexDirection: 'row', alignItems: 'center', gap: 8, alignSelf: 'flex-start',
    paddingHorizontal: 14, paddingVertical: 10, borderRadius: 12, borderWidth: 1, borderColor: withAlpha(COLORS.primary, 0.6),
  },
  outsideButtonText: { color: COLORS.primary, fontSize: 14, fontWeight: '600' },
  toggleRow: {
    flexDirection: 'row', alignItems: 'flex-start', gap: 12, padding: 12, marginBottom: 12,
    borderRadius: 12, borderWidth: 1, borderColor: COLORS.border, backgroundColor: COLORS.background,
  },
  toggleTitle: { color: 'white', fontSize: 15, fontWeight: '600' },
  toggleHint: { color: COLORS.textMuted, fontSize: 12.5, lineHeight: 18, marginTop: 2 },
  agreementRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  agreementChip: {
    paddingHorizontal: 12, paddingVertical: 8, borderRadius: 999,
    borderWidth: 1, borderColor: COLORS.border, backgroundColor: COLORS.background,
  },
  agreementChipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  agreementChipText: { color: COLORS.textSecondary, fontSize: 13 },
  agreementChipTextActive: { color: 'white', fontWeight: '600' },
  personBlock: {
    marginTop: 4, marginBottom: 14, padding: 14, borderRadius: 14,
    borderWidth: 1, borderColor: COLORS.border, backgroundColor: COLORS.background,
  },
  personBlockTitle: { color: COLORS.textSecondary, fontSize: 12.5, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.4 },
  personBlockText: { color: 'white', fontSize: 14.5, lineHeight: 20, marginTop: 6 },
  personActions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  sameAs: { marginTop: 16, paddingTop: 14, borderTopWidth: 1, borderTopColor: COLORS.border },
  sameAsHint: { color: COLORS.textSecondary, fontSize: 13, lineHeight: 18, marginTop: 4 },
  personAction: {
    flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', marginTop: 10,
    paddingHorizontal: 12, paddingVertical: 8, borderRadius: 10, borderWidth: 1, borderColor: COLORS.border,
  },
  personActionText: { color: COLORS.primary, fontSize: 13.5, fontWeight: '600' },
  leftButton: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, padding: 10, marginBottom: 8 },
  leftButtonText: { color: COLORS.danger, fontSize: 13.5, fontWeight: '600' },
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
  addButton: {
    padding: 8,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    borderRadius: 8,
  },
  scrollView: {
    flex: 1,
    padding: 16,
  },
  section: {
    marginBottom: 24,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
    marginBottom: 12,
  },
  userCard: {
    backgroundColor: withAlpha(COLORS.surface, 0.8),
    borderRadius: 12,
    padding: 16,
    marginBottom: 12,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  userInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    flex: 1,
  },
  avatarContainer: {
    marginRight: 12,
  },
  userDetails: {
    flex: 1,
  },
  userName: {
    fontSize: 16,
    fontWeight: '500',
    color: 'white',
    marginBottom: 2,
  },
  userEmail: {
    fontSize: 13,
    color: COLORS.textSecondary,
  },
  userActions: {
    alignItems: 'flex-end',
  },
  roleBadge: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 12,
    marginBottom: 8,
  },
  roleText: {
    fontSize: 12,
    fontWeight: '600',
  },
  actionButtons: {
    flexDirection: 'row',
    gap: 8,
  },
  actionButton: {
    padding: 6,
    backgroundColor: 'rgba(255, 255, 255, 0.1)',
    borderRadius: 6,
  },
  invitationCard: {
    backgroundColor: 'rgba(245, 158, 11, 0.1)',
    borderRadius: 12,
    padding: 16,
    marginBottom: 12,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    borderWidth: 1,
    borderColor: 'rgba(245, 158, 11, 0.3)',
  },
  invitationInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    flex: 1,
  },
  invitationDetails: {
    marginLeft: 12,
    flex: 1,
  },
  invitationContact: {
    fontSize: 14,
    color: 'white',
    fontWeight: '500',
  },
  invitationCode: {
    fontSize: 12,
    color: COLORS.warning,
    marginTop: 2,
  },
  invitationActions: {
    alignItems: 'flex-end',
  },
  cancelButton: {
    marginTop: 8,
  },
  ownerActionCard: {
    backgroundColor: 'rgba(239, 68, 68, 0.1)',
    borderRadius: 12,
    padding: 16,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: 'rgba(239, 68, 68, 0.3)',
  },
  ownerActionText: {
    fontSize: 14,
    color: 'white',
  },
  ownerActionProgress: {
    fontSize: 12,
    color: COLORS.textSecondary,
    marginTop: 6,
  },
  ownerActionButtons: {
    flexDirection: 'row',
    gap: 10,
    marginTop: 12,
  },
  ownerActionApprove: {
    flex: 1,
    backgroundColor: COLORS.success,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  ownerActionApproveText: {
    color: 'white',
    fontWeight: '600',
    fontSize: 13,
  },
  ownerActionReject: {
    flex: 1,
    backgroundColor: 'rgba(239, 68, 68, 0.15)',
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  ownerActionRejectText: {
    color: COLORS.danger,
    fontWeight: '600',
    fontSize: 13,
  },
  noAccessContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    padding: 32,
  },
  noAccessText: {
    fontSize: 16,
    color: COLORS.textSecondary,
    textAlign: 'center',
    marginTop: 16,
  },
  modalOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.7)',
    justifyContent: 'flex-end',
  },
  modalContent: {
    flexShrink: 1,
    backgroundColor: COLORS.surface,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    padding: 24,
    paddingBottom: 40,
  },
  modalContentScrollable: {
    maxHeight: '85%',
  },
  permissionsHint: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginBottom: 10,
  },
  editingUserName: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
  },
  editingUserEmail: {
    fontSize: 13,
    color: COLORS.textSecondary,
    marginBottom: 20,
  },
  modalHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 24,
  },
  modalTitle: {
    fontSize: 20,
    fontWeight: '600',
    color: 'white',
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
    fontSize: 16,
    color: 'white',
    borderWidth: 1,
    borderColor: COLORS.border,
  },
  orText: {
    textAlign: 'center',
    color: COLORS.textMuted,
    marginVertical: 8,
  },
  // Two by two: four roles in one row left "Счетоводител" no room on a
  // phone and its label ran past the chip's border.
  roleSelector: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 10,
  },
  roleOption: {
    flexBasis: '46%',
    flexGrow: 1,
    paddingVertical: 12,
    paddingHorizontal: 8,
    borderRadius: 12,
    backgroundColor: COLORS.background,
    alignItems: 'center',
    borderWidth: 2,
    borderColor: COLORS.border,
  },
  roleOptionActive: {
    borderColor: COLORS.primary,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
  },
  roleOptionText: {
    fontSize: 14,
    fontWeight: '500',
    color: COLORS.textMuted,
    textAlign: 'center',
  },
  roleOptionTextActive: {
    color: COLORS.primary,
  },
  accountantHint: {
    fontSize: 12,
    color: COLORS.textSecondary,
    marginTop: 10,
    lineHeight: 17,
  },
  inviteButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: COLORS.primary,
    borderRadius: 12,
    padding: 16,
    marginTop: 16,
    gap: 8,
  },
  buttonDisabled: {
    opacity: 0.6,
  },
  inviteButtonText: {
    fontSize: 16,
    fontWeight: '600',
    color: 'white',
  },
  codeModalContent: {
    backgroundColor: COLORS.surface,
    borderRadius: 24,
    margin: 24,
    padding: 32,
    alignItems: 'center',
  },
  codeModalTitle: {
    fontSize: 22,
    fontWeight: '600',
    color: 'white',
    marginTop: 16,
    marginBottom: 8,
  },
  codeModalSubtitle: {
    fontSize: 14,
    color: COLORS.textSecondary,
    textAlign: 'center',
    marginBottom: 24,
  },
  linkText: {
    color: 'white',
    fontSize: 14,
    textAlign: 'center',
  },
  codeSmall: {
    color: COLORS.textMuted,
    fontSize: 12,
    marginTop: 8,
    textAlign: 'center',
    letterSpacing: 1,
  },
  codeBox: {
    backgroundColor: COLORS.background,
    borderRadius: 12,
    padding: 24,
    borderWidth: 2,
    borderColor: COLORS.primary,
    borderStyle: 'dashed',
  },
  codeText: {
    fontSize: 32,
    fontWeight: '700',
    color: COLORS.primary,
    letterSpacing: 4,
  },
  // One under the other: the labels fit any phone.
  codeActions: {
    alignSelf: 'stretch',
    gap: 10,
    marginTop: 24,
  },
  codeActionButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    padding: 12,
    paddingHorizontal: 20,
    backgroundColor: withAlpha(COLORS.primary, 0.15),
    borderRadius: 12,
  },
  codeActionText: {
    fontSize: 14,
    fontWeight: '500',
    color: COLORS.primary,
  },
  closeCodeButton: {
    marginTop: 24,
    padding: 16,
    paddingHorizontal: 48,
    backgroundColor: COLORS.border,
    borderRadius: 12,
  },
  closeCodeButtonText: {
    fontSize: 16,
    fontWeight: '500',
    color: 'white',
  },
});
