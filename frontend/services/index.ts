import type {
  AdminLastWorkingDaySetting,
  AdminSession,
  AdminUserRecord,
  AttendanceData,
  AttendanceHistoryPoint,
  AuditLogEntry,
  AuthSession,
  CampusEvent,
  CoursePlanStatus,
  CoursesData,
  DepartmentRecord,
  ExamEntry,
  ExamSeatingEntry,
  HolidayEffectOption,
  HolidayEntry,
  HolidaysPayload,
  InternalMarksData,
  LoginPayload,
  PublicConfig,
  ResultsData,
  ServicePayload,
  SimulatedAttendanceMark,
  SimulationHistoryEntry,
  StudentProfile,
  SyncCompletePayload,
  SyncContentResponse,
  SyncStatusResponse,
  SyncStepInfo,
  TimetableData,
  UserPreferences,
} from "~/types";

/**
 * Service layer — the ONLY gateway the frontend uses to talk to the backend API.
 * All requests use same-origin `/api/*` proxied to FastAPI with HttpOnly cookies.
 */

export class ApiError extends Error {
  status: number;
  code: string;
  retryAfter?: number;

  constructor(message: string, status: number, code = "api_error", retryAfter?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function getCookieValue(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

let cachedCsrfToken: string | null = null;

export function clearCachedCsrfToken(): void {
  cachedCsrfToken = null;
}

async function fetchFreshCsrfToken(): Promise<string | null> {
  cachedCsrfToken = null;
  try {
    const res = await fetch("/api/auth/csrf", {
      credentials: "include",
      cache: "no-store",
    });
    if (res.ok) {
      const data = (await res.json()) as { csrfToken?: string };
      if (data.csrfToken) {
        cachedCsrfToken = data.csrfToken;
        return data.csrfToken;
      }
    }
  } catch {
    // Ignore bootstrap failures
  }
  return getCookieValue("campusos_csrf");
}

async function ensureCsrfToken(): Promise<string | null> {
  const fromCookie = getCookieValue("campusos_csrf");
  if (fromCookie) {
    cachedCsrfToken = fromCookie;
    return fromCookie;
  }
  if (cachedCsrfToken) return cachedCsrfToken;
  return fetchFreshCsrfToken();
}

async function apiFetch<T>(path: string, init: RequestInit = {}, allowCsrfRetry = true): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  const csrfHeaders: Record<string, string> = {};
  if (MUTATING_METHODS.has(method)) {
    const tok = getCookieValue("campusos_csrf") ?? (await ensureCsrfToken());
    if (tok) {
      csrfHeaders["X-CSRF-Token"] = tok;
    }
  }

  const res = await fetch(path, {
    credentials: "include",
    ...init,
    headers: {
      Accept: "application/json",
      ...(init.body && !isFormData ? { "Content-Type": "application/json" } : {}),
      ...csrfHeaders,
      ...(init.headers ?? {}),
    },
  });

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let code = "api_error";
    let retryAfter: number | undefined;
    try {
      const errBody = await res.json();
      const detail = errBody?.detail ?? errBody;
      if (typeof detail === "string") {
        message = detail;
      } else if (detail && typeof detail === "object") {
        message = detail.message || message;
        code = detail.code || code;
        retryAfter = detail.retryAfter;
      }
    } catch {
      // Ignore JSON parse errors on non-JSON error pages
    }

    // Auto-recover once if the CSRF cookie/token was rotated across a server restart
    if (res.status === 403 && code === "csrf_failed" && allowCsrfRetry && MUTATING_METHODS.has(method)) {
      const freshTok = await fetchFreshCsrfToken();
      if (freshTok) {
        return apiFetch<T>(
          path,
          {
            ...init,
            headers: {
              ...(init.headers ?? {}),
              "X-CSRF-Token": freshTok,
            },
          },
          false
        );
      }
    }

    throw new ApiError(message, res.status, code, retryAfter);
  }

  return (await res.json()) as T;
}

// --- Public Config & Auth ---

export async function getPublicConfig(): Promise<PublicConfig> {
  const cfg = await apiFetch<PublicConfig>("/api/public/config");
  if (cfg.csrfToken) cachedCsrfToken = cfg.csrfToken;
  return cfg;
}

export async function loginStudent(payload: LoginPayload): Promise<AuthSession> {
  return apiFetch<AuthSession>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loginDemo(): Promise<AuthSession> {
  return apiFetch<AuthSession>("/api/demo/login", {
    method: "POST",
  });
}

export async function reauthStudent(password: string): Promise<{ ok: boolean; rollNumber: string }> {
  return apiFetch<{ ok: boolean; rollNumber: string }>("/api/auth/reauth", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}

export async function logoutStudent(): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>("/api/auth/logout", {
    method: "POST",
  });
}

export async function getAuthSession(): Promise<AuthSession | null> {
  try {
    return await apiFetch<AuthSession>("/api/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      return null;
    }
    throw err;
  }
}

// --- Sync ---

export async function getSyncSteps(): Promise<{ steps: Array<{ key: string; label: string }> }> {
  return apiFetch<{ steps: Array<{ key: string; label: string }> }>("/api/sync/steps");
}

export async function getSyncStatus(): Promise<SyncStatusResponse> {
  return apiFetch<SyncStatusResponse>("/api/sync/status");
}

export async function retrySyncStep(
  stepKey: string
): Promise<SyncStepInfo & { lastSyncedAt: string; syncOutcome?: string }> {
  return apiFetch<SyncStepInfo & { lastSyncedAt: string; syncOutcome?: string }>(
    `/api/sync/retry/${encodeURIComponent(stepKey)}`,
    { method: "POST" }
  );
}

export async function retryFailedSyncSteps(steps?: string[]): Promise<SyncCompletePayload> {
  return apiFetch<SyncCompletePayload>("/api/sync/retry-failed", {
    method: "POST",
    body: JSON.stringify(steps && steps.length > 0 ? { steps } : {}),
  });
}

export function getSyncStreamUrl(options?: {
  mode?: "full" | "retry_failed" | "attach";
  runId?: string | null;
  steps?: string[];
}): string {
  const params = new URLSearchParams();
  if (options?.mode && options.mode !== "full") {
    params.set("mode", options.mode);
  }
  if (options?.runId) {
    params.set("run_id", options.runId);
  }
  if (options?.steps && options.steps.length > 0) {
    params.set("steps", options.steps.join(","));
  }
  const qs = params.toString();
  return qs ? `/api/sync/stream?${qs}` : "/api/sync/stream";
}

export async function getSyncContent(): Promise<SyncContentResponse> {
  return apiFetch<SyncContentResponse>("/api/student/sync-content");
}

// --- Student Datasets ---

export async function getProfile(): Promise<ServicePayload<StudentProfile>> {
  return apiFetch<ServicePayload<StudentProfile>>("/api/student/profile");
}

export async function getCourses(): Promise<ServicePayload<CoursesData>> {
  return apiFetch<ServicePayload<CoursesData>>("/api/student/courses");
}

export function getCoursePlanPdfUrl(courseCode: string): string {
  return `/api/student/courses/${encodeURIComponent(courseCode)}/plan`;
}

export async function checkCoursePlanPdf(courseCode: string): Promise<{
  courseCode: string;
  coursePlanStatus: CoursePlanStatus;
  hasCoursePlanPdf: boolean;
}> {
  return apiFetch<{
    courseCode: string;
    coursePlanStatus: CoursePlanStatus;
    hasCoursePlanPdf: boolean;
  }>(`/api/student/courses/${encodeURIComponent(courseCode)}/plan/check`, {
    method: "POST",
  });
}

export async function getAttendance(): Promise<ServicePayload<AttendanceData>> {
  return apiFetch<ServicePayload<AttendanceData>>("/api/student/attendance");
}

export async function getAttendanceHistory(): Promise<ServicePayload<AttendanceHistoryPoint[]>> {
  return apiFetch<ServicePayload<AttendanceHistoryPoint[]>>("/api/student/attendance/history");
}

export async function getAttendanceSimulations(): Promise<{
  marks: SimulatedAttendanceMark[];
  history: SimulationHistoryEntry[];
}> {
  return apiFetch("/api/student/attendance/simulations");
}

export async function saveAttendanceSimulations(
  marks: SimulatedAttendanceMark[],
  action = "update",
  detail?: Record<string, unknown>
): Promise<{
  marks: SimulatedAttendanceMark[];
  history: SimulationHistoryEntry[];
}> {
  return apiFetch("/api/student/attendance/simulations", {
    method: "PUT",
    body: JSON.stringify({ marks, action, detail }),
  });
}

export async function resetAttendanceSimulations(): Promise<{
  marks: SimulatedAttendanceMark[];
  history: SimulationHistoryEntry[];
}> {
  return apiFetch("/api/student/attendance/simulations", {
    method: "DELETE",
  });
}

export async function getTimetable(): Promise<ServicePayload<TimetableData>> {
  return apiFetch<ServicePayload<TimetableData>>("/api/student/timetable");
}

export async function getInternalMarks(): Promise<ServicePayload<InternalMarksData>> {
  return apiFetch<ServicePayload<InternalMarksData>>("/api/student/internal-marks");
}

export async function getExams(): Promise<ServicePayload<ExamEntry[]>> {
  return apiFetch<ServicePayload<ExamEntry[]>>("/api/student/exams");
}

export async function getSeating(): Promise<ServicePayload<ExamSeatingEntry[]>> {
  return apiFetch<ServicePayload<ExamSeatingEntry[]>>("/api/student/seating");
}

export async function getResults(): Promise<ServicePayload<ResultsData>> {
  return apiFetch<ServicePayload<ResultsData>>("/api/student/results");
}

export async function getAcademicSchedule(): Promise<ServicePayload<HolidaysPayload>> {
  return apiFetch<ServicePayload<HolidaysPayload>>("/api/student/holidays");
}

export async function getHolidays(): Promise<ServicePayload<HolidayEntry[]>> {
  const res = await getAcademicSchedule();
  return {
    status: res.status,
    data: res.data?.holidays ?? [],
    message: res.message,
    updatedAt: res.updatedAt,
  };
}

// --- Settings, Export & Delete ---

export async function getServerSettings(): Promise<Partial<UserPreferences>> {
  const res = await apiFetch<{ settings: Partial<UserPreferences> }>("/api/student/settings");
  return res.settings ?? {};
}

export async function saveServerSettings(
  prefs: Partial<UserPreferences>
): Promise<Partial<UserPreferences>> {
  const res = await apiFetch<{ settings: Partial<UserPreferences> }>("/api/student/settings", {
    method: "PUT",
    body: JSON.stringify(prefs),
  });
  return res.settings ?? {};
}

export function getExportDataUrl(): string {
  return "/api/student/export";
}

export async function deleteMyData(): Promise<{ deleted: boolean }> {
  return apiFetch<{ deleted: boolean }>("/api/student/account", {
    method: "DELETE",
  });
}

export const deleteMyAccount = deleteMyData;

// --- Student Events ---

export async function getStudentEvents(): Promise<ServicePayload<CampusEvent[]>> {
  return apiFetch<ServicePayload<CampusEvent[]>>("/api/student/events");
}

// --- Admin Auth ---

export async function adminLogin(username: string, password: string): Promise<AdminSession> {
  return apiFetch<AdminSession>("/api/admin/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export async function adminLogout(): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>("/api/admin/auth/logout", {
    method: "POST",
  });
}

export async function getAdminSession(): Promise<AdminSession | null> {
  try {
    return await apiFetch<AdminSession>("/api/admin/auth/me");
  } catch (err) {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      return null;
    }
    throw err;
  }
}

