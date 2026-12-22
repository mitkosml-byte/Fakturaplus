import { Platform } from 'react-native';
import { cookieOnlySession } from '../utils/tokenStorage';
import { BusinessLocation, ClientErrorReport, SystemStatus, LocationComparison, Deadline, DeadlineInput, PriceList, PriceListEntry, PriceEntryInput, PurchaseItem, SoldItem, PaymentReminders, ReminderStage, RecurringInvoice, RecurringInvoiceInput, BankStatementApply, BankStatementApplyResult, BankStatementPreview, PickedFile, BreakEven, ZReportResult, AccountantPack, BillingOverview, BusinessModules, CashFlow, LoginChallenge, LoginSession, TwoFactorMethod, TwoFactorSetup, TwoFactorStatus, Invoice, DailyRevenue, VatGroupAmount, NonInvoiceExpense, OCRResult, Summary, ChartDataPoint, User, NotificationSettings, Company, Invitation, Employee, EmployeeCreate, PayrollRates, PayrollRateValues, PayrollBreakdown, PayrollEntry, FixedAsset, FixedAssetCreate, AssetCategoriesResponse, AssetsSummary, CompanyMembership, InvitationPreview, ImportEntity, ImportPreviewResult, ImportCommitResult, CalendarEvent, CalendarEventInput, CalendarView, StockLine, Supplier, SupplierCard, SupplierInput, SupplierListItem, CollabMember, ConversationSummary, Message, OwnerAction, UserActionResult, PersonalExpense, PersonalWalletEntry, PersonalWalletSummary, PersonalWalletCategory, ClosedDateException, PublicHoliday, HolidayWorkEntry, LeaveEntry, LeaveEntryInput, LeaveBalance, GettingStarted, HomeData, DayCardData, ScanBalance, ScanTransaction, ScanPackage, Customer, Receivable, BillingDocument, BusinessChatResponse, BusinessChatHistoryTurn, ProactiveSignal, WorkShift, WorkShiftCreate, WorkShiftSaved, ShiftNoticeResult, ScheduleNotice, WorkShiftBulkCreate, WorkShiftBulkResult, ScheduleWeekCopyResult, ClockFormat, ShiftOccurrence, ScheduleSummary, ShiftAdjustmentCreate, SchedulePaymentCreate, SchedulePayment, BatchPayRequest, BatchPayResultItem, TeamMemberProfile, TeamNote, TeamNoteCreate, TeamNotesResponse, ScheduleLeaveEntry, ReorderPlan,
WeekdayRevenueStat, WeakDaySuggestion, StaffingEfficiencyStat, StaffingRebalanceSuggestion, InvoiceItemUpdate, InvoiceItemCreate,
PayrollImportPreviewResponse, PayrollImportCommitEntry, PayrollImportCommitResult, ItemPriceHint, ProactiveSignalAction, ItemOtherSize, RelatedItems, InvoiceDraftCheck, RoiAnalysisDetail, RoiAdviceResponse, LinkableInvoice, BillingDocumentType, RecurringOverview, RecurringExpense, RecurringExpenseInput, RecurringOccurrence, CustomerInput, CustomerCard, FinancialHealth, WriteOff, StockCount, PilotAnswer, PilotStatus, PlanStatus, MyMoneyView, MyMoneyPlanInput, MyMoneyEntry, MyMoneyEntryKind, MyMoneyReview } from '../types';
import { useLanguageStore } from '../i18n';

const API_URL = process.env.EXPO_PUBLIC_BACKEND_URL || '';

// Reads the csrf_token cookie the backend sets alongside the (httponly)
// session cookie - see server.py's set_session_cookies. Only meaningful on
// web: native builds authenticate via the Bearer token below, never a
// cookie, so the backend's CSRF check never triggers for them and this
// always returns null there (document doesn't exist on native anyway).
function readCsrfTokenCookie(): string | null {
  if (Platform.OS !== 'web' || typeof document === 'undefined') return null;
  const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

// Matches ForecastService's _resolve_window: either a lookback preset
// (in days - 30/90/180/365 for roughly 1/3/6/12 months) or an explicit
// custom start/end, never both at once.
export type ForecastRange =
  | { lookbackDays: number; startDate?: undefined; endDate?: undefined }
  | { lookbackDays?: undefined; startDate: string; endDate: string };

function forecastRangeQuery(range?: ForecastRange): string {
  if (!range) return '';
  if (range.startDate && range.endDate) {
    return `&start_date=${range.startDate}&end_date=${range.endDate}`;
  }
  if (range.lookbackDays) {
    return `&lookback_days=${range.lookbackDays}`;
  }
  return '';
}

// Bulgarian labels for the field names that actually show up in
// validation errors across invoices/expenses/items, so a rejected save
// names the field the way the user sees it on screen, not its Python
// attribute name. Unlisted fields just fall back to their raw name.
const FIELD_LABELS: Record<string, string> = {
  quantity: 'количество', unit_price: 'единична цена', total_price: 'обща цена',
  vat_amount: 'ДДС', amount_without_vat: 'сума без ДДС', total_amount: 'обща сума',
  amount: 'сума', name: 'име', date: 'дата', supplier: 'доставчик',
  invoice_number: 'номер на фактура', description: 'описание',
};
const FIELD_LABELS_EN: Record<string, string> = {
  quantity: 'quantity', unit_price: 'unit price', total_price: 'total price',
  vat_amount: 'VAT', amount_without_vat: 'amount without VAT', total_amount: 'total amount',
  amount: 'amount', name: 'name', date: 'date', supplier: 'supplier',
  invoice_number: 'invoice number', description: 'description',
};

const inEnglish = () => useLanguageStore.getState().language === 'en';
const requestFailed = () => (inEnglish() ? 'The request failed' : 'Грешка в заявката');

// Pydantic's error `type` is a stable machine-readable code, independent of
// the (English) `msg` text - map the couple of constraint kinds that
// actually occur in this app's models (every numeric Field here uses only
// gt=0 or ge=0) to a short Bulgarian phrase instead of passing through
// "Input should be greater than or equal to 0".
function friendlyReason(type: unknown, msg: string): string {
  const en = inEnglish();
  if (type === 'greater_than') return en ? 'must be more than 0' : 'трябва да е по-голямо от 0';
  if (type === 'greater_than_equal') return en ? 'cannot be a negative number' : 'не може да бъде отрицателно число';
  if (type === 'missing') return en ? 'is required' : 'е задължително поле';
  return msg;
}

// FastAPI's own validation-error shape puts `detail` as an ARRAY of
// {loc, msg, type} objects (one per invalid field), not a string - passing
// that straight to `new Error(detail)` coerces it via Array.prototype.join,
// which stringifies each plain object as the literal text "[object Object]"
// instead of anything a user can act on. Pull out each item's own field +
// reason instead, translated where this app has a known label for them.
function formatApiErrorDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = detail.map((item) => {
      if (item && typeof item === 'object' && 'msg' in item) {
        const loc = Array.isArray((item as any).loc) ? (item as any).loc : [];
        const field = loc[loc.length - 1];
        const reason = friendlyReason((item as any).type, (item as any).msg);
        if (typeof field !== 'string') return reason;
        const label = (inEnglish() ? FIELD_LABELS_EN : FIELD_LABELS)[field] || field;
        // A validation error nested inside an item list (loc includes a
        // numeric index, e.g. ["body","items",0,"unit_price"]) names which
        // item row it's about, not just the field - "артикул 1" (1-based,
        // matching what the UI shows) rather than a bare field name that
        // could mean any of several rows.
        const itemIndex = loc.length >= 2 && typeof loc[loc.length - 2] === 'number' ? loc[loc.length - 2] + 1 : null;
        const row = inEnglish() ? 'item' : 'артикул';
        return itemIndex !== null ? `${row} ${itemIndex} - ${label}: ${reason}` : `${label}: ${reason}`;
      }
      return typeof item === 'string' ? item : JSON.stringify(item);
    });
    return messages.join('; ') || requestFailed();
  }
  if (detail && typeof detail === 'object') {
    // A refusal with its own words and a code the screen acts on
    // (e.g. company_details_missing: open the company's details).
    const message = (detail as { message?: unknown }).message;
    return typeof message === 'string' ? message : JSON.stringify(detail);
  }
  return requestFailed();
}

export interface BackupRestoreResult {
  success: boolean;
  message: string;
  restored: { invoices: number; revenues: number; expenses: number; other?: number; total?: number };
  // Already in the company (same id or same natural key) - not added twice.
  already_present?: number;
  // About a team member who is not in this company (their shifts, pay).
  not_in_team?: number;
  // Already here, and given from the file what they were missing.
  completed?: number;
  // The company's details filled in from the file (they were empty).
  company_filled?: string[];
  skipped?: { invoices: number; revenues: number; expenses: number; other?: number; total?: number };
}

class ApiService {
  private token: string | null = null;

  setToken(token: string | null) {
    // With the session only in the cookie, no token is held or sent.
    this.token = cookieOnlySession() ? null : token;
  }

  getToken(): string | null {
    return this.token;
  }

  private async fetch<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
    const headers: HeadersInit = {
      'Content-Type': 'application/json',
      // The server answers refusals in the app's language.
      'X-App-Language': useLanguageStore.getState().language,
      ...(options.headers || {}),
    };

    if (this.token) {
      (headers as Record<string, string>)['Authorization'] = `Bearer ${this.token}`;
    }

    const method = (options.method || 'GET').toUpperCase();
    if (MUTATING_METHODS.has(method)) {
      const csrfToken = readCsrfTokenCookie();
      if (csrfToken) {
        (headers as Record<string, string>)['X-CSRF-Token'] = csrfToken;
      }
    }

