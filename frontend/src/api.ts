const BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Aufräumen nach der Umstellung auf Cookies: hier lag früher das Zugangs-Token.
try {
  localStorage.removeItem("token");
} catch {
  // egal
}

export class ApiError extends Error {
  constructor(readonly status: number, body: string) {
    super(body);
  }
}

/** Fehlermeldung für Menschen: `detail` der API, sonst ein fester Satz. */
export function errorText(e: unknown): string {
  if (!(e instanceof ApiError)) return "Keine Verbindung. Prüfe dein Internet und versuch es noch einmal.";
  try {
    const { detail } = JSON.parse(e.message);
    if (typeof detail === "string") return detail;
  } catch {
    // kein JSON, z. B. eine Fehlerseite des Proxys
  }
  return "Das hat nicht geklappt. Versuch es noch einmal.";
}

// Voller Seiten-Redirect zum Google-OAuth-Start (kein fetch – der Server leitet weiter).
export const googleLoginUrl = `${BASE}/auth/google/login`;

async function _uploadCsv(
  path: string,
  file: File,
): Promise<{ imported: number; errors: { line: number; message: string }[] }> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`${BASE}${path}`, { method: "POST", body: fd });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");

  const res = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const text = await res.text();
    throw new ApiError(res.status, text || res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export const api = {
  /** Ob es zu der Adresse ein Konto gibt, verrät die Antwort nicht. */
  requestCode: (email: string) =>
    request<{ id: string; expires_in: number }>("/auth/code/request", {
      method: "POST", body: JSON.stringify({ email }),
    }),
  /** Meldet an (Cookie) und liefert den Nutzer. */
  redeemCode: (id: string, code: string) =>
    request<User>("/auth/code/redeem", { method: "POST", body: JSON.stringify({ id, code }) }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),

  listPasskeys: () => request<PasskeyInfo[]>("/passkeys"),
  deletePasskey: (id: number) => request<void>(`/passkeys/${id}`, { method: "DELETE" }),
  passkeyRegisterOptions: () =>
    request<PasskeyOffer>("/passkeys/register/options", { method: "POST" }),
  passkeyRegister: (challengeId: string, credential: object) =>
    request<PasskeyInfo>("/passkeys/register", {
      method: "POST", body: JSON.stringify({ challenge_id: challengeId, credential }),
    }),
  passkeyLoginOptions: () =>
    request<PasskeyOffer>("/passkeys/login/options", { method: "POST" }),
  passkeyLogin: (challengeId: string, credential: object) =>
    request<User>("/passkeys/login", {
      method: "POST", body: JSON.stringify({ challenge_id: challengeId, credential }),
    }),

  sendTestEmail: () =>
    request<{ dev_mode: boolean; success: boolean; sent_to: string; from_address: string }>(
      "/auth/test-email", { method: "POST" },
    ),

  me: () => request<User>("/auth/me"),
  updateMe: (payload: Partial<User>) =>
    request<User>("/auth/me", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  // Time entries
  listEntries: (from?: string, to?: string, userId?: number) => {
    const q = new URLSearchParams();
    if (from) q.set("from", from);
    if (to) q.set("to", to);
    if (userId) q.set("user_id", String(userId));
    return request<TimeEntry[]>(`/entries?${q}`);
  },
  createEntry: (payload: TimeEntryInput) =>
    request<{ entry: TimeEntry; issues: Issue[] }>("/entries", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateEntry: (id: number, payload: TimeEntryInput) =>
    request<{ entry: TimeEntry; issues: Issue[] }>(`/entries/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteEntry: (id: number) =>
    request<void>(`/entries/${id}`, { method: "DELETE" }),
  runningEntry: () => request<TimeEntry | null>("/entries/running"),

  // Projects
  listProjects: (includeArchived = false) =>
    request<Project[]>(`/projects?include_archived=${includeArchived}`),
  createProject: (payload: ProjectInput) =>
    request<Project>("/projects", { method: "POST", body: JSON.stringify(payload) }),
  updateProject: (id: number, payload: Partial<ProjectInput>) =>
    request<Project>(`/projects/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteProject: (id: number) =>
    request<void>(`/projects/${id}`, { method: "DELETE" }),
  projectReport: (start: string, end: string, userId?: number) => {
    const q = new URLSearchParams({ start, end });
    if (userId) q.set("user_id", String(userId));
    return request<ProjectReport>(`/stats/projects?${q}`);
  },

  // Month closures (Monatsabschluss)
  listClosures: (userId?: number, year?: number, status?: string) => {
    const q = new URLSearchParams();
    if (userId) q.set("user_id", String(userId));
    if (year) q.set("year", String(year));
    if (status) q.set("status", status);
    return request<MonthClosure[]>(`/closures?${q}`);
  },
  submitClosure: (year: number, month: number, userId?: number) =>
    request<MonthClosure>("/closures/submit", { method: "POST", body: JSON.stringify({ year, month, user_id: userId }) }),
  approveClosure: (year: number, month: number, userId: number) =>
    request<MonthClosure>("/closures/approve", { method: "POST", body: JSON.stringify({ year, month, user_id: userId }) }),
  rejectClosure: (year: number, month: number, userId: number) =>
    request<void>("/closures/reject", { method: "POST", body: JSON.stringify({ year, month, user_id: userId }) }),
  reopenClosure: (year: number, month: number, userId: number) =>
    request<void>("/closures/reopen", { method: "POST", body: JSON.stringify({ year, month, user_id: userId }) }),
  withdrawClosure: (year: number, month: number, userId?: number) =>
    request<void>("/closures/withdraw", { method: "POST", body: JSON.stringify({ year, month, user_id: userId }) }),

  // Stats / Exports
  summary: () => request<PeriodSummary[]>("/stats/summary"),
  balance: (userId?: number, asOf?: string) => {
    const q = new URLSearchParams();
    if (userId) q.set("user_id", String(userId));
    if (asOf) q.set("as_of", asOf);
    return request<BalanceOut>(`/stats/balance?${q}`);
  },
  periodKpis: (start: string, end: string, userId?: number) => {
    const q = new URLSearchParams({ start, end });
    if (userId) q.set("user_id", String(userId));
    return request<PeriodKpiOut>(`/stats/period?${q}`);
  },
  yearOverview: (year?: number, userId?: number) => {
    const q = new URLSearchParams();
    if (year) q.set("year", String(year));
    if (userId) q.set("user_id", String(userId));
    return request<YearOverview>(`/stats/year-overview?${q}`);
  },
  exportUrl: (year: number, month: number, userId?: number) => {
    const q = `year=${year}&month=${month}` + (userId ? `&user_id=${userId}` : "");
    return `${BASE}/exports/monthly.csv?${q}`;
  },
  pdfUrl: (year: number, month: number, userId?: number) => {
    const q = `year=${year}&month=${month}` + (userId ? `&user_id=${userId}` : "");
    return `${BASE}/exports/monthly.pdf?${q}`;
  },

  // Absences
  teamAbsences: (from: string, to: string) =>
    request<TeamAbsences>(`/absences/team?from=${from}&to=${to}`),
  listAbsences: (userId?: number, from?: string, to?: string) => {
    const q = new URLSearchParams();
    if (userId) q.set("user_id", String(userId));
    // from/to (YYYY-MM-DD): filtert auf Überlappung und beschneidet paid_hours
    // auf das Fenster (Monats-Anteil bei monatsübergreifenden Abwesenheiten).
    if (from && to) { q.set("from", from); q.set("to", to); }
    return request<Absence[]>(`/absences?${q}`);
  },
  createAbsence: (payload: AbsenceInput) =>
    request<Absence>("/absences", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateAbsence: (id: number, payload: AbsenceUpdatePayload) =>
    request<Absence>(`/absences/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  approveAbsence: (id: number, note?: string) =>
    request<Absence>(`/absences/${id}/approve`, {
      method: "PATCH",
      body: JSON.stringify({ note }),
    }),
  rejectAbsence: (id: number, note?: string) =>
    request<Absence>(`/absences/${id}/reject`, {
      method: "PATCH",
      body: JSON.stringify({ note }),
    }),
  deleteAbsence: (id: number) =>
    request<void>(`/absences/${id}`, { method: "DELETE" }),

  // Holidays
  holidays: (state: string, year: number) =>
    request<{ date: string; name: string }[]>(
      `/holidays?state=${state}&year=${year}`,
    ),

  // Notification settings
  getNotificationSettings: () =>
    request<NotificationSettings>("/notification-settings"),
  updateNotificationSettings: (payload: Partial<NotificationSettings>) =>
    request<NotificationSettings>("/notification-settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  importTemplateTimesUrl: () => `${BASE}/employees/import-template-times.csv`,
  importTemplateAbsencesUrl: () => `${BASE}/employees/import-template-absences.csv`,

  // Employees / Onboarding
  listEmployees: (includeOffboarded = false) =>
    request<User[]>(
      `/employees?include_offboarded=${includeOffboarded}`,
    ),
  createEmployee: (payload: EmployeeCreatePayload) =>
    request<User>("/employees", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getEmployee: (id: number) => request<User>(`/employees/${id}`),
  updateEmployee: (id: number, payload: Partial<User>) =>
    request<User>(`/employees/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  offboardEmployee: (id: number) =>
    request<User>(`/employees/${id}/offboard`, { method: "POST" }),
  reactivateEmployee: (id: number) =>
    request<User>(`/employees/${id}/reactivate`, { method: "POST" }),
  hardDeleteEmployee: (id: number) =>
    request<void>(`/employees/${id}`, { method: "DELETE" }),
  resendInvite: (id: number) =>
    request<User>(`/employees/${id}/resend-invite`, { method: "POST" }),

  // Admin: Employer-Invites
  listEmployerInvites: (status?: EmployerInviteStatusFilter) => {
    const q = new URLSearchParams();
    if (status && status !== "all") q.set("status", status);
    return request<EmployerInvite[]>(`/admin/employer-invites?${q}`);
  },
  createEmployerInvite: (payload: EmployerInviteInput) =>
    request<EmployerInviteCreated>("/admin/employer-invites", {
      method: "POST", body: JSON.stringify(payload),
    }),
  deleteEmployerInvite: (id: number) =>
    request<void>(`/admin/employer-invites/${id}`, { method: "DELETE" }),
  resendEmployerInvite: (id: number) =>
    request<EmployerInviteResent>(`/admin/employer-invites/${id}/resend`, {
      method: "POST",
    }),

  // Employer-Onboarding-Wizard
  inviteOnboardingPreview: async (token: string) => {
    const res = await fetch(`${BASE}/onboarding/invite/${token}`);
    if (!res.ok) {
      const err = new Error(await res.text()) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    return res.json() as Promise<InvitePreview>;
  },
  inviteOnboardingAccept: async (token: string, payload: InviteAcceptPayload) => {
    const res = await fetch(`${BASE}/onboarding/invite/${token}/accept`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = new Error(await res.text()) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    return res.json() as Promise<User>;
  },
  onboardingStatus: () =>
    request<OnboardingStatusOut>("/onboarding/status"),
  onboardingPostCompany: (payload: OnboardingCompanyPayload) =>
    request<OnboardingStatusOut>("/onboarding/company", {
      method: "POST", body: JSON.stringify(payload),
    }),
  onboardingPostDefaults: (payload: OnboardingDefaultsPayload) =>
    request<OnboardingStatusOut>("/onboarding/defaults", {
      method: "POST", body: JSON.stringify(payload),
    }),
  employerOnboardingComplete: () =>
    request<OnboardingStatusOut>("/onboarding/complete", { method: "POST" }),

  // Feedback
  listFeedback: (params: { kind?: FeedbackKind; status?: FeedbackStatus } = {}) => {
    const q = new URLSearchParams();
    if (params.kind) q.set("kind", params.kind);
    if (params.status) q.set("status", params.status);
    return request<FeedbackEntry[]>(`/feedback?${q}`);
  },
  createFeedback: (payload: FeedbackInput) =>
    request<FeedbackEntry>("/feedback", {
      method: "POST", body: JSON.stringify(payload),
    }),
  updateFeedback: (id: number, payload: FeedbackUpdate) =>
    request<FeedbackEntry>(`/feedback/${id}`, {
      method: "PATCH", body: JSON.stringify(payload),
    }),
  deleteFeedback: (id: number) =>
    request<void>(`/feedback/${id}`, { method: "DELETE" }),

  // Audit-Log
  listAuditLog: (params: { user_id?: number; entity_type?: string; limit?: number; offset?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.user_id != null) q.set("user_id", String(params.user_id));
    if (params.entity_type) q.set("entity_type", params.entity_type);
    if (params.limit != null) q.set("limit", String(params.limit));
    if (params.offset != null) q.set("offset", String(params.offset));
    return request<AuditLogEntry[]>(`/audit-log?${q}`);
  },

  // Saldo-Korrekturen
  listBalanceAdjustments: (employeeId: number) =>
    request<BalanceAdjustment[]>(`/employees/${employeeId}/balance-adjustments`),
  createBalanceAdjustment: (employeeId: number, payload: BalanceAdjustmentInput) =>
    request<BalanceAdjustment>(`/employees/${employeeId}/balance-adjustments`, {
      method: "POST", body: JSON.stringify(payload),
    }),
  deleteBalanceAdjustment: (employeeId: number, adjId: number) =>
    request<void>(`/employees/${employeeId}/balance-adjustments/${adjId}`, {
      method: "DELETE",
    }),

  // Vertragsverlauf
  listTerms: (employeeId: number) =>
    request<EmploymentTerms[]>(`/employees/${employeeId}/terms`),
  createTerms: (employeeId: number, payload: TermsPayload) =>
    request<EmploymentTerms>(`/employees/${employeeId}/terms`, {
      method: "POST", body: JSON.stringify(payload),
    }),
  updateTerms: (employeeId: number, termsId: number, payload: Partial<TermsPayload>) =>
    request<EmploymentTerms>(`/employees/${employeeId}/terms/${termsId}`, {
      method: "PATCH", body: JSON.stringify(payload),
    }),
  deleteTerms: (employeeId: number, termsId: number) =>
    request<void>(`/employees/${employeeId}/terms/${termsId}`, { method: "DELETE" }),

  // Onboarding (öffentlich, kein Token nötig)
  onboardingPreview: async (token: string) => {
    const res = await fetch(`${BASE}/onboarding/${token}`);
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<OnboardingPreview>;
  },
  onboardingComplete: async (token: string, payload: OnboardingCompletePayload) => {
    const res = await fetch(`${BASE}/onboarding/${token}/complete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<User>;
  },
  importTimeEntriesCsv: (employeeId: number, file: File) =>
    _uploadCsv(`/employees/${employeeId}/imports/times`, file),
  importAbsencesCsv: (employeeId: number, file: File) =>
    _uploadCsv(`/employees/${employeeId}/imports/absences`, file),

  // Employer dashboard
  employerDashboard: (reference?: string) => {
    const q = reference ? `?reference=${reference}` : "";
    return request<EmployerDashboardData>(`/employer/dashboard${q}`);
  },
};

// ---- Types ----
export type Role = "admin" | "employer" | "employee";
export type BillingMode = "hourly" | "salary";
export type AbsenceType =
  | "vacation" | "sick" | "unpaid"
  | "special" | "parental" | "training";
export type AbsenceStatus = "pending" | "approved" | "rejected";

export const ABSENCE_TYPE_LABELS: Record<AbsenceType, string> = {
  vacation: "Urlaub",
  sick: "Krankheit",
  unpaid: "Unbezahlt",
  special: "Sonderurlaub",
  parental: "Elternzeit",
  training: "Fortbildung",
};
export type WeekDay = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
export type FederalState =
  | "BW" | "BY" | "BE" | "BB" | "HB" | "HH" | "HE" | "MV"
  | "NI" | "NW" | "RP" | "SL" | "SN" | "ST" | "SH" | "TH";

export const WEEKDAY_LABELS: Record<WeekDay, string> = {
  mon: "Mo", tue: "Di", wed: "Mi", thu: "Do", fri: "Fr", sat: "Sa", sun: "So",
};
export const WEEKDAY_ORDER: WeekDay[] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

export function legalMinVacationDays(workDays: WeekDay[] | null | undefined): number {
  const days = (workDays && workDays.length > 0) ? workDays.length : 5;
  return Math.floor((24 * days) / 6);
}

export type OnboardingStatus =
  | "onboarding_step_1" | "onboarding_step_2" | "onboarding_step_3"
  | "onboarding_step_4" | "onboarding_step_5" | "active";

export type CompanySizeBucket = "1" | "2_5" | "6_10" | "11_plus";

export const COMPANY_SIZE_BUCKET_LABELS: Record<CompanySizeBucket, string> = {
  "1": "1 Mitarbeiter",
  "2_5": "2–5 Mitarbeiter",
  "6_10": "6–10 Mitarbeiter",
  "11_plus": "11+ Mitarbeiter",
};

export interface User {
  id: number;
  username: string;
  email: string;
  full_name?: string | null;
  role: Role;
  supervisor_id?: number | null;
  billing_mode: BillingMode;
  hourly_rate_eur: number;
  onboarding_status: OnboardingStatus;
  company_id?: number | null;
  date_of_birth?: string | null;
  address_line1?: string | null;
  address_line2?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country: string;
  social_security_number?: string | null;
  iban?: string | null;
  phone?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  hire_date?: string | null;
  federal_state?: FederalState | null;
  weekly_hours?: number | null;
  annual_vacation_days?: number | null;
  initial_overtime_hours: number;
  initial_remaining_vacation: number;
  work_days?: WeekDay[] | null;
  offboarded_at?: string | null;
  onboarding_pending: boolean;
  // Firma & HR (Arbeitgeber-Profile)
  company_name?: string | null;
  company_address_line1?: string | null;
  company_address_line2?: string | null;
  company_postal_code?: string | null;
  company_city?: string | null;
  company_country?: string | null;
  hr_contact_name?: string | null;
  hr_contact_email?: string | null;
  hr_contact_phone?: string | null;
}

export interface EmployeeCreatePayload {
  username: string;
  email: string;
  full_name?: string;
  role?: Role;
  supervisor_id?: number;
  billing_mode?: BillingMode;
  hourly_rate_eur?: number;
  weekly_hours?: number;
  work_days?: WeekDay[];
  annual_vacation_days?: number;
  initial_overtime_hours?: number;
  initial_remaining_vacation?: number;
  federal_state?: FederalState;
  hire_date?: string;
}

export interface EmploymentTerms {
  id: number;
  user_id: number;
  valid_from: string; // YYYY-MM-DD
  billing_mode: BillingMode;
  hourly_rate_eur: number;
  weekly_hours?: number | null;
  work_days?: WeekDay[] | null;
  annual_vacation_days?: number | null;
  note?: string | null;
  created_at: string;
  created_by?: number | null;
}

export interface TermsPayload {
  valid_from: string;
  billing_mode?: BillingMode;
  hourly_rate_eur?: number;
  weekly_hours?: number;
  work_days?: WeekDay[];
  annual_vacation_days?: number;
  note?: string;
}

export type FeedbackKind = "bug" | "idea" | "improvement";
export type FeedbackStatus = "open" | "in_progress" | "done" | "rejected" | "duplicate";

export const FEEDBACK_KIND_LABELS: Record<FeedbackKind, string> = {
  bug: "Fehler",
  idea: "Neue Idee",
  improvement: "Verbesserung",
};

export const FEEDBACK_STATUS_LABELS: Record<FeedbackStatus, string> = {
  open: "offen",
  in_progress: "in Arbeit",
  done: "umgesetzt",
  rejected: "abgelehnt",
  duplicate: "Duplikat",
};

export interface FeedbackEntry {
  id: number;
  reporter_user_id?: number | null;
  reporter_username?: string | null;
  reporter_full_name?: string | null;
  reporter_role?: Role | null;
  kind: FeedbackKind;
  status: FeedbackStatus;
  title: string;
  description: string;
  admin_response?: string | null;
  created_at: string;
  updated_at: string;
  decided_at?: string | null;
  decided_by?: number | null;
}

export interface FeedbackInput {
  kind: FeedbackKind;
  title: string;
  description: string;
}

export interface FeedbackUpdate {
  status?: FeedbackStatus;
  admin_response?: string;
}

export interface AuditLogEntry {
  id: number;
  actor_user_id?: number | null;
  actor_username?: string | null;
  actor_full_name?: string | null;
  action: "create" | "update" | "delete";
  entity_type: string;
  entity_id: number;
  subject_user_id?: number | null;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  created_at: string;
}

export interface BalanceAdjustment {
  id: number;
  user_id: number;
  effective_date: string;
  hours: number;
  reason: string;
  created_at: string;
  created_by?: number | null;
}

export interface BalanceAdjustmentInput {
  effective_date: string;
  hours: number;
  reason: string;
}

export type EmployerInviteStatus = "pending" | "accepted" | "expired" | "revoked";
export type EmployerInviteStatusFilter = EmployerInviteStatus | "all";

export const EMPLOYER_INVITE_STATUS_LABELS: Record<EmployerInviteStatus, string> = {
  pending: "offen",
  accepted: "eingelöst",
  expired: "abgelaufen",
  revoked: "zurückgezogen",
};

export interface EmployerInvite {
  id: number;
  email: string;
  full_name?: string | null;
  company_name?: string | null;
  status: EmployerInviteStatus;
  expires_at: string;
  created_at: string;
  created_by_admin_id?: number | null;
  accepted_at?: string | null;
  accepted_by_user_id?: number | null;
  revoked_at?: string | null;
  revoked_by_admin_id?: number | null;
  last_resent_at?: string | null;
  resent_by_admin_id?: number | null;
}

export interface EmployerInviteInput {
  email: string;
  full_name?: string;
  company_name?: string;
}

export interface EmployerInviteCreated {
  invite: EmployerInvite;
  plaintext_token: string;
  onboarding_url: string;
}

export interface EmployerInviteResent {
  invite: EmployerInvite;
  expires_extended: boolean;
}

export interface InvitePreview {
  email: string;
  full_name?: string | null;
  company_name?: string | null;
}

export interface InviteAcceptPayload {
  username: string;
  full_name: string;
  accept_terms: boolean;
}

export interface PasskeyInfo {
  id: number;
  name: string;
  created_at: string;
  last_used_at: string | null;
}

/** `options` ist WebAuthn-JSON, ausgepackt in lib/passkey.ts. */
export interface PasskeyOffer {
  challenge_id: string;
  options: unknown;
}

export interface OnboardingStatusOut {
  onboarding_status: OnboardingStatus;
  next_step: string | null;
}

export interface OnboardingCompanyPayload {
  name: string;
  address_street?: string;
  address_zip?: string;
  address_city?: string;
  address_country: string;
  vat_id?: string;
  bundesland: FederalState;
  industry?: string;
  employee_count_bucket: CompanySizeBucket;
}

export interface OnboardingDefaultsPayload {
  default_weekly_hours: number;
  default_vacation_days: number;
  default_bundesland: FederalState;
  default_billing_mode: BillingMode;
}

export interface OnboardingPreview {
  username: string;
  email: string;
  full_name?: string | null;
  employer_name?: string | null;
}

export interface OnboardingCompletePayload {
  full_name?: string;
  date_of_birth?: string;
  address_line1?: string;
  address_line2?: string;
  postal_code?: string;
  city?: string;
  country?: string;
  social_security_number?: string;
  iban?: string;
  phone?: string;
  emergency_contact_name?: string;
  emergency_contact_phone?: string;
}

export interface TimeEntry {
  id: number;
  user_id: number;
  start_at: string;
  end_at: string | null;
  break_minutes: number;
  project_id?: number | null;
  project?: string | null; // aufgelöster Projektname (Anzeige)
  note?: string | null;
  net_hours: number;
  gross_hours: number;
}

export interface TimeEntryInput {
  start_at: string;
  end_at?: string | null;
  break_minutes: number;
  project_id?: number | null;
  note?: string | null;
}

export interface Project {
  id: number;
  owner_user_id: number;
  name: string;
  client?: string | null;
  color?: string | null;
  hours_budget?: number | null;
  archived: boolean;
  created_at: string;
}

export interface ProjectInput {
  name: string;
  client?: string | null;
  color?: string | null;
  hours_budget?: number | null;
  archived?: boolean;
}

export interface ProjectReportEmployee {
  user_id: number;
  name: string;
  hours: number;
}

export interface ProjectReportRow {
  project_id: number;
  name: string;
  client?: string | null;
  color?: string | null;
  hours_budget?: number | null;
  total_hours: number;
  by_employee: ProjectReportEmployee[];
}

export interface ProjectReport {
  start: string;
  end: string;
  rows: ProjectReportRow[];
  no_project_hours: number;
}

export interface TeamAbsenceRow { user_id: number; name: string; }
export interface TeamAbsences {
  employees: TeamAbsenceRow[];
  absences: Absence[];
}

export type ClosureStatus = "open" | "submitted" | "approved";
export interface MonthClosure {
  user_id: number;
  year: number;
  month: number;
  status: ClosureStatus;
  submitted_at?: string | null;
  decided_at?: string | null;
  full_name?: string | null;
  username?: string | null;
}

export interface Issue {
  severity: "warning" | "error";
  code: string;
  message: string;
}

export interface MonthSummary {
  month: number; // 1..12
  actual_hours: number;
  target_hours: number;
  absence_credit_hours: number; // Lohnfortzahlung Urlaub/Krankheit im Monat
  balance_at_end: number | null;
  vacation_days: number;
  sick_days: number;
  other_absence_days: number;
}

export interface YearOverview {
  year: number;
  months: MonthSummary[];
  total_actual: number;
  total_target: number;
  balance_at_year_start: number;
  // balance_at_year_end wurde 2026-05-07 entfernt – siehe
  // /api/stats/balance für den aktuellen Saldo.
  vacation_used: number;
  vacation_remaining: number;
  sick_total: number;
}

export interface BalanceOut {
  balance_hours: number;
  as_of: string;
  actual_hours_to_date: number;
  target_hours_to_date: number;
  absence_credit_hours: number; // Lohnfortzahlung Urlaub/Krankheit bis Stichtag
}

export interface PeriodKpiOut {
  start: string;
  end: string;
  actual_hours: number;
  absence_credit_hours: number; // Lohnfortzahlung Urlaub/Krankheit im Zeitraum
  target_hours: number;
  vacation_days: number;
  sick_days: number;
  other_absence_days: number;
}

export interface PeriodSummary {
  period: "day" | "week" | "month";
  start: string;
  end: string;
  net_hours: number;
  target_hours?: number | null;
  remaining_hours?: number | null;
  billable_eur?: number | null;
}

export interface Absence {
  id: number;
  user_id: number;
  type: AbsenceType;
  start_date: string;
  end_date: string;
  status: AbsenceStatus;
  requested_at: string;
  decided_at?: string | null;
  decided_by?: number | null;
  note?: string | null;
  paid_hours: number; // Lohnfortzahlungs-Stunden (0 bei unbezahlt/pending)
}

export interface AbsenceInput {
  type: AbsenceType;
  start_date: string;
  end_date: string;
  note?: string;
  user_id?: number;
}

export interface AbsenceUpdatePayload {
  type?: AbsenceType;
  start_date?: string;
  end_date?: string;
  note?: string;
}

export interface NotificationSettings {
  reminder_no_entry: boolean;
  reminder_remaining_vacation: boolean;
  vacation_decided: boolean;
  incoming_vacation_request: boolean;
  incoming_sick_note: boolean;
  month_complete: boolean;
  month_submitted: boolean;
  month_closure_decided: boolean;
}

export interface EmployerDashboardRow {
  id: number;
  full_name: string;
  username: string;
  target_hours_month: number;
  actual_hours_month: number;
  balance_hours: number;
  vacation_used: number;
  vacation_remaining: number;
  sick_days_month: number;
  sick_days_year: number;
  last_activity?: string | null;
  offboarded_at?: string | null;
}

export interface EmployerDashboardData {
  reference_month: string;
  employees: EmployerDashboardRow[];
}