export async function adminChangePassword(
  currentPassword: string,
  newPassword: string
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>("/api/admin/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ currentPassword, newPassword }),
  });
}

// --- Admin Events ---

export async function adminListEvents(): Promise<CampusEvent[]> {
  const res = await apiFetch<{ events: CampusEvent[] }>("/api/admin/events");
  return res.events ?? [];
}

export async function adminCreateEvent(form: FormData): Promise<CampusEvent> {
  const res = await apiFetch<{ event: CampusEvent }>("/api/admin/events", {
    method: "POST",
    body: form,
  });
  return res.event;
}

export async function adminUpdateEvent(eventId: number, form: FormData): Promise<CampusEvent> {
  const res = await apiFetch<{ event: CampusEvent }>(`/api/admin/events/${eventId}`, {
    method: "PUT",
    body: form,
  });
  return res.event;
}

export async function adminDeleteEvent(eventId: number): Promise<{ deleted: boolean }> {
  return apiFetch<{ deleted: boolean }>(`/api/admin/events/${eventId}`, {
    method: "DELETE",
  });
}

// --- Admin Departments ---

export async function adminListDepartments(): Promise<DepartmentRecord[]> {
  const res = await apiFetch<{ departments: DepartmentRecord[] }>("/api/admin/departments");
  return res.departments ?? [];
}