    let response: Response;
    try {
      response = await fetch(`${API_URL}/api${endpoint}`, {
        ...options,
        headers,
        credentials: 'include',
      });
    } catch {
      // fetch() itself only ever rejects for a network-level failure (DNS,
      // connection refused/reset, blocked by a proxy/CORS, the request
      // aborted mid-flight) - never for an HTTP error status, which lands
      // in the branch below instead. The browser's own message for this
      // ("Failed to fetch" / "Network request failed") is a raw English
      // technical string with no bearing on the user's selected language,
      // unlike every other error in this app - replaced with a plain,
      // localized one so it reads the same as everything else.
      const isEn = useLanguageStore.getState().language === 'en';
      const failure: Error & { network?: boolean } = new Error(
        isEn
          ? 'Connection failed. Check your internet connection and try again.'
          : 'Неуспешна връзка. Проверете интернет връзката си и опитайте отново.'
      );
      // What was not sent can be kept and sent later (scans without a connection).
      failure.network = true;
      throw failure;
    }

    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: requestFailed() }));
      // Most error responses carry `detail` (FastAPI's own shape); a few
      // (e.g. slowapi's rate-limit handler) carry `error` instead - without
      // this fallback those fell through formatApiErrorDetail's `undefined`
      // branch to a generic "Грешка в заявката" instead of the specific,
      // actually useful message ("Rate limit exceeded: 5 per 1 minute").
      const err = new Error(formatApiErrorDetail(error.detail ?? error.error)) as Error & {
        status?: number; code?: string; missing?: string[];
      };
      // Attached so callers that need to branch on it (e.g. 402 = no scan
      // credits remaining, show the purchase screen instead of a plain
      // error alert) can do so without parsing the message text.
      err.status = response.status;
      if (error.detail && typeof error.detail === 'object' && !Array.isArray(error.detail)) {
        err.code = typeof error.detail.code === 'string' ? error.detail.code : undefined;
        err.missing = Array.isArray(error.detail.missing) ? error.detail.missing : undefined;
      }
      throw err;
    }

    return response.json();
  }

  // Auth
  async register(email: string, password: string, name: string, invitationCode?: string): Promise<{ user: User; session_token: string; email_code_sent?: boolean; pilot_until?: string | null }> {
    return this.fetch('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password, name, invitation_code: invitationCode || undefined }),
    });
  }

  // The email confirmed with the 6-digit code sent to it; an invitation
  // kept from the registration is taken up right after.
  async verifyEmail(code: string): Promise<{ user: User; joined_company?: { id: string; name: string } | null; invite_error?: string | null }> {
    return this.fetch('/auth/verify-email', { method: 'POST', body: JSON.stringify({ code }) });
  }

  // With no code able to reach the email, a waiting invitation is taken up
  // at once (joined_company, or invite_error when it no longer works).
  async resendEmailCode(): Promise<{ sent: boolean; already_verified: boolean; joined_company?: { id: string; name: string } | null; invite_error?: string | null }> {
    return this.fetch('/auth/verify-email/resend', { method: 'POST' });
  }

  // Either the session, or - with a second step turned on - a challenge
  // that loginSecondStep completes with the code.
  async login(email: string, password: string): Promise<LoginSession | LoginChallenge> {
    return this.fetch('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
  }

  async loginSecondStep(challengeToken: string, code: string): Promise<LoginSession> {
    return this.fetch('/auth/login/2fa', {
      method: 'POST',
      body: JSON.stringify({ challenge_token: challengeToken, code }),
    });
  }

  async getTwoFactor(): Promise<TwoFactorStatus> {
    return this.fetch('/auth/2fa');
  }

  async setupTwoFactor(method: TwoFactorMethod, password?: string): Promise<TwoFactorSetup> {
    return this.fetch('/auth/2fa/setup', {
      method: 'POST',
      body: JSON.stringify({ method, password: password || undefined }),
    });
  }

  async enableTwoFactor(code: string): Promise<{ enabled: boolean; method: TwoFactorMethod; recovery_codes: string[] }> {
    return this.fetch('/auth/2fa/enable', { method: 'POST', body: JSON.stringify({ code }) });
  }

  async disableTwoFactor(password?: string, code?: string): Promise<{ enabled: boolean }> {
    return this.fetch('/auth/2fa/disable', {
      method: 'POST',
      body: JSON.stringify({ password: password || undefined, code: code || undefined }),
    });
  }

  async getMe(): Promise<User> {
    return this.fetch('/auth/me');
  }

  // The colour style of one's own app, kept with the account.
  async setMyTheme(theme: string): Promise<{ theme: string }> {
    return this.fetch('/auth/me/theme', { method: 'PUT', body: JSON.stringify({ theme }) });
  }

  // 24 hours or 12 with AM/PM - how one's own app shows and takes times.
  async setMyTimeFormat(timeFormat: ClockFormat): Promise<{ time_format: ClockFormat }> {
    return this.fetch('/auth/me/time-format', { method: 'PUT', body: JSON.stringify({ time_format: timeFormat }) });
  }

  async forgotPassword(email: string): Promise<{ message: string }> {
    return this.fetch('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
  }

  async resetPassword(email: string, code: string, newPassword: string): Promise<{ message: string }> {
    return this.fetch('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ email, code, new_password: newPassword }),
    });
  }

  async changePassword(newPassword: string, currentPassword?: string): Promise<{ message: string }> {
    return this.fetch('/auth/change-password', {
      method: 'PUT',
      body: JSON.stringify({ new_password: newPassword, current_password: currentPassword }),
    });
  }

  async deleteAccount(password?: string): Promise<{ message: string }> {
    return this.fetch('/auth/delete-account', {
      method: 'POST',
      body: JSON.stringify({ password }),
    });
  }

  async updateMyPicture(picture: string | null): Promise<{ picture: string | null }> {
    return this.fetch('/auth/me/picture', {
      method: 'PUT',
      body: JSON.stringify({ picture }),
    });
  }

  // Every company member's name+picture, nothing else - used to resolve
  // identity (avatar) wherever a screen only has a user_id/name snapshot
  // (calendar creators, audit log actors, past chat senders, invoices'
  // scanner) rather than re-fetching per screen.
  async getCompanyDirectory(): Promise<{ user_id: string; name: string; picture: string | null }[]> {
    return this.fetch('/company/directory');
  }

  async logout(): Promise<void> {
    await this.fetch('/auth/logout', { method: 'POST' });
  }
  
  // User Management
  async getCompanyUsers(): Promise<User[]> {
    return this.fetch('/auth/users');
  }
  
  async updateUserRole(userId: string, role: string, permissions?: string[]): Promise<UserActionResult> {
    return this.fetch(`/auth/role/${userId}`, {
      method: 'PUT',
      body: JSON.stringify({ role, permissions }),
    });
  }

  async removeUserFromCompany(userId: string): Promise<UserActionResult> {
    return this.fetch(`/auth/users/${userId}`, { method: 'DELETE' });
  }

  // Multi-owner removal-approval requests
  async getOwnerActions(): Promise<OwnerAction[]> {
    return this.fetch('/company/owner-actions');
  }

  async approveOwnerAction(actionId: string): Promise<{ message: string; status: string }> {
    return this.fetch(`/company/owner-actions/${actionId}/approve`, { method: 'POST' });
  }

  async rejectOwnerAction(actionId: string): Promise<{ message: string }> {
    return this.fetch(`/company/owner-actions/${actionId}/reject`, { method: 'POST' });
  }
  
  // Invitations
  // employee_id: access for a person already in the team - the account becomes theirs.
  // A person of the team who cannot get into their account (the password
  // forgotten, the email lost): the old account leaves the company and an
  // invitation for the same person goes to the new email - the history
  // stays theirs, the role and rights as before.
  async giveNewAccount(employeeId: string, email: string): Promise<{
    message: string;
    invitation: { id: string; code: string; link: string; expires_at: string; company_name: string };
  }> {
    return this.fetch(`/employees/${employeeId}/new-account`, { method: 'POST', body: JSON.stringify({ email }) });
  }

  async createInvitation(data: { email?: string; phone?: string; role: string; permissions?: string[]; employee_id?: string }): Promise<{
    message: string;
    invitation: { id: string; code: string; link: string; expires_at: string; company_name: string };
  }> {
    return this.fetch('/invitations', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }
  
  async getInvitations(): Promise<Invitation[]> {
    return this.fetch('/invitations');
  }
  
  async cancelInvitation(invitationId: string): Promise<{ message: string }> {
    return this.fetch(`/invitations/${invitationId}`, { method: 'DELETE' });
  }
  
  // Public: the code is the invitation.
  async lookupInvitation(code: string): Promise<InvitationPreview> {
    return this.fetch(`/invitations/lookup?code=${encodeURIComponent(code)}`);
  }

  async acceptInvitation(code: string): Promise<{ message: string; company: Company }> {
    return this.fetch('/invitations/accept', {
      method: 'POST',
      body: JSON.stringify({ code }),
    });
  }
  
  async leaveCompany(): Promise<{ message: string }> {
    return this.fetch('/company/leave', { method: 'POST' });
  }

  // Multi-company access (accountant switcher)
  async getCompanyMemberships(): Promise<CompanyMembership[]> {
    return this.fetch('/companies/memberships');
  }

  async switchCompany(companyId: string): Promise<User> {
    return this.fetch('/companies/switch', {
      method: 'POST',
      body: JSON.stringify({ company_id: companyId }),
    });
  }

  // OCR - accepts one or several photographed pages of the same invoice;
  // the backend merges them into a single set of extracted fields.
  async scanInvoice(images: string[]): Promise<OCRResult> {
    return this.fetch('/ocr/scan', {
      method: 'POST',
      body: JSON.stringify({ image_base64s: images }),
    });
  }

  // Scan credits - the app's only metered feature, see
  // backend/services/scan_credit_service.py. A scanInvoice() call above
  // that fails with a 402 means this balance is at zero; the caller checks
  // error.status (see fetch<T>) to route to the purchase screen instead of
  // a generic error alert.
  async getScanBalance(): Promise<ScanBalance> {
    return this.fetch('/scan-credits');
  }

  // Whether a new account needs an invitation code (the closed pilot).
  async getSignUpMode(): Promise<{ invite_only: boolean }> {
    return this.fetch('/auth/sign-up');
  }

  async getPilotStatus(): Promise<PilotStatus> {
    return this.fetch('/pilot/status');
  }

  async answerPilot(answer: PilotAnswer, note?: string): Promise<PilotStatus> {
    return this.fetch('/pilot/answer', { method: 'POST', body: JSON.stringify({ answer, note: note || undefined }) });
  }

  async getPlanStatus(): Promise<PlanStatus> {
    return this.fetch('/plans/status');
  }

  // Stripe's page for the founders' plan, paid at once for 3 or 12 months.
  async startFounderCheckout(months: number): Promise<{ checkout_url: string }> {
    return this.fetch('/plans/founder/checkout', { method: 'POST', body: JSON.stringify({ months }) });
  }

  async getScanCreditsForecast(): Promise<{
    insufficient_data: boolean;
    scans_used_in_window: number;
    lookback_days: number;
    total_remaining: number;
    daily_rate: number | null;
    days_remaining: number | null;
    estimated_depletion_date: string | null;
  }> {
    return this.fetch('/scan-credits/forecast');
  }

  async getScanPackages(): Promise<ScanPackage[]> {
    return this.fetch('/scan-credits/packages');
  }

  async getScanCreditsHistory(): Promise<ScanTransaction[]> {
    return this.fetch('/scan-credits/history');
  }

  getScanCreditsHistoryExportUrl(): string {
    return '/api/scan-credits/history/export';
  }

  async purchaseScanPackage(packageId: string): Promise<{ checkout_url: string }> {
    return this.fetch('/scan-credits/purchase/package', {
      method: 'POST',
      body: JSON.stringify({ package_id: packageId }),
    });
  }

  async purchaseScanCustom(quantity: number): Promise<{ checkout_url: string }> {
    return this.fetch('/scan-credits/purchase/custom', {
      method: 'POST',
      body: JSON.stringify({ quantity }),
    });
  }

  async setScanAutoReload(enabled: boolean, packageId?: string): Promise<{ checkout_url?: string; auto_reload_enabled?: boolean }> {
    return this.fetch('/scan-credits/auto-reload', {
      method: 'POST',
      body: JSON.stringify({ enabled, package_id: packageId }),
    });
  }

  // Bulk import (CSV/Excel) - template download URL is a plain GET, handed
  // to downloadAndShareFile by the caller like every other export link.
  getImportTemplateUrl(entity: ImportEntity): string {
    return `/api/import/template/${entity}`;
  }

  // A picked file sent as multipart form data (not JSON) - the imports,
  // the payroll PDF, the bank statement.
  private async postFile<T>(path: string, asset: PickedFile, fallbackType = 'application/octet-stream'): Promise<T> {
    const formData = new FormData();
    if (Platform.OS === 'web' && asset.file) {
      formData.append('file', asset.file, asset.name);
    } else {
      // React Native's fetch recognizes this {uri, name, type} shape and
      // streams the file from disk - there is no Blob to construct here.
      formData.append('file', { uri: asset.uri, name: asset.name, type: asset.mimeType || fallbackType } as any);
    }

    const headers: Record<string, string> = { 'X-App-Language': useLanguageStore.getState().language };
    if (this.token) headers['Authorization'] = `Bearer ${this.token}`;
    // With the session only in the cookie, a change needs the CSRF header
    // here too (as every other request sends it).
    const csrfToken = readCsrfTokenCookie();
    if (csrfToken) headers['X-CSRF-Token'] = csrfToken;

    const response = await fetch(`${API_URL}/api${path}`, {
      method: 'POST',
      headers,
      body: formData,
      credentials: 'include',
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: requestFailed() }));
      throw new Error(formatApiErrorDetail(error.detail));
    }
    return response.json();
  }

  async previewImport(entity: ImportEntity, asset: PickedFile): Promise<ImportPreviewResult> {
    return this.postFile(`/import/${entity}/preview`, asset);
  }

  async commitImport(entity: ImportEntity, rows: Record<string, any>[]): Promise<ImportCommitResult> {
    return this.fetch(`/import/${entity}/commit`, {
      method: 'POST',
      body: JSON.stringify({ rows }),
    });
  }

  // Invoices
  async getInvoices(params?: {
    supplier?: string;
    invoice_number?: string;
    search?: string;
    start_date?: string;
    end_date?: string;
    payment_status?: 'paid' | 'unpaid' | 'partial' | 'overdue';
  }): Promise<Invoice[]> {
    const queryParams = new URLSearchParams();
    if (params?.supplier) queryParams.set('supplier', params.supplier);
    if (params?.invoice_number) queryParams.set('invoice_number', params.invoice_number);
    if (params?.search) queryParams.set('search', params.search);
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    if (params?.payment_status) queryParams.set('payment_status', params.payment_status);
    const query = queryParams.toString();
    return this.fetch(`/invoices${query ? `?${query}` : ''}`);
  }

  // Same filters as getInvoices, plus limit/offset, and also returns the
  // true total match count (X-Total-Count) so a caller can tell whether
  // the returned page is everything or there's more to load - the backend
  // used to cap silently at 1000 with no way to know invoices were missing.
  async getInvoicesPage(params?: {
    supplier?: string;
    invoice_number?: string;
    search?: string;
    start_date?: string;
    end_date?: string;
    payment_status?: 'paid' | 'unpaid' | 'partial' | 'overdue';
    limit?: number;
    offset?: number;
  }): Promise<{ invoices: Invoice[]; totalCount: number; totalAmount: number | null; totalVat: number | null }> {
    const queryParams = new URLSearchParams();
    if (params?.supplier) queryParams.set('supplier', params.supplier);
    if (params?.invoice_number) queryParams.set('invoice_number', params.invoice_number);
    if (params?.search) queryParams.set('search', params.search);
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    if (params?.payment_status) queryParams.set('payment_status', params.payment_status);
    if (params?.limit != null) queryParams.set('limit', String(params.limit));
    if (params?.offset != null) queryParams.set('offset', String(params.offset));
    const query = queryParams.toString();

    const response = await fetch(`${API_URL}/api/invoices${query ? `?${query}` : ''}`, {
      headers: {
        'Content-Type': 'application/json',
        ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
      },
      credentials: 'include',
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: requestFailed() }));
      const err = new Error(formatApiErrorDetail(error.detail)) as Error & { status?: number };
      err.status = response.status;
      throw err;
    }
    const invoices: Invoice[] = await response.json();
    const totalHeader = response.headers.get('X-Total-Count');
    const totalCount = totalHeader ? parseInt(totalHeader, 10) : invoices.length;
    // Sums of every invoice matching the filter, not only this page.
    const amountHeader = response.headers.get('X-Total-Amount');
    const vatHeader = response.headers.get('X-Total-Vat');
    const totalAmount = amountHeader != null ? parseFloat(amountHeader) : null;
    const totalVat = vatHeader != null ? parseFloat(vatHeader) : null;
    return { invoices, totalCount, totalAmount, totalVat };
  }

  async createInvoice(
    invoice: Omit<Invoice, 'id' | 'user_id' | 'created_at' | 'is_paid' | 'paid_amount' | 'paid_at' | 'items'> & {
      items?: InvoiceItemCreate[];
    }
  ): Promise<Invoice> {
    return this.fetch('/invoices', {
      method: 'POST',
      body: JSON.stringify(invoice),
    });
  }

  // Fetches the full invoice record including its scanned page image(s) -
  // the list endpoints above omit those to keep list payloads small.
  async getInvoice(id: string): Promise<Invoice> {
    return this.fetch(`/invoices/${id}`);
  }

  async updateInvoice(
    id: string,
    invoice: Partial<Omit<Invoice, 'items'>> & { items?: InvoiceItemUpdate[] }
  ): Promise<Invoice> {
    return this.fetch(`/invoices/${id}`, {
      method: 'PUT',
      body: JSON.stringify(invoice),
    });
  }

  async validateEik(eik: string): Promise<{ valid: boolean; normalized: string; reason: string | null }> {
    return this.fetch(`/utils/validate-eik?eik=${encodeURIComponent(eik)}`);
  }

  async getReverseChargeProtocols(): Promise<Invoice[]> {
    return this.fetch('/invoices/protocols/reverse-charge');
  }

  async deleteInvoice(id: string): Promise<void> {
    await this.fetch(`/invoices/${id}`, { method: 'DELETE' });
  }

  // Daily Revenue
  async getDailyRevenues(params?: { start_date?: string; end_date?: string }): Promise<DailyRevenue[]> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/daily-revenue${query ? `?${query}` : ''}`);
  }

  // A field left out keeps what the day already holds (pocket money for
  // someone who may not see it, an empty import cell).
  // With a location: that location's part of the day; in a business with
  // locations, none named is what no location holds.
  async createDailyRevenue(revenue: {
    date: string; fiscal_revenue?: number; pocket_money?: number; card_revenue?: number; vat_rate_percent?: number;
    vat_groups?: VatGroupAmount[]; location_id?: string | null;
    // The daily report the figures were scanned from, kept beside the day.
    z_report?: { number: string | null; total: number; card: number | null; cash: number | null };
  }): Promise<DailyRevenue> {
    return this.fetch('/daily-revenue', {
      method: 'POST',
      body: JSON.stringify(revenue),
    });
  }

  // Adds to a day's pocket money (never replaces it) - a paid bill logged
  // as revenue.
  async addPocketMoney(payload: { date: string; amount: number; location_id?: string | null }): Promise<DailyRevenue> {
    return this.fetch('/daily-revenue/add-pocket', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  // Expenses
  async getExpenses(params?: { start_date?: string; end_date?: string }): Promise<NonInvoiceExpense[]> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/expenses${query ? `?${query}` : ''}`);
  }

  async createExpense(expense: { description: string; amount: number; date: string; location_id?: string | null }): Promise<NonInvoiceExpense> {
    return this.fetch('/expenses', {
      method: 'POST',
      body: JSON.stringify(expense),
    });
  }

  // location_id "" takes it off any location.
  async updateExpense(id: string, update: Partial<{ description: string; amount: number; date: string; location_id: string }>): Promise<NonInvoiceExpense> {
    return this.fetch(`/expenses/${id}`, {
      method: 'PUT',
      body: JSON.stringify(update),
    });
  }

  async deleteExpense(id: string): Promise<void> {
    await this.fetch(`/expenses/${id}`, { method: 'DELETE' });
  }

  // Customers (lightweight - see Customer type's own note)
  async createCustomer(customer: CustomerInput): Promise<Customer> {
    return this.fetch('/customers', { method: 'POST', body: JSON.stringify(customer) });
  }

  async getCustomerCard(id: string): Promise<CustomerCard> {
    return this.fetch(`/customers/${id}/card`);
  }

  async getCustomers(search?: string): Promise<Customer[]> {
    return this.fetch(`/customers${search ? `?search=${encodeURIComponent(search)}` : ''}`);
  }

  async updateCustomer(id: string, update: Partial<CustomerInput>): Promise<Customer> {
    return this.fetch(`/customers/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async deleteCustomer(id: string): Promise<void> {
    await this.fetch(`/customers/${id}`, { method: 'DELETE' });
  }

  // Receivables ("who owes me") - mirrors the unpaid/overdue invoice
  // (payables) pattern already used for what the business owes suppliers.
  async createReceivable(receivable: {
    customer_id?: string; customer_name: string; description?: string; amount: number; due_date?: string;
  }): Promise<Receivable> {
    return this.fetch('/receivables', { method: 'POST', body: JSON.stringify(receivable) });
  }

  async getReceivables(status?: 'unpaid' | 'overdue' | 'paid'): Promise<Receivable[]> {
    return this.fetch(`/receivables${status ? `?status=${status}` : ''}`);
  }

  async getReceivablesSummary(): Promise<{ total_owed: number; unpaid_count: number; total_overdue: number; overdue_count: number }> {
    return this.fetch('/receivables/summary');
  }

  async updateReceivable(id: string, update: Partial<{
    customer_name: string; description: string; amount: number; due_date: string; is_paid: boolean; paid_amount: number;
  }>): Promise<Receivable> {
    return this.fetch(`/receivables/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async deleteReceivable(id: string): Promise<void> {
    await this.fetch(`/receivables/${id}`, { method: 'DELETE' });
  }

  // Billing documents (non-fiscal bill/quote) - Module 7 Finding #3.
  // What the invoice form starts from (VAT registration, a till kept here).
  async getInvoiceDefaults(): Promise<{ vat_registered: boolean; logs_till: boolean; missing_company_details?: string[] }> {
    return this.fetch('/billing-documents/invoice-defaults');
  }

  async createBillingDocument(doc: {
    doc_type: BillingDocumentType;
    customer_id?: string;
    customer_name: string;
    items: { name: string; quantity: number; unit: string; unit_price: number; vat_rate?: number }[];
    notes?: string;
    issue_date?: string;
    due_date?: string;
    // An issued invoice only.
    customer_eik?: string;
    customer_vat_number?: string;
    customer_address?: string;
    payment_method?: 'cash' | 'bank_transfer' | 'card';
    // The date of the tax event when it is not the issue date (YYYY-MM-DD).
    tax_event_date?: string;
    // The basis for lines at 0% VAT (a business registered for VAT).
    vat_basis?: string;
    invoice_number?: string;
    // Issued in another program (scanned or typed) with its own number.
    external?: boolean;
    // Paid in cash or by card: rung up at the till? Left out, the server decides.
    in_till?: boolean;
    // A credit note: the invoice it is to (notes are its reason).
    credited_document_id?: string;
    // A quote: valid until (YYYY-MM-DD).
    valid_until?: string;
    // A bill or an invoice made of a quote.
    from_quote_id?: string;
    // The location it was sold at.
    location_id?: string;
  }): Promise<BillingDocument> {
    return this.fetch('/billing-documents', { method: 'POST', body: JSON.stringify(doc) });
  }

  async setQuoteStatus(id: string, status: 'open' | 'accepted' | 'declined'): Promise<BillingDocument> {
    return this.fetch(`/billing-documents/${id}/quote-status`, { method: 'PUT', body: JSON.stringify({ status }) });
  }

  async getBillingDocuments(): Promise<BillingDocument[]> {
    return this.fetch('/billing-documents');
  }

  // An issued invoice that is not the last one is cancelled, not deleted
  // (cancelled: true) - its number stays and it counts for nothing.
  async deleteBillingDocument(id: string): Promise<{ receivable: 'deleted' | 'kept' | null; cancelled?: boolean; refund_due?: number }> {
    return this.fetch(`/billing-documents/${id}`, { method: 'DELETE' });
  }

  async addReceivablePayment(id: string, payment: { amount: number; date: string; method: 'cash' | 'bank_transfer' | 'card' }): Promise<Receivable> {
    return this.fetch(`/receivables/${id}/payments`, { method: 'POST', body: JSON.stringify(payment) });
  }

  async deleteReceivablePayment(id: string, paymentId: string): Promise<Receivable> {
    return this.fetch(`/receivables/${id}/payments/${paymentId}`, { method: 'DELETE' });
  }

  // A payment to a supplier on an invoice by bank, on its own day.
  async addInvoicePayment(id: string, payment: { amount: number; date: string; method: 'cash' | 'bank_transfer' | 'card' }): Promise<Invoice> {
    return this.fetch(`/invoices/${id}/payments`, { method: 'POST', body: JSON.stringify(payment) });
  }

  async deleteInvoicePayment(id: string, paymentId: string): Promise<Invoice> {
    return this.fetch(`/invoices/${id}/payments/${paymentId}`, { method: 'DELETE' });
  }

  getBillingDocumentPdfUrl(id: string): string {
    return `/api/billing-documents/${id}/pdf`;
  }

  // Statistics
  async getSummary(params?: { start_date?: string; end_date?: string }): Promise<Summary> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/statistics/summary${query ? `?${query}` : ''}`);
  }

  // A calendar period's revenue and expenses, by day (by month past two
  // months), only the days that have happened.
  async getChartData(range: { start_date: string; end_date: string }): Promise<ChartDataPoint[]> {
    return this.fetch(`/statistics/chart-data?start_date=${range.start_date}&end_date=${range.end_date}`);
  }

  // Notification Settings
  async getNotificationSettings(): Promise<NotificationSettings> {
    return this.fetch('/notifications/settings');
  }

  async updateNotificationSettings(settings: {
    daily_push_enabled?: boolean;
    daily_push_hour?: number;
    periodic_enabled?: boolean;
    periodic_dates?: number[];
  }): Promise<NotificationSettings> {
    return this.fetch('/notifications/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    });
  }

  // Company
  async getModules(): Promise<{ modules: BusinessModules; can_edit: boolean }> {
    return this.fetch('/company/modules');
  }

  async updateModules(modules: Partial<BusinessModules>): Promise<{ modules: BusinessModules; can_edit: boolean }> {
    return this.fetch('/company/modules', { method: 'PUT', body: JSON.stringify({ modules }) });
  }

  async scanZReport(images: string[]): Promise<ZReportResult> {
    return this.fetch('/daily-revenue/scan', { method: 'POST', body: JSON.stringify({ image_base64s: images }) });
  }

  async getAccountantPack(month?: string): Promise<AccountantPack> {
    return this.fetch(`/accountant-pack${month ? `?month=${month}` : ''}`);
  }

  async sendAccountantPack(month: string, email?: string): Promise<{ sent_to: string; month: string; size: number }> {
    return this.fetch('/accountant-pack/send', { method: 'POST', body: JSON.stringify({ month, email: email || undefined }) });
  }

  async getBreakEven(): Promise<BreakEven> {
    return this.fetch('/statistics/break-even');
  }

  // A bank statement (Н2): read and matched - nothing is recorded yet.
  async previewBankStatement(asset: PickedFile): Promise<BankStatementPreview> {
    return this.postFile('/bank-statement/preview', asset);
  }

  // The payments the person confirmed, and the closing balance if asked.
  async applyBankStatement(body: BankStatementApply): Promise<BankStatementApplyResult> {
    return this.fetch('/bank-statement/apply', { method: 'POST', body: JSON.stringify(body) });
  }

  // The business's locations (Н11).
  async getLocations(): Promise<BusinessLocation[]> {
    return this.fetch('/locations');
  }

  // Where the viewer works, as their card in the team says - where their forms start.
  async getMyLocation(): Promise<{ location_id: string | null }> {
    return this.fetch('/locations/mine');
  }

  async createLocation(body: { name: string; address?: string | null }): Promise<BusinessLocation> {
    return this.fetch('/locations', { method: 'POST', body: JSON.stringify(body) });
  }

  async updateLocation(id: string, body: { name?: string; address?: string | null; is_active?: boolean }): Promise<BusinessLocation> {
    return this.fetch(`/locations/${id}`, { method: 'PUT', body: JSON.stringify(body) });
  }

  async deleteLocation(id: string): Promise<void> {
    await this.fetch(`/locations/${id}`, { method: 'DELETE' });
  }

  async compareLocations(startDate: string, endDate: string): Promise<LocationComparison> {
    return this.fetch(`/locations/compare?start_date=${startDate}&end_date=${endDate}`);
  }

  // The business's own deadlines (Н10).
  async getDeadlines(): Promise<Deadline[]> {
    return this.fetch('/deadlines');
  }

  async createDeadline(body: DeadlineInput): Promise<Deadline> {
    return this.fetch('/deadlines', { method: 'POST', body: JSON.stringify(body) });
  }

  async updateDeadline(id: string, body: DeadlineInput): Promise<Deadline> {
    return this.fetch(`/deadlines/${id}`, { method: 'PUT', body: JSON.stringify(body) });
  }

  // Done for this date: a repeating one moves to its next date.
  async markDeadlineDone(id: string, dueDate: string): Promise<Deadline> {
    return this.fetch(`/deadlines/${id}/done`, { method: 'POST', body: JSON.stringify({ due_date: dueDate }) });
  }

  async deleteDeadline(id: string): Promise<void> {
    await this.fetch(`/deadlines/${id}`, { method: 'DELETE' });
  }

  // The business's own selling prices and their margin (Н8).
  async getPriceList(): Promise<PriceList> {
    return this.fetch('/price-list');
  }

  async createPriceEntry(body: PriceEntryInput): Promise<PriceListEntry> {
    return this.fetch('/price-list', { method: 'POST', body: JSON.stringify(body) });
  }

  async updatePriceEntry(id: string, body: PriceEntryInput): Promise<PriceListEntry> {
    return this.fetch(`/price-list/${id}`, { method: 'PUT', body: JSON.stringify(body) });
  }

  // The price stays: the margin it leaves now becomes the measure.
  async keepPrice(id: string): Promise<PriceListEntry> {
    return this.fetch(`/price-list/${id}/keep`, { method: 'POST' });
  }

  async deletePriceEntry(id: string): Promise<void> {
    await this.fetch(`/price-list/${id}`, { method: 'DELETE' });
  }

  async getPurchaseItems(q: string): Promise<PurchaseItem[]> {
    return this.fetch(`/price-list/purchase-items?q=${encodeURIComponent(q)}`);
  }

  async getSoldItems(): Promise<SoldItem[]> {
    return this.fetch('/price-list/sold-items');
  }

  // Payment reminders to customers (Н6): suggested, sent one at a time.
  async getPaymentReminders(): Promise<PaymentReminders> {
    return this.fetch('/payment-reminders');
  }

  async sendPaymentReminder(
    receivableId: string,
    body: { stage: ReminderStage | 'manual'; email: string; subject: string; message: string },
  ): Promise<{ sent: boolean; to: string; stage: string; attached: boolean }> {
    return this.fetch(`/payment-reminders/${receivableId}/send`, { method: 'POST', body: JSON.stringify(body) });
  }

  // A stage put off, or done another way (a call, a message).
  async recordPaymentReminder(receivableId: string, stage: ReminderStage, action: 'skipped' | 'sent_other'): Promise<void> {
    await this.fetch(`/payment-reminders/${receivableId}/record`, { method: 'POST', body: JSON.stringify({ stage, action }) });
  }

  // Invoices that repeat every month (Н7).
  async getRecurringInvoices(): Promise<RecurringInvoice[]> {
    return this.fetch('/recurring-invoices');
  }

  async createRecurringInvoice(body: RecurringInvoiceInput): Promise<RecurringInvoice> {
    return this.fetch('/recurring-invoices', { method: 'POST', body: JSON.stringify(body) });
  }

  async updateRecurringInvoice(id: string, body: RecurringInvoiceInput): Promise<RecurringInvoice> {
    return this.fetch(`/recurring-invoices/${id}`, { method: 'PUT', body: JSON.stringify(body) });
  }

  async deleteRecurringInvoice(id: string): Promise<void> {
    await this.fetch(`/recurring-invoices/${id}`, { method: 'DELETE' });
  }

  async issueRecurringInvoice(id: string): Promise<{ document: BillingDocument; template: RecurringInvoice }> {
    return this.fetch(`/recurring-invoices/${id}/issue`, { method: 'POST' });
  }

  async getCashFlow(days = 30): Promise<CashFlow> {
    return this.fetch(`/cash-flow?days=${days}`);
  }

  async setCashPosition(cash: number, bank: number): Promise<{ id: string; date: string; cash: number; bank: number }> {
    return this.fetch('/cash-flow/position', { method: 'POST', body: JSON.stringify({ cash, bank }) });
  }

  async setCashFlowSettings(payDay: number | null): Promise<{ pay_day: number | null }> {
    return this.fetch('/cash-flow/settings', { method: 'PUT', body: JSON.stringify({ pay_day: payDay }) });
  }

  async getBillingOverview(startDate?: string, endDate?: string): Promise<BillingOverview> {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    const query = params.toString();
    return this.fetch(`/billing-documents/overview${query ? `?${query}` : ''}`);
  }

  async getCompany(): Promise<Company | null> {
    return this.fetch('/company');
  }

  async createOrUpdateCompany(company: {
    name: string;
    eik: string;
    vat_number?: string;
    mol?: string;
    address?: string;
    city?: string;
    phone?: string;
    email?: string;
    bank_name?: string;
    bank_iban?: string;
    vat_registered?: boolean;
    // null: back to the law's rate.
    profit_tax_percent?: number | null;
  }): Promise<Company> {
    return this.fetch('/company', {
      method: 'POST',
      body: JSON.stringify(company),
    });
  }

  // Creates a brand new company owned by the current user, in addition to
  // whichever one(s) they already have - unlike createOrUpdateCompany,
  // which only ever edits the current one. Switches the user into it.
  async createAdditionalCompany(company: { name: string; eik: string }): Promise<Company> {
    return this.fetch('/companies', {
      method: 'POST',
      body: JSON.stringify(company),
    });
  }

  async getGettingStarted(): Promise<GettingStarted> {
    return this.fetch('/company/getting-started');
  }

  // Everything Home shows, in one request (Л14).
  async getHome(params: { start_date: string; end_date: string; with_billing: boolean; language?: string }): Promise<HomeData> {
    const query = new URLSearchParams({
      start_date: params.start_date, end_date: params.end_date, with_billing: String(params.with_billing),
      language: params.language || 'bg',
    });
    return this.fetch(`/home?${query.toString()}`);
  }

  // The day card on its own - for whoever has no Home (Team shows it).
  async getDayCard(language: string): Promise<DayCardData> {
    return this.fetch(`/day-card?language=${language === 'en' ? 'en' : 'bg'}`);
  }

  // The weather where the business is, from this device - rounded to about
  // a kilometre before it leaves it.
  async setWeatherPlace(lat: number, lon: number): Promise<{ lat: number; lon: number; name: string | null }> {
    return this.fetch('/company/weather-place', { method: 'PUT', body: JSON.stringify({ lat, lon }) });
  }

  // One's own birthday: "MM-DD", day and month only; null takes it away.
  async getMyBirthday(): Promise<{ birthday: string | null }> {
    return this.fetch('/auth/me/birthday');
  }

  async setMyBirthday(birthday: string | null): Promise<{ birthday: string | null }> {
    return this.fetch('/auth/me/birthday', { method: 'PUT', body: JSON.stringify({ birthday }) });
  }

  // Whether the app greets birthdays and reminds of holidays in the team chat.
  async getTeamMoments(): Promise<{ birthdays: boolean; holidays: boolean }> {
    return this.fetch('/company/team-moments');
  }

  async setTeamMoments(changes: { birthdays?: boolean; holidays?: boolean }): Promise<{ birthdays: boolean; holidays: boolean }> {
    return this.fetch('/company/team-moments', { method: 'PUT', body: JSON.stringify(changes) });
  }

  async updateCompany(company: Partial<Company>): Promise<Company> {
    return this.fetch('/company', {
      method: 'PUT',
      body: JSON.stringify(company),
    });
  }

  // Closed days - the weekly pattern itself lives on Company.closed_weekdays
  // (set via updateCompany), these cover the one-off calendar exceptions.
  async getClosedDateExceptions(): Promise<ClosedDateException[]> {
    return this.fetch('/company/closed-date-exceptions');
  }

  async upsertClosedDateException(params: { date: string; closed: boolean; label?: string }): Promise<ClosedDateException> {
    return this.fetch('/company/closed-date-exceptions', {
      method: 'PUT',
      body: JSON.stringify(params),
    });
  }

  async deleteClosedDateException(date: string): Promise<{ message: string }> {
    return this.fetch(`/company/closed-date-exceptions/${date}`, {
      method: 'DELETE',
    });
  }

  async getOpenDaysCount(startDate: string, endDate: string): Promise<{ open_days: number; closed_days: number; total_days: number }> {
    return this.fetch(`/company/open-days-count?start_date=${startDate}&end_date=${endDate}`);
  }

  // Backup
  async createBackup(): Promise<any> {
    return this.fetch('/backup/create', {
      method: 'POST',
    });
  }

  async getBackupStatus(): Promise<{
    has_backup: boolean;
    last_backup_date: string | null;
    file_name?: string;
    statistics?: { invoices: number; revenues: number; expenses: number };
    // A copy by email every month, and whether email is set up at all.
    monthly_email?: boolean;
    email_available?: boolean;
    // The emailed file is locked with a password the owner chose (P1-3).
    email_password_set?: boolean;
    // The daily backup outside the database, when a file storage is set up.
    daily?: { enabled: boolean; keep_days: number; last_day: string | null };
  }> {
    return this.fetch('/backup/status');
  }

  // On/off; a password the first time (and to change it).
  async setMonthlyBackupEmail(monthlyEmail: boolean, password?: string): Promise<{ monthly_email: boolean; password_set: boolean }> {
    return this.fetch('/backup/settings', {
      method: 'PUT',
      body: JSON.stringify(password ? { monthly_email: monthlyEmail, password } : { monthly_email: monthlyEmail }),
    });
  }

  async getDailyBackups(): Promise<{ enabled: boolean; keep_days: number; days: { day: string; size_bytes: number }[] }> {
    return this.fetch('/backup/daily');
  }

  async getDailyBackup(day: string): Promise<any> {
    return this.fetch(`/backup/daily/${day}`);
  }

  async restoreDailyBackup(day: string): Promise<BackupRestoreResult> {
    return this.fetch(`/backup/daily/${day}/restore`, { method: 'POST' });
  }

  // A backup file as it is - plain, gzip-ed, or the emailed one locked
  // with the password.
  async restoreBackupFile(fileBase64: string, password?: string): Promise<BackupRestoreResult> {
    return this.fetch('/backup/restore-file', {
      method: 'POST',
      body: JSON.stringify(password ? { file_base64: fileBase64, password } : { file_base64: fileBase64 }),
    });
  }

  async listBackups(): Promise<{ backups: any[] }> {
    return this.fetch('/backup/list');
  }

  async restoreBackup(backupData: any): Promise<BackupRestoreResult> {
    return this.fetch('/backup/restore', {
      method: 'POST',
      body: JSON.stringify(backupData),
    });
  }

  // Revenue by date
  // The day - or, in a business with locations, the part of the location
  // named (none: what no location holds) - as a save would replace it.
  async getRevenueByDate(date: string, locationId?: string | null): Promise<{
    date: string;
    fiscal_revenue: number;
    pocket_money: number;
    card_revenue: number;
    vat_rate_percent: number;
    vat_groups?: VatGroupAmount[];
  }> {
    return this.fetch(`/daily-revenue/by-date/${date}${locationId ? `?location_id=${encodeURIComponent(locationId)}` : ''}`);
  }

  async getTodayRevenue(): Promise<{
    date: string;
    fiscal_revenue: number;
    pocket_money: number;
  }> {
    return this.fetch('/daily-revenue/today');
  }

  // Supplier statistics
  async getSupplierStatistics(params?: {
    start_date?: string;
    end_date?: string;
  }): Promise<any> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/statistics/suppliers${query ? `?${query}` : ''}`);
  }

  async getSingleSupplierStats(supplierName: string, params?: {
    start_date?: string;
    end_date?: string;
  }): Promise<any> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/statistics/supplier/${encodeURIComponent(supplierName)}${query ? `?${query}` : ''}`);
  }

  // Advanced Supplier Statistics
  async getSupplierOverview(params?: {
    start_date?: string;
    end_date?: string;
  }): Promise<any> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/statistics/suppliers${query ? `?${query}` : ''}`);
  }

  async getSupplierDetailed(
    supplierName: string,
    params?: { start_date?: string; end_date?: string; group_by?: 'day' | 'week' | 'month' | 'year' },
  ): Promise<any> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    if (params?.group_by) queryParams.set('group_by', params.group_by);
    const query = queryParams.toString();
    return this.fetch(`/statistics/supplier/${encodeURIComponent(supplierName)}/detailed${query ? `?${query}` : ''}`);
  }

  async compareSuppliers(supplierNames: string[], params?: {
    start_date?: string;
    end_date?: string;
  }): Promise<any> {
    const queryParams = new URLSearchParams();
    queryParams.set('suppliers', supplierNames.join(','));
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    return this.fetch(`/statistics/suppliers/compare?${queryParams.toString()}`);
  }

  // Item Price Tracking
  async getPriceAlerts(status?: string, invoiceId?: string): Promise<{
    alerts: any[];
    total: number;
    unread_count: number;
  }> {
    const queryParams = new URLSearchParams();
    if (status) queryParams.set('status', status);
    if (invoiceId) queryParams.set('invoice_id', invoiceId);
    const query = queryParams.toString();
    return this.fetch(`/items/price-alerts${query ? `?${query}` : ''}`);
  }

  // Scan review: what each recognized line would raise once saved (a
  // "pack of N?" question or a real price change with its EUR/month) -
  // writes nothing.
  async checkItemPrices(
    supplier: string,
    items: { name: string; quantity: number; unit: string; unit_price: number }[],
  ): Promise<{ hints: ItemPriceHint[] }> {
    return this.fetch('/items/price-check', {
      method: 'POST',
      body: JSON.stringify({ supplier, items }),
    });
  }

  async checkInvoiceDraft(draft: {
    amount_without_vat: number;
    vat_amount: number;
    total_amount: number;
    items: { name: string; quantity: number; unit_price: number; printed_total: number | null }[];
  }): Promise<InvoiceDraftCheck> {
    return this.fetch('/invoices/draft-check', {
      method: 'POST',
      body: JSON.stringify(draft),
    });
  }

  async updatePriceAlert(alertId: string, status: 'read' | 'dismissed'): Promise<{ message: string }> {
    return this.fetch(`/items/price-alerts/${alertId}`, {
      method: 'PUT',
      body: JSON.stringify({ status }),
    });
  }

  async getPriceAlertSettings(): Promise<{
    threshold_percent: number;
    min_monthly_impact: number;
    alert_on_decrease: boolean;
    enabled: boolean;
  }> {
    return this.fetch('/items/price-alert-settings');
  }

  async updatePriceAlertSettings(settings: {
    threshold_percent?: number;
    min_monthly_impact?: number;
    alert_on_decrease?: boolean;
    enabled?: boolean;
  }): Promise<{ message: string }> {
    return this.fetch('/items/price-alert-settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    });
  }

  async getPriceAlertMutes(): Promise<{ mutes: { id: string; item_name: string; supplier: string }[] }> {
    return this.fetch('/items/price-alert-mutes');
  }

  async createPriceAlertMute(itemName: string, supplier: string): Promise<{ mute: { id: string } }> {
    return this.fetch('/items/price-alert-mutes', {
      method: 'POST',
      body: JSON.stringify({ item_name: itemName, supplier }),
    });
  }

  async deletePriceAlertMute(muteId: string): Promise<{ message: string }> {
    return this.fetch(`/items/price-alert-mutes/${muteId}`, { method: 'DELETE' });
  }

  async getPriceInflation(startDate: string, endDate: string): Promise<{
    period: { start_date: string; end_date: string };
    overall_change_percent: number;
    items_compared: number;
    total_weighted_spend: number;
    items: any[];
  }> {
    const queryParams = new URLSearchParams({ start_date: startDate, end_date: endDate });
    return this.fetch(`/items/price-inflation?${queryParams.toString()}`);
  }

  // Финансово здраве: the checks this viewer's rights reach.
  async getFinancialHealth(): Promise<FinancialHealth> {
    return this.fetch('/financial-health');
  }

  // „Моите пари“: each person's own money. The PIN, when they set one,
  // travels with every call (src/utils/myMoneyPin).
  private myMoneyHeaders(pin: string | null): Record<string, string> {
    return pin ? { 'X-My-Money-Pin': pin } : {};
  }

  async getMyMoney(pin: string | null): Promise<MyMoneyView> {
    return this.fetch('/my-money', { headers: this.myMoneyHeaders(pin) });
  }

  async saveMyMoneyPlan(plan: MyMoneyPlanInput, pin: string | null): Promise<MyMoneyView> {
    return this.fetch('/my-money/plan', { method: 'PUT', body: JSON.stringify(plan), headers: this.myMoneyHeaders(pin) });
  }

  async addMyMoneyEntry(
    entry: { amount: number; kind: MyMoneyEntryKind; envelope?: string | null; goal?: string | null; note?: string | null; date?: string },
    pin: string | null,
  ): Promise<MyMoneyEntry> {
    return this.fetch('/my-money/entries', { method: 'POST', body: JSON.stringify(entry), headers: this.myMoneyHeaders(pin) });
  }

  async deleteMyMoneyEntry(id: string, pin: string | null): Promise<void> {
    await this.fetch(`/my-money/entries/${encodeURIComponent(id)}`, { method: 'DELETE', headers: this.myMoneyHeaders(pin) });
  }

  async getMyMoneyReview(pin: string | null): Promise<MyMoneyReview> {
    return this.fetch('/my-money/review', { headers: this.myMoneyHeaders(pin) });
  }

  async markMyMoneyLessonSeen(key: string, pin: string | null): Promise<void> {
    await this.fetch(`/my-money/lessons/${encodeURIComponent(key)}/seen`, { method: 'POST', headers: this.myMoneyHeaders(pin) });
  }

  async setMyMoneyPin(newPin: string | null, pin: string | null): Promise<{ pin: boolean }> {
    return this.fetch('/my-money/pin', { method: 'PUT', body: JSON.stringify({ pin: newPin }), headers: this.myMoneyHeaders(pin) });
  }

  async forgotMyMoneyPin(): Promise<{ pin: boolean }> {
    return this.fetch('/my-money/pin/forgot', { method: 'POST' });
  }

  async exportMyMoney(pin: string | null): Promise<Record<string, unknown>> {
    return this.fetch('/my-money/export', { headers: this.myMoneyHeaders(pin) });
  }

  async deleteMyMoney(pin: string | null): Promise<void> {
    await this.fetch('/my-money', { method: 'DELETE', headers: this.myMoneyHeaders(pin) });
  }

  // The owner's choice: whether people see their own pay in „Моите пари“.
  async setMyMoneyPayVisible(visible: boolean): Promise<{ visible: boolean }> {
    return this.fetch('/company/my-money-pay', { method: 'PUT', body: JSON.stringify({ visible }) });
  }

  // Брак и наличности: write-offs and stock counts.
  async getWriteOffs(): Promise<WriteOff[]> {
    return this.fetch('/write-offs');
  }

  async createWriteOff(record: { date: string; item_name: string; quantity: number; unit: string; value: number; reason: string; unit_price?: number | null }): Promise<WriteOff> {
    return this.fetch('/write-offs', { method: 'POST', body: JSON.stringify(record) });
  }

  async deleteWriteOff(id: string): Promise<{ message: string }> {
    return this.fetch(`/write-offs/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }

  async getStockCounts(): Promise<StockCount[]> {
    return this.fetch('/stock-counts');
  }

  async createStockCount(record: { date: string; value: number; note?: string | null; lines?: StockLine[] }): Promise<StockCount> {
    return this.fetch('/stock-counts', { method: 'POST', body: JSON.stringify(record) });
  }

  async deleteStockCount(id: string): Promise<{ message: string }> {
    return this.fetch(`/stock-counts/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }

  async getItemPriceHistory(itemName: string, supplier?: string): Promise<{
    item_name: string;
    history: any[];
    statistics: {
      avg_price: number;
      min_price: number;
      max_price: number;
      std_dev: number;
      trend_percent: number;
      // The first purchase against the last, in the item's main unit;
      // null when it was bought once in it.
      price_change_percent?: number | null;
      first_price?: number | null;
      last_price?: number | null;
      price_unit?: string | null;
      first_date?: string | null;
      last_date?: string | null;
      total_records: number;
    };
  }> {
    const query = supplier ? `?supplier=${encodeURIComponent(supplier)}` : '';
    return this.fetch(`/items/price-history/${encodeURIComponent(itemName)}${query}`);
  }

  async getItemStatistics(params?: {
    start_date?: string;
    end_date?: string;
    top_n?: number;
  }): Promise<any> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    if (params?.top_n) queryParams.set('top_n', params.top_n.toString());
    const query = queryParams.toString();
    return this.fetch(`/statistics/items${query ? `?${query}` : ''}`);
  }

  // The ordering plan: by supplier, what to order now, soon or not yet;
  // apart, the items long not bought (asked about, never ordered).
  async getReorderPlan(): Promise<ReorderPlan> {
    return this.fetch('/items/reorder-plan');
  }

  // "Поръчано": out of "to order" for everyone until their invoice comes.
  async markReorderOrdered(itemKeys: string[]): Promise<{ ordered: number; order_ids: string[] }> {
    return this.fetch('/items/reorder-plan/ordered', { method: 'POST', body: JSON.stringify({ item_keys: itemKeys }) });
  }

  // Taken back: the marks and the orders they made (not learned from).
  async undoReorderOrdered(itemKeys: string[], orderIds?: string[]): Promise<{ undone: number }> {
    return this.fetch('/items/reorder-plan/ordered/undo', {
      method: 'POST',
      body: JSON.stringify({ item_keys: itemKeys, order_ids: orderIds }),
    });
  }

  // "No longer used": out of the plan until bought again.
  async hideFromReorderPlan(itemKey: string): Promise<{ hidden: string }> {
    return this.fetch('/items/reorder-plan/hide', { method: 'POST', body: JSON.stringify({ item_key: itemKey }) });
  }

  // Average revenue per weekday over the trailing 8 weeks, plus (when a
  // clear pattern exists) a suggestion naming the one weekday that
  // consistently underperforms the rest.
  async getWeekdayRevenuePattern(): Promise<{
    weekdays: WeekdayRevenueStat[];
    weak_day_suggestion: WeakDaySuggestion | null;
  }> {
    return this.fetch('/statistics/weekday-revenue');
  }

  // Revenue per scheduled labor-hour by weekday, plus (when a clear
  // mismatch exists) a suggestion to move hours from the weekday earning
  // least per staffed hour toward the one earning most.
  async getStaffingEfficiency(): Promise<{
    weekdays: StaffingEfficiencyStat[];
    rebalance_suggestion: StaffingRebalanceSuggestion | null;
  }> {
    return this.fetch('/statistics/staffing-efficiency');
  }

  async getItemBySupplier(itemName: string): Promise<{
    item_name: string;
    suppliers: any[];
    recommendation: {
      best_supplier: string;
      avg_price: number;
      avg_base_price?: number | null;
      base_unit?: string | null;
      // 'base_unit' when suppliers were compared per kg / l / piece.
      compared_per?: 'base_unit' | 'unit';
      potential_savings_percent: number;
    } | null;
    sizes?: ItemOtherSize[];
  }> {
    return this.fetch(`/statistics/items/${encodeURIComponent(itemName)}/by-supplier`);
  }

  // The owner's word on what is one product: "same" joins two names (a
  // misspelling the matching missed), "different" splits a wrong join and
  // keeps them apart from then on. Pack sizes are never "the same".
  async getRelatedItems(itemName: string): Promise<RelatedItems> {
    return this.fetch(`/items/catalog/related?item_name=${encodeURIComponent(itemName)}`);
  }

  async markItemsSame(itemName: string, otherName: string): Promise<{ canonical_name: string; variants: string[] }> {
    return this.fetch('/items/catalog/same', {
      method: 'POST',
      body: JSON.stringify({ item_name: itemName, other_name: otherName }),
    });
  }

  async markItemsDifferent(itemName: string, otherName: string): Promise<{ separated: boolean; rows_moved: number }> {
    return this.fetch('/items/catalog/different', {
      method: 'POST',
      body: JSON.stringify({ item_name: itemName, other_name: otherName }),
    });
  }

  // AI Item Merging
  async triggerAiMerge(): Promise<{
    merged_groups: Array<{ canonical_name: string; variants: string[] }>;
    total_merged: number;
    message: string;
  }> {
    return this.fetch('/items/ai-merge', { method: 'POST' });
  }

  async getMergeMappings(): Promise<{
    mappings: Array<{
      canonical_name: string;
      display_name: string;
      variants: string[];
    }>;
  }> {
    return this.fetch('/items/merge-mappings');
  }

  async deleteMergeMapping(canonicalName: string): Promise<{ message: string }> {
    return this.fetch(`/items/merge-mappings/${encodeURIComponent(canonicalName)}`, { method: 'DELETE' });
  }

  async getMergedItemStatistics(params?: { start_date?: string; end_date?: string; top_n?: number }): Promise<{
    totals: { total_items: number; total_value: number; unique_items: number; merged_items: number };
    top_by_quantity: any[];
    top_by_value: any[];
    merge_applied: boolean;
    merge_groups_count: number;
  }> {
    const queryParams = new URLSearchParams();
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    if (params?.top_n) queryParams.set('top_n', params.top_n.toString());
    const query = queryParams.toString();
    return this.fetch(`/statistics/items/merged${query ? `?${query}` : ''}`);
  }

  // Budget API
  async getBudgetStatus(): Promise<any> {
    return this.fetch('/budget/status');
  }

  async getBudgets(): Promise<{ budgets: any[] }> {
    return this.fetch('/budget');
  }

  async createBudget(budget: { month: string; expense_limit: number; alert_threshold: number }): Promise<{ message: string }> {
    return this.fetch('/budget', {
      method: 'POST',
      body: JSON.stringify(budget),
    });
  }

  // "Ask your own numbers" chat (Module 4 Finding #3) - answers only from
  // this company's own stored data, never a general chatbot.
  async askMyNumbers(question: string, history: BusinessChatHistoryTurn[] = [], language: 'bg' | 'en' = 'bg'): Promise<BusinessChatResponse> {
    return this.fetch('/ai/ask-my-numbers', {
      method: 'POST',
      body: JSON.stringify({ question, history, language }),
    });
  }

  // Proactive Second Brain engine (Module 11 Finding #1) - one ranked
  // signal list over forecast/price-alert/scan-credit/budget/reorder/
  // receivables, feeding the Home morning-briefing card.
  // Written in the app's language.
  async getProactiveSignals(language: string): Promise<{ signals: ProactiveSignal[] }> {
    return this.fetch(`/proactive/signals?lang=${language === 'en' ? 'en' : 'bg'}`);
  }

  // Marks several unpaid invoices fully paid at once (the "these overdue
  // invoices look paid" question on Home).
  async markInvoicesPaid(invoiceIds: string[]): Promise<{ updated: number }> {
    return this.fetch('/invoices/mark-paid', {
      method: 'POST',
      body: JSON.stringify({ invoice_ids: invoiceIds }),
    });
  }

  // Remembers "snooze" / "done" (and the reorder question's answer) for a
  // Home signal, so it doesn't come back every day unchanged.
  async updateSignalState(body: {
    key: string;
    fingerprint: string;
    action: ProactiveSignalAction;
    item_key?: string;
  }): Promise<{ ok: boolean }> {
    return this.fetch('/proactive/signals/state', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  }

  // Recurring Expenses
  async getRecurringExpenses(): Promise<RecurringOverview> {
    return this.fetch('/recurring-expenses');
  }

  async createRecurringExpense(expense: RecurringExpenseInput): Promise<{ message: string; id: string }> {
    return this.fetch('/recurring-expenses', {
      method: 'POST',
      body: JSON.stringify(expense),
    });
  }

  async updateRecurringExpense(id: string, changes: Partial<RecurringExpenseInput>): Promise<{ recurring_expense: RecurringExpense }> {
    return this.fetch(`/recurring-expenses/${id}`, {
      method: 'PUT',
      body: JSON.stringify(changes),
    });
  }

  // A month of a recurring expense: paid - record it (the amount paid, when
  // it differs), skip it, or answer "is this it?" about a look-alike record.
  async recordRecurringMonth(id: string, month: string, amount?: number): Promise<{ occurrence: RecurringOccurrence }> {
    return this.fetch(`/recurring-expenses/${id}/months/${month}/record`, {
      method: 'POST',
      body: JSON.stringify(amount ? { amount } : {}),
    });
  }

  async skipRecurringMonth(id: string, month: string, skip: boolean = true): Promise<{ occurrence: RecurringOccurrence }> {
    return this.fetch(`/recurring-expenses/${id}/months/${month}/${skip ? 'skip' : 'unskip'}`, { method: 'POST' });
  }

  async answerRecurringMatch(
    id: string, month: string, answer: { source: 'expense' | 'invoice'; id: string; same: boolean },
  ): Promise<{ occurrence: RecurringOccurrence }> {
    return this.fetch(`/recurring-expenses/${id}/months/${month}/match`, {
      method: 'POST',
      body: JSON.stringify(answer),
    });
  }

  async deleteRecurringExpense(id: string): Promise<{ message: string }> {
    return this.fetch(`/recurring-expenses/${id}`, { method: 'DELETE' });
  }

  // Forecast API
  async getExpenseForecast(monthsAhead: number = 3, range?: ForecastRange): Promise<any> {
    return this.fetch(`/forecast/expenses?months_ahead=${monthsAhead}${forecastRangeQuery(range)}`);
  }

  async getRevenueForecast(monthsAhead: number = 3, range?: ForecastRange): Promise<any> {
    return this.fetch(`/forecast/revenue?months_ahead=${monthsAhead}${forecastRangeQuery(range)}`);
  }

  // Audit Logs
  async getAuditLogs(params?: { action?: string; entity_type?: string; search?: string; limit?: number }): Promise<{ logs: any[] }> {
    const queryParams = new URLSearchParams();
    if (params?.action) queryParams.set('action', params.action);
    if (params?.entity_type) queryParams.set('entity_type', params.entity_type);
    if (params?.search) queryParams.set('search', params.search);
    if (params?.limit) queryParams.set('limit', params.limit.toString());
    const query = queryParams.toString();
    return this.fetch(`/audit-logs${query ? `?${query}` : ''}`);
  }

  async restoreAuditLogEntry(logId: string): Promise<{ message: string }> {
    return this.fetch(`/audit-logs/${logId}/restore`, { method: 'POST' });
  }

  // Personal Expenses (Owner only)
  async getPersonalExpenses(params?: { month?: number; year?: number; expense_type?: string; category?: string }): Promise<{ personal_expenses: PersonalExpense[] }> {
    const queryParams = new URLSearchParams();
    if (params?.month) queryParams.set('month', params.month.toString());
    if (params?.year) queryParams.set('year', params.year.toString());
    if (params?.expense_type) queryParams.set('expense_type', params.expense_type);
    if (params?.category) queryParams.set('category', params.category);
    const query = queryParams.toString();
    return this.fetch(`/personal-expenses${query ? `?${query}` : ''}`);
  }

  async createPersonalExpense(expense: {
    amount: number;
    description: string;
    expense_type: string;
    category: string;
    period_month: number;
    period_year: number;
    supplier_id?: string;
    project_name?: string;
    notes?: string;
  }): Promise<{ message: string; id: string }> {
    return this.fetch('/personal-expenses', {
      method: 'POST',
      body: JSON.stringify(expense),
    });
  }

  async deletePersonalExpense(id: string): Promise<{ message: string }> {
    return this.fetch(`/personal-expenses/${id}`, { method: 'DELETE' });
  }

  // Personal Wallet (Лично тефтерче) - gated on its own 3-tier permission,
  // separate from the business-investment tracking above.
  async getPersonalWalletEntries(params?: { category?: string; start_date?: string; end_date?: string }): Promise<{ entries: PersonalWalletEntry[] }> {
    const queryParams = new URLSearchParams();
    if (params?.category) queryParams.set('category', params.category);
    if (params?.start_date) queryParams.set('start_date', params.start_date);
    if (params?.end_date) queryParams.set('end_date', params.end_date);
    const query = queryParams.toString();
    return this.fetch(`/personal-wallet/entries${query ? `?${query}` : ''}`);
  }

  async createPersonalWalletEntry(entry: {
    category: PersonalWalletCategory;
    description: string;
    amount: number;
    date: string;
    is_recurring?: boolean;
    next_due_date?: string;
    recurring_until?: string | null;
    notes?: string;
  }): Promise<{ message: string; id: string }> {
    return this.fetch('/personal-wallet/entries', { method: 'POST', body: JSON.stringify(entry) });
  }

  async updatePersonalWalletEntry(id: string, update: Partial<{
    category: PersonalWalletCategory;
    description: string;
    amount: number;
    date: string;
    is_recurring: boolean;
    next_due_date: string | null;
    recurring_until: string | null;
    notes: string;
  }>): Promise<PersonalWalletEntry> {
    return this.fetch(`/personal-wallet/entries/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async deletePersonalWalletEntry(id: string): Promise<{ message: string }> {
    return this.fetch(`/personal-wallet/entries/${id}`, { method: 'DELETE' });
  }

  async getPersonalWalletSummary(): Promise<PersonalWalletSummary> {
    return this.fetch('/personal-wallet/summary');
  }

  async getPersonalWalletSettings(): Promise<{ alert_threshold_percent: number }> {
    return this.fetch('/personal-wallet/settings');
  }

  async updatePersonalWalletSettings(alert_threshold_percent: number): Promise<{ alert_threshold_percent: number }> {
    return this.fetch('/personal-wallet/settings', { method: 'PUT', body: JSON.stringify({ alert_threshold_percent }) });
  }

  // ROI Analysis (Owner only)
  async getROIAnalysis(params?: { month?: number; year?: number; language?: 'bg' | 'en' }): Promise<{
    period: { month: number; year: number };
    total_personal_investment: number;
    total_revenue: number;
    total_profit: number | null;
    roi_percent: number | null;
    is_profitable: boolean | null;
    investment_covered: boolean | null;
    ai_insights: string[];
    analysis: RoiAnalysisDetail | null;
  }> {
    const queryParams = new URLSearchParams();
    if (params?.month) queryParams.set('month', params.month.toString());
    if (params?.year) queryParams.set('year', params.year.toString());
    queryParams.set('language', params?.language || 'bg');
    const query = queryParams.toString();
    return this.fetch(`/roi/analysis${query ? `?${query}` : ''}`);
  }

  // generate=false only returns advice already kept for the current numbers.
  async getRoiAdvice(params: { month: number; year: number; language: 'bg' | 'en'; generate: boolean }): Promise<RoiAdviceResponse> {
    const query = new URLSearchParams({
      month: String(params.month),
      year: String(params.year),
      language: params.language,
      generate: String(params.generate),
    });
    return this.fetch(`/roi/advice?${query.toString()}`);
  }

  async getROITrend(months: number = 6): Promise<{ trend: any[]; months: number }> {
    return this.fetch(`/roi/trend?months=${months}`);
  }

  // Payroll / Ведомост за заплати
  async getEmployees(activeOnly?: boolean): Promise<Employee[]> {
    const query = activeOnly ? '?active_only=true' : '';
    return this.fetch(`/employees${query}`);
  }

  async createEmployee(employee: EmployeeCreate): Promise<Employee> {
    return this.fetch('/employees', { method: 'POST', body: JSON.stringify(employee) });
  }

  async updateEmployee(id: string, update: Partial<EmployeeCreate & { active: boolean; birthday: string | null }>): Promise<Employee> {
    return this.fetch(`/employees/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  // A card and an account of the team that are the same person, made one.
  async joinEmployeeAccount(id: string, userId: string): Promise<{ ok: boolean }> {
    return this.fetch(`/employees/${id}/account`, { method: 'POST', body: JSON.stringify({ user_id: userId }) });
  }

  async deleteEmployee(id: string): Promise<void> {
    await this.fetch(`/employees/${id}`, { method: 'DELETE' });
  }

  async getPayrollRates(): Promise<PayrollRates> {
    return this.fetch('/payroll/rates');
  }

  // Saved from a month on ("YYYY-MM", this month unless given): a payroll of
  // an earlier month keeps the rates of its own time.
  async updatePayrollRates(rates: Partial<PayrollRateValues> & { effective_from?: string }): Promise<PayrollRates> {
    return this.fetch('/payroll/rates', { method: 'PUT', body: JSON.stringify(rates) });
  }

  async deletePayrollRatesVersion(effectiveFrom: string): Promise<PayrollRates> {
    return this.fetch(`/payroll/rates/${effectiveFrom}`, { method: 'DELETE' });
  }

  async createShift(shift: WorkShiftCreate): Promise<WorkShift> {
    return this.fetch('/schedule/shifts', { method: 'POST', body: JSON.stringify(shift) });
  }

  // The same shift for each person on each day, in one go.
  async createShiftsBulk(body: WorkShiftBulkCreate): Promise<WorkShiftBulkResult> {
    return this.fetch('/schedule/shifts/bulk', { method: 'POST', body: JSON.stringify(body) });
  }

  // One week's shifts into another, day for day ("YYYY-MM-DD" Mondays).
  async copyScheduleWeek(fromStart: string, toStart: string, userIds?: string[]): Promise<ScheduleWeekCopyResult> {
    return this.fetch('/schedule/copy-week', {
      method: 'POST', body: JSON.stringify({ from_start: fromStart, to_start: toStart, user_ids: userIds }),
    });
  }

  // One day of a repeating shift made a shift of its own (to change or
  // remove that day only) - returns it.
  async detachShiftOccurrence(shiftId: string, date: string): Promise<WorkShift> {
    return this.fetch(`/schedule/shifts/${shiftId}/occurrences/${date}/detach`, { method: 'POST' });
  }

  async getShiftOccurrences(start: string, end: string, userId?: string): Promise<{ occurrences: ShiftOccurrence[] }> {
    const query = new URLSearchParams({ start, end });
    if (userId) query.set('user_id', userId);
    return this.fetch(`/schedule/shifts?${query.toString()}`);
  }

  // The shift as saved, and whether its person was told of the change.
  async updateShift(id: string, update: Partial<Omit<WorkShiftCreate, 'user_id'>>): Promise<WorkShiftSaved> {
    return this.fetch(`/schedule/shifts/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async deleteShift(id: string): Promise<{ message: string; notice?: ShiftNoticeResult }> {
    return this.fetch(`/schedule/shifts/${id}`, { method: 'DELETE' });
  }

  // The changes to one's own shifts not seen yet, newest first.
  async getScheduleNotices(): Promise<{ notices: ScheduleNotice[] }> {
    return this.fetch('/schedule/notices');
  }

  // Those shown, seen - one that came after them stays.
  async markScheduleNoticesSeen(ids: string[]): Promise<{ seen: number }> {
    return this.fetch('/schedule/notices/seen', { method: 'POST', body: JSON.stringify({ ids }) });
  }

  async getScheduleSummary(start: string, end: string, userId?: string): Promise<ScheduleSummary> {
    const query = new URLSearchParams({ start, end });
    if (userId) query.set('user_id', userId);
    return this.fetch(`/schedule/summary?${query.toString()}`);
  }

  async adjustShiftOccurrence(shiftId: string, date: string, adjustment: ShiftAdjustmentCreate): Promise<WorkShift> {
    return this.fetch(`/schedule/shifts/${shiftId}/occurrences/${date}/adjustment`, {
      method: 'PUT',
      body: JSON.stringify(adjustment),
    });
  }

  async removeShiftAdjustment(shiftId: string, date: string): Promise<void> {
    await this.fetch(`/schedule/shifts/${shiftId}/occurrences/${date}/adjustment`, { method: 'DELETE' });
  }

  async createSchedulePayment(payment: SchedulePaymentCreate): Promise<SchedulePayment> {
    return this.fetch('/schedule/payments', { method: 'POST', body: JSON.stringify(payment) });
  }

  async getSchedulePayments(start: string, end: string, userId?: string): Promise<{ payments: SchedulePayment[] }> {
    const query = new URLSearchParams({ start, end });
    if (userId) query.set('user_id', userId);
    return this.fetch(`/schedule/payments?${query.toString()}`);
  }

  async deleteSchedulePayment(id: string): Promise<void> {
    await this.fetch(`/schedule/payments/${id}`, { method: 'DELETE' });
  }

  async setPayrollEntryCountedInExpenses(entryId: string, counted: boolean): Promise<{ counted_in_expenses: boolean }> {
    return this.fetch(`/payroll/${entryId}/counted-in-expenses`, {
      method: 'PUT',
      body: JSON.stringify({ counted_in_expenses: counted }),
    });
  }

  async batchPay(payload: BatchPayRequest): Promise<{ results: BatchPayResultItem[] }> {
    return this.fetch('/pay-run/batch', { method: 'POST', body: JSON.stringify(payload) });
  }

  async getTeamMemberProfile(userId: string): Promise<TeamMemberProfile> {
    return this.fetch(`/team/members/${encodeURIComponent(userId)}/profile`);
  }

  async getTeamNotes(userId: string): Promise<TeamNotesResponse> {
    return this.fetch(`/team/notes?user_id=${encodeURIComponent(userId)}`);
  }

  async createTeamNote(payload: TeamNoteCreate): Promise<TeamNote> {
    return this.fetch('/team/notes', { method: 'POST', body: JSON.stringify(payload) });
  }

  async deleteTeamNote(noteId: string): Promise<{ message: string }> {
    return this.fetch(`/team/notes/${encodeURIComponent(noteId)}`, { method: 'DELETE' });
  }

  async getScheduleLeave(start: string, end: string): Promise<{ leave: ScheduleLeaveEntry[] }> {
    return this.fetch(`/schedule/leave?start=${start}&end=${end}`);
  }

  async previewPayroll(params: { employee_id: string; period_month: number; period_year: number; gross_amount?: number; net_target?: number; hours?: number; bonus_amount?: number }): Promise<PayrollBreakdown> {
    return this.fetch('/payroll/preview', { method: 'POST', body: JSON.stringify(params) });
  }

  async createPayrollEntry(params: { employee_id: string; period_month: number; period_year: number; gross_amount?: number; net_target?: number; hours?: number; bonus_amount?: number; notes?: string; image_base64?: string; confirm_double_pay?: boolean }): Promise<PayrollEntry> {
    return this.fetch('/payroll', { method: 'POST', body: JSON.stringify(params) });
  }

  async getPayrollEntries(params?: { year?: number; month?: number }): Promise<PayrollEntry[]> {
    const queryParams = new URLSearchParams();
    if (params?.year) queryParams.set('year', params.year.toString());
    if (params?.month) queryParams.set('month', params.month.toString());
    const query = queryParams.toString();
    return this.fetch(`/payroll${query ? `?${query}` : ''}`);
  }

  async deletePayrollEntry(id: string): Promise<void> {
    await this.fetch(`/payroll/${id}`, { method: 'DELETE' });
  }

  // Accountant-ведомост PDF import - a file rather than JSON (postFile).
  async previewPayrollImport(asset: PickedFile): Promise<PayrollImportPreviewResponse> {
    return this.postFile('/payroll/import/preview', asset, 'application/pdf');
  }

  async commitPayrollImport(entries: PayrollImportCommitEntry[]): Promise<PayrollImportCommitResult> {
    return this.fetch('/payroll/import/commit', { method: 'POST', body: JSON.stringify({ entries }) });
  }

  // Official holidays (computed, public) + employee holiday-work / leave
  // tracking - lets an accountant pull a compliance list for a period.
  async getPublicHolidays(year: number): Promise<PublicHoliday[]> {
    return this.fetch(`/holidays?year=${year}`);
  }

  async getHolidayWorkEntries(params?: { start_date?: string; end_date?: string }): Promise<HolidayWorkEntry[]> {
    const query = new URLSearchParams();
    if (params?.start_date) query.set('start_date', params.start_date);
    if (params?.end_date) query.set('end_date', params.end_date);
    const qs = query.toString();
    return this.fetch(`/employees/holiday-work${qs ? `?${qs}` : ''}`);
  }

  async createHolidayWorkEntry(params: { employee_id: string; date: string; note?: string }): Promise<HolidayWorkEntry> {
    return this.fetch('/employees/holiday-work', {
      method: 'POST',
      body: JSON.stringify(params),
    });
  }

  async deleteHolidayWorkEntry(id: string): Promise<void> {
    await this.fetch(`/employees/holiday-work/${id}`, { method: 'DELETE' });
  }

  async getLeaveEntries(params?: { start_date?: string; end_date?: string }): Promise<LeaveEntry[]> {
    const query = new URLSearchParams();
    if (params?.start_date) query.set('start_date', params.start_date);
    if (params?.end_date) query.set('end_date', params.end_date);
    const qs = query.toString();
    return this.fetch(`/employees/leave${qs ? `?${qs}` : ''}`);
  }

  async getLeaveBalance(year: number): Promise<LeaveBalance[]> {
    return this.fetch(`/employees/leave-balance?year=${year}`);
  }

  async updateLeaveSettings(employeeId: string, settings: { annual_leave_days?: number; carryover_year?: number; carryover_days?: number }): Promise<Employee> {
    return this.fetch(`/employees/${employeeId}/leave-settings`, { method: 'PUT', body: JSON.stringify(settings) });
  }

  async createLeaveEntry(params: LeaveEntryInput & { employee_id: string }): Promise<LeaveEntry> {
    return this.fetch('/employees/leave', {
      method: 'POST',
      body: JSON.stringify(params),
    });
  }

  // A leave entry corrected: what is sent changes (a note, number or reason
  // sent empty is cleared).
  async updateLeaveEntry(id: string, params: Partial<LeaveEntryInput>): Promise<LeaveEntry> {
    return this.fetch(`/employees/leave/${id}`, { method: 'PUT', body: JSON.stringify(params) });
  }

  async deleteLeaveEntry(id: string): Promise<void> {
    await this.fetch(`/employees/leave/${id}`, { method: 'DELETE' });
  }

  // Fixed Assets / Дълготрайни активи (ДМА)
  async getAssetCategories(): Promise<AssetCategoriesResponse> {
    return this.fetch('/assets/categories');
  }

  async getAssets(status?: string): Promise<FixedAsset[]> {
    const query = status ? `?status=${status}` : '';
    return this.fetch(`/assets${query}`);
  }

  async getLinkableInvoices(params: { search?: string; invoiceId?: string } = {}): Promise<LinkableInvoice[]> {
    const query = new URLSearchParams();
    if (params.search) query.set('search', params.search);
    if (params.invoiceId) query.set('invoice_id', params.invoiceId);
    const qs = query.toString();
    return this.fetch(`/assets/linkable-invoices${qs ? `?${qs}` : ''}`);
  }

  async createAsset(asset: FixedAssetCreate): Promise<FixedAsset> {
    return this.fetch('/assets', { method: 'POST', body: JSON.stringify(asset) });
  }

  async updateAsset(id: string, update: Partial<FixedAssetCreate>): Promise<FixedAsset> {
    return this.fetch(`/assets/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async disposeAsset(id: string, params: { disposal_date: string; disposal_reason?: string }): Promise<FixedAsset> {
    return this.fetch(`/assets/${id}/dispose`, { method: 'POST', body: JSON.stringify(params) });
  }

  async deleteAsset(id: string): Promise<void> {
    await this.fetch(`/assets/${id}`, { method: 'DELETE' });
  }

  async getAssetsSummary(): Promise<AssetsSummary> {
    return this.fetch('/assets/summary');
  }

  // Team collaboration: calendar
  // The suppliers of the business's invoices, each with a card (routers/suppliers.py).
  async getSuppliers(search?: string): Promise<SupplierListItem[]> {
    return this.fetch(`/suppliers${search ? `?search=${encodeURIComponent(search)}` : ''}`);
  }

  async getSupplierCard(id: string): Promise<SupplierCard> {
    return this.fetch(`/suppliers/${id}/card`);
  }

  async updateSupplier(id: string, details: SupplierInput): Promise<Supplier> {
    return this.fetch(`/suppliers/${id}`, { method: 'PUT', body: JSON.stringify(details) });
  }

  // Everything dated between two days, for whoever looks (routers/calendar.py).
  async getCalendar(start: string, end: string, language?: string): Promise<CalendarView> {
    const params = new URLSearchParams({ start, end });
    if (language) params.set('language', language);
    return this.fetch(`/calendar?${params.toString()}`);
  }

  async getCalendarEvents(start?: string, end?: string): Promise<CalendarEvent[]> {
    const params = new URLSearchParams();
    if (start) params.set('start', start);
    if (end) params.set('end', end);
    const query = params.toString() ? `?${params.toString()}` : '';
    return this.fetch(`/calendar/events${query}`);
  }

  async createCalendarEvent(event: CalendarEventInput): Promise<CalendarEvent> {
    return this.fetch('/calendar/events', { method: 'POST', body: JSON.stringify(event) });
  }

  async updateCalendarEvent(id: string, update: Partial<CalendarEventInput>): Promise<CalendarEvent> {
    return this.fetch(`/calendar/events/${id}`, { method: 'PUT', body: JSON.stringify(update) });
  }

  async deleteCalendarEvent(id: string): Promise<void> {
    await this.fetch(`/calendar/events/${id}`, { method: 'DELETE' });
  }

  // Team collaboration: messages
  async getCollabMembers(): Promise<CollabMember[]> {
    return this.fetch('/collab/members');
  }

  async getConversations(): Promise<ConversationSummary[]> {
    return this.fetch('/messages/conversations');
  }

  async startDirectMessage(userId: string): Promise<{ conversation_id: string }> {
    return this.fetch('/messages/dm/start', { method: 'POST', body: JSON.stringify({ user_id: userId }) });
  }

  async getMessages(conversationId: string, before?: string): Promise<Message[]> {
    const query = before ? `?before=${encodeURIComponent(before)}` : '';
    return this.fetch(`/messages/${encodeURIComponent(conversationId)}${query}`);
  }

  async sendMessage(conversationId: string, text: string): Promise<Message> {
    return this.fetch(`/messages/${encodeURIComponent(conversationId)}`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    });
  }

  async markConversationRead(conversationId: string): Promise<void> {
    await this.fetch(`/messages/${encodeURIComponent(conversationId)}/read`, { method: 'POST' });
  }

  // Web Push
  // The "Состояние" screen.
  async getSystemStatus(): Promise<SystemStatus> {
    return this.fetch('/system/status');
  }

  // An error the app met, to the program's error log. Its own small
  // request: never throws, never retried - the log is not worth a second
  // error.
  async reportClientError(report: ClientErrorReport): Promise<void> {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (this.token) headers['Authorization'] = `Bearer ${this.token}`;
    const csrfToken = readCsrfTokenCookie();
    if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
    try {
      await fetch(`${API_URL}/api/client-errors`, {
        method: 'POST',
        headers,
        body: JSON.stringify(report),
        credentials: 'include',
        keepalive: true,
      });
    } catch {
      // No connection: nothing to do.
    }
  }

  async getPushPublicKey(): Promise<{ public_key: string | null }> {
    return this.fetch('/push/public-key');
  }

  async subscribePush(subscription: { endpoint: string; keys: { p256dh: string; auth: string } }): Promise<void> {
    await this.fetch('/push/subscribe', { method: 'POST', body: JSON.stringify(subscription) });
  }

  async unsubscribePush(endpoint: string): Promise<void> {
    await this.fetch('/push/unsubscribe', { method: 'POST', body: JSON.stringify({ endpoint }) });
  }

  // Feedback
  async submitFeedback(message: string, isAnonymous: boolean): Promise<{ message: string }> {
    return this.fetch('/feedback', {
      method: 'POST',
      body: JSON.stringify({ message, is_anonymous: isAnonymous }),
    });
  }
}

export const api = new ApiService();