export async function adminCreateDepartment(
  code: string,
  name: string
): Promise<DepartmentRecord> {
  const res = await apiFetch<{ department: DepartmentRecord }>("/api/admin/departments", {
    method: "POST",
    body: JSON.stringify({ code, name }),
  });
  return res.department;
}

export async function adminUpdateDepartment(code: string, name: string): Promise<DepartmentRecord> {
  const res = await apiFetch<{ department: DepartmentRecord }>(
    `/api/admin/departments/${encodeURIComponent(code)}`,
    {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }
  );
  return res.department;
}

export async function adminMergeDepartment(
  sourceCode: string,
  targetCode: string
): Promise<DepartmentRecord> {
  const res = await apiFetch<{ department: DepartmentRecord }>(
    `/api/admin/departments/${encodeURIComponent(sourceCode)}/merge`,
    {
      method: "POST",
      body: JSON.stringify({ targetCode }),
    }
  );
  return res.department;
}

// --- Super Admin Account Management ---

export async function adminListUsers(): Promise<AdminUserRecord[]> {
  const res = await apiFetch<{ users: AdminUserRecord[] }>("/api/admin/users");
  return res.users ?? [];
}

export async function adminCreateUser(payload: {
  username: string;
  displayName: string;
  password: string;
}): Promise<AdminUserRecord> {
  const res = await apiFetch<{ user: AdminUserRecord }>("/api/admin/users", {
    method: "POST",
    body: JSON.stringify({ ...payload, role: "admin" }),
  });
  return res.user;
}

export async function adminSetUserStatus(
  adminId: number,
  isActive: boolean
): Promise<AdminUserRecord> {
  const res = await apiFetch<{ user: AdminUserRecord }>(`/api/admin/users/${adminId}/status`, {
    method: "PATCH",
    body: JSON.stringify({ isActive }),
  });
  return res.user;
}

export async function adminResetUserPassword(
  adminId: number,
  newPassword: string
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(`/api/admin/users/${adminId}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ newPassword }),
  });
}

// --- Admin Holidays ---

export async function adminListHolidays(): Promise<{
  holidays: HolidayEntry[];
  effectOptions: HolidayEffectOption[];
}> {
  return apiFetch<{ holidays: HolidayEntry[]; effectOptions: HolidayEffectOption[] }>(
    "/api/admin/holidays"
  );
}

export async function adminCreateHoliday(payload: {
  date: string;
  name: string;
  effectType: string;
}): Promise<{ holiday: Record<string, unknown> }> {
  return apiFetch("/api/admin/holidays", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function adminUpdateHoliday(
  dateIso: string,
  payload: { name?: string; effectType?: string; isHidden?: boolean }
): Promise<{ holiday: Record<string, unknown> }> {
  return apiFetch(`/api/admin/holidays/${encodeURIComponent(dateIso)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function adminDeleteHoliday(dateIso: string): Promise<{ deleted: boolean }> {
  return apiFetch(`/api/admin/holidays/${encodeURIComponent(dateIso)}`, {
    method: "DELETE",
  });
}

// --- Admin Academic Settings (Last Working Day fallback) ---

export async function adminListLastWorkingDays(): Promise<AdminLastWorkingDaySetting[]> {
  const res = await apiFetch<{ settings: AdminLastWorkingDaySetting[] }>(
    "/api/admin/academic-settings/last-working-day"
  );
  return res.settings ?? [];
}

export async function adminSetLastWorkingDay(
  yearOfStudy: number,
  lastWorkingDay: string | null
): Promise<{ setting: Record<string, unknown> }> {
  return apiFetch(`/api/admin/academic-settings/last-working-day/${yearOfStudy}`, {
    method: "PUT",
    body: JSON.stringify({ lastWorkingDay }),
  });
}

export async function adminClearLastWorkingDay(yearOfStudy: number): Promise<{ deleted: boolean }> {
  return apiFetch(`/api/admin/academic-settings/last-working-day/${yearOfStudy}`, {
    method: "DELETE",
  });
}

// --- Admin Audit Logs ---

export async function adminListAuditLogs(limit = 100): Promise<AuditLogEntry[]> {
  const res = await apiFetch<{ logs: AuditLogEntry[] }>(`/api/admin/audit-logs?limit=${limit}`);
  return res.logs ?? [];
}
