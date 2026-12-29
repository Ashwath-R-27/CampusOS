export type TabType =
  | "overview"
  | "attendance"
  | "timetable-calendar"
  | "courses"
  | "question-bank"
  | "exam-timetable"
  | "internal-marks"
  | "cgpa"
  | "events"
  | "info"
  | "settings";

export type DataStatus = "ready" | "empty" | "not_published" | "error";

export interface ServicePayload<T> {
  status: DataStatus;
  data: T;
  message?: string;
  updatedAt?: string;
}

// --- Auth & Sync ---

export type SyncOutcome = "success" | "partly_synced" | "failed";

export interface AuthSession {
  authenticated: boolean;
  isDemo?: boolean;
  role?: "student";
  rollNumber: string;
  name: string;
  batch: string | null;
  departmentCode?: string | null;
  departmentName?: string | null;
  programme: string;
  joiningYear?: number | null;
  currentSemester?: number | null;
  yearOfStudy?: number | null;
  hasPhoto: boolean;
  photoUrl: string | null;
  lastSyncedAt: string | null;
  lastSuccessfulSyncAt?: string | null;
  lastSyncStatus?: "ok" | "partial" | "portal_unavailable" | "portal_throttled" | "session_expired" | null;
  lastSyncError?: string | null;
  lastSyncAttemptedAt?: string | null;
  syncOutcome?: SyncOutcome | null;
  activeSyncRunId?: string | null;
  failedSyncSteps?: string[];
  hasSyncedData: boolean;
  rememberMe: boolean;
  hasStoredCredential: boolean;
  hasLivePortalSession: boolean;
  loginSyncPending?: boolean;
  passwordChangedRequired?: boolean;
  manualSyncCooldownSeconds?: number;
  manualSyncCooldownUntil?: string | null;
  failedRetryCooldownSeconds?: number;
  failedRetryCooldownUntil?: string | null;
  staleSyncThresholdHours?: number;
  staleAfterAt?: string | null;
  isDataStale?: boolean;
  privacyConsentVersion?: string | null;
  privacyConsentedAt?: string | null;
  currentPrivacyPolicyVersion?: string | null;
  portalThrottledForSeconds?: number;
  portalThrottleReason?: string | null;
}

export interface LoginPayload {
  rollNumber: string;
  password: string;
  rememberMe?: boolean;
  storeCredentialForResync: boolean;
  acceptedPrivacyVersion?: string;
}

export interface AutoSyncResponse {
  started: boolean;
  alreadyRunning?: boolean;
  runId?: string | null;
  mode?: string;
  reason?: string;
  reauthRequired?: boolean;
  passwordChangedRequired?: boolean;
  retryAfter?: number;
  message?: string;
  lastSuccessfulSyncAt?: string | null;
  manualSyncCooldownSeconds?: number;
  manualSyncCooldownUntil?: string | null;
  failedRetryCooldownSeconds?: number;
  failedRetryCooldownUntil?: string | null;
  staleSyncThresholdHours?: number;
  staleAfterAt?: string | null;
  isDataStale?: boolean;
}

export interface PublicConfig {
  privacyPolicyVersion: string;
  csrfToken: string;
  demoMode?: boolean;
  portalThrottledForSeconds: number;
  portalThrottleReason: string | null;
}

export type SyncStepState = "pending" | "running" | "done" | "not_published" | "error";

export interface SyncStepInfo {
  key: string;
  label: string;
  state: SyncStepState;
  status?: DataStatus | null;
  message?: string | null;
  errorType?: string | null;
  lastSyncedAt?: string | null;
  preservedCached?: boolean;
  refreshedInRun?: boolean;
  elapsedMs?: number;
  rowsParsed?: number;
  departmentCode?: string | null;
  departmentName?: string | null;
}

export interface SyncMemorySymbol {
  id: string;
  label: string;
  emoji: string;
}

export interface SyncQuizQuestion {
  q: string;
  options: string[];
  answer: number;
  explanation: string;
}

export interface SyncContentPayload {
  memorySymbols: SyncMemorySymbol[];
  typingSnippets: string[];
  quiz: SyncQuizQuestion[];
  tips: string[];
}

export interface SyncContentResponse {
  departmentCode: string | null;
  departmentName: string | null;
  source: "gemini" | "builtin";
  cacheStatus: "hit" | "generating" | "fallback";
  content: SyncContentPayload;
}

export interface SyncCompletePayload {
  runId?: string | null;
  mode?: string;
  trigger?: string;
  syncOutcome: SyncOutcome;
  lastSyncedAt: string | null;
  lastSuccessfulSyncAt?: string | null;
  completedCount: number;
  totalCount: number;
  failedSteps: string[];
  reauthRequired?: boolean;
  passwordChangedRequired?: boolean;
  errorCode?: string | null;
  errorMessage?: string | null;
  retryAfter?: number | null;
  manualSyncCooldownSeconds?: number;
  manualSyncCooldownUntil?: string | null;
  failedRetryCooldownSeconds?: number;
  failedRetryCooldownUntil?: string | null;
  staleSyncThresholdHours?: number;
  staleAfterAt?: string | null;
  isDataStale?: boolean;
  prunedSimulationsCount: number;
  datasets?: SyncStepInfo[];
  replayed?: boolean;
}

export interface SyncStatusResponse {
  isRunning: boolean;
  runId: string | null;
  mode: string;
  overallStatus: SyncOutcome | "running" | "idle";
  startedAt: string | null;
  finishedAt: string | null;
  lastSyncedAt: string | null;
  lastSuccessfulSyncAt?: string | null;
  lastSyncStatus: string | null;
  errorCode: string | null;
  errorMessage: string | null;
  reauthRequired: boolean;
  passwordChangedRequired?: boolean;
  manualSyncCooldownSeconds?: number;
  manualSyncCooldownUntil?: string | null;
  failedRetryCooldownSeconds?: number;
  failedRetryCooldownUntil?: string | null;
  staleSyncThresholdHours?: number;
  staleAfterAt?: string | null;
  isDataStale?: boolean;
  portalThrottledForSeconds: number;
  portalThrottleReason: string | null;
  completedCount: number;
  totalCount: number;
  failedSteps: string[];
  prunedSimulationsCount: number;
  datasets: SyncStepInfo[];
}

// --- Profile & Your Info ---

export interface ProfileField {
  label: string;
  value: string;
  sensitive: boolean;
}

export interface ProfileGroup {
  id: string;
  title: string;
  fields: ProfileField[];
}

export interface StudentProfile {
  rollNumber: string;
  name: string;
  departmentCode?: string | null;
  departmentName?: string | null;
  programme: string;
  portalProgramme?: string;
  batch: string;
  joiningYear?: number | null;
  graduationYear?: number | null;
  semesterNumber?: number | null;
  yearOfStudy?: number | null;
  semesterLabel: string;
  residentStatus?: string | null;
  hasPhoto: boolean;
  photoUrl: string | null;
  groups: ProfileGroup[];
}

// --- Courses ---

export type CourseKind = "theory" | "lab" | "ca_only" | "mentoring";

export interface CourseColorToken {
  hex: string;
  rgb: string;
  badgeBg: string;
  badgeBorder: string;
  badgeText: string;
}

export type CoursePlanStatus = "available" | "missing" | "check_failed";

export interface EnrolledCourse {
  code: string;
  name: string;
  rawTitle?: string;
  categoryCode: string;
  semester: number | null;
  courseOption: string;
  credits: number;
  kind: CourseKind;
  hasCoursePlanPdf: boolean;
  coursePlanStatus?: CoursePlanStatus;
}

export interface CoursesData {
  totalCredits: number;
  courseCount: number;
  courses: EnrolledCourse[];
}

export interface CourseMeta {
  code: string;
  name: string;
  shortName: string;
  kind: CourseKind;
  credits: number;
  tracksAttendance: boolean;
}

// --- Timetable ---

export interface PeriodSlot {
  period: number; // 1..8
  label: string;
  startTime: string; // HH:mm 24h
  endTime: string; // HH:mm 24h
  displayRange: string; // e.g. "8:30 – 9:20"
}

export type WeekdayNumber = 1 | 2 | 3 | 4 | 5; // Mon..Fri

export interface TimetableDaySchedule {
  day: WeekdayNumber;
  dayName: string;
  shortName: string;
  slots: (string | null)[];
}

export interface TimetableData {
  semesterLabel: string;
  periods: PeriodSlot[];
  courses: Record<string, CourseMeta>;
  schedule: TimetableDaySchedule[];
}

export interface MergedTimetableBlock {
  courseCode: string | null;
  startPeriod: number;
  endPeriod: number;
  span: number;
  startTime: string;
  endTime: string;
  isLab: boolean;
}

export type UpcomingClassState = "now" | "next" | "upcoming" | "completed";

export interface UpcomingClassItem {
  id: string;
  courseCode: string;
  courseName: string;
  kind: CourseKind;
  startPeriod: number;
  endPeriod: number;
  periodCount: number;
  startTime: string;
  endTime: string;
  displayRange: string;
  state: UpcomingClassState;
  minutesUntilStart: number | null;
  minutesRemaining: number | null;
}

export interface UpcomingClassesResult {
  dateKey: string;
  dayName: string;
  isToday: boolean;
  isNextWorkingDay: boolean;
  reason?: string;
  items: UpcomingClassItem[];
}

// --- Attendance ---

export type AttendanceStatus = "present" | "exemption" | "absent";

export interface OfficialCourseAttendance {
  courseCode: string;
  courseName: string;
  total: number;
  present: number;
  exempted: number;
  absent: number;
  percentage?: number;
  exemptionPercentage?: number;
  medicalExemptionPercentage?: number;
  attendanceFrom?: string | null;
  attendanceTo?: string | null;
}

export interface AttendanceData {
  studentName: string;
  rollNumber: string;
  semesterLabel: string;
  lastSyncedDate: string; // YYYY-MM-DD ("updated up to" date from portal)
  attendanceFrom?: string | null;
  hasPerDayRecords?: boolean;
  portalTotalEntries?: number;
  portalUpdating?: boolean;
  portalStatusMessage?: string | null;
  lastCheckedAt?: string | null;
  courses: OfficialCourseAttendance[];
}

export interface AttendanceHistoryPoint {
  recordedAt: string;
  updatedUpTo: string | null;
  overallPercentage: number;
  overallWithExemptionPercentage: number;
  totalHours: number;
  presentHours: number;
  exemptionHours: number;
  absentHours: number;
  courses: Array<{
    courseCode: string;
    percentage: number;
    medicalExemptionPercentage: number;
    total: number;
    present: number;
    exempted: number;
  }>;
}

export interface SimulatedAttendanceMark {
  date: string; // YYYY-MM-DD
  period: number; // 1..8
  courseCode: string;
  status: AttendanceStatus;
  updatedAt: string;
}

export interface SimulationHistoryEntry {
  id: number;
  action: string;
  detail: Record<string, unknown>;
  createdAt: string;
}

export interface CourseAttendanceSummary {
  courseCode: string;
  courseName: string;
  total: number;
  present: number;
  exempted: number;
  absent: number;
  attended: number;
  percentage: number;
  rawPercentage: number;
  regularPercentage: number;
  exemptionPercentage: number;
  medicalExemptionPercentage: number;
  attendanceFrom: string | null;
  attendanceTo: string | null;
  entriesStartDate: string | null;
  safeSkips: number;
  classesNeeded: number;
  meetsMinimum: boolean;
  simulatedDelta: {
    present: number;
    exempted: number;
    absent: number;
    total: number;
  };
}

export interface OverallAttendanceSummary {
  total: number;
  present: number;
  exempted: number;
  absent: number;
  attended: number;
  percentage: number;
  regularPercentage: number;
  safeSkips: number;
  classesNeeded: number;
  meetsMinimum: boolean;
  appliedSimulatedMarksCount: number;
  ignoredStaleMarksCount: number;
  courses: CourseAttendanceSummary[];
}

// --- Holidays & Academic Schedule ---

export type FestivalTheme =
  | "diwali"
  | "christmas"
  | "new-year"
  | "pongal"
  | "ramzan"
  | "holi"
  | "national"
  | "tamil-new-year"
  | "temple-festive"
  | "solemn"
  | "festive"
  | "none";

export interface HolidayEntry {
  date: string; // YYYY-MM-DD
  name: string;
  festivalTheme?: FestivalTheme | null;
  isHoliday: boolean;
  hasDecoration: boolean;
  isTentative?: boolean;
  source?: "portal" | "fallback" | "admin";
  isHidden?: boolean;
  isAdminOverride?: boolean;
  note?: string;
}

export interface HolidayEffectOption {
  id: string;
  label: string;
}

export interface MatchedPlannerInfo {
  id: number;
  name: string;
  calendarYear: number;
  startDate: string;
  lastDate: string;
  totalWorkingDays?: number | null;
}

export interface HolidaysPayload {
  source?: string;
  portalProvidesHolidays: boolean;
  portalProvidesLastWorkingDay: boolean;
  portalLastWorkingDay: string | null;
  adminLastWorkingDay?: string | null;
  lastWorkingDay: string | null;
  lastWorkingDaySource?: "portal" | "admin" | null;
  matchedPlanner?: MatchedPlannerInfo | null;
  holidays: HolidayEntry[];
}

export interface AdminLastWorkingDaySetting {
  yearOfStudy: number;
  label: string;
  lastWorkingDay: string | null;
  updatedAt: string | null;
}

// --- Exams & Seating ---

export type ExamCategory = "ca2" | "semester";
export type ExamStatus = "upcoming" | "today" | "in_progress" | "completed";
export type OverviewUpcomingExamsState = "not_published" | "ca" | "semester" | "completed";

export interface ExamEntry {
  id: string;
  category: ExamCategory;
  testLabel?: string;
  examSession?: string | null;
  semester?: number | null;
  courseCode: string;
  courseName: string;
  date: string; // YYYY-MM-DD
  slot: "P1" | "P2" | "FN" | "AN";
  sessionLabel: string;
  startTime: string; // HH:mm
  endTime: string; // HH:mm
  displayTime: string;
  forenoonTiming?: string | null;
  afternoonTiming?: string | null;
  portalStatus?: string | null;
}

export interface ExamsServicePayload extends ServicePayload<ExamEntry[]> {
  semesterStatus?: DataStatus;
  semesterMessage?: string | null;
  caStatus?: DataStatus;
  caMessage?: string | null;
}

export interface SeatingServicePayload extends ServicePayload<ExamSeatingEntry[]> {
  refreshFailed?: boolean;
  refreshMessage?: string | null;
}

export interface ExamWithStatus extends ExamEntry {
  status: ExamStatus;
  daysUntil: number;
}

export interface ExamSeatingEntry {
  examId: string;
  courseCode: string;
  courseName: string;
  date: string; // YYYY-MM-DD
  session: string;
  displayTime: string;
  hall: string;
  block: string;
  floor: string;
  seatNumber: string;
  reportingTime: string;
}

export interface ExamWithSeating extends ExamWithStatus {
  seating?: ExamSeatingEntry;
}

export interface OverviewUpcomingExamsResult {
  state: OverviewUpcomingExamsState;
  category: ExamCategory | null;
  label: string;
  exams: ExamWithSeating[];
}

// --- Internal Marks & PSG Tech 2025-26 Grading ---

export type InternalMarkCategory = "theory_at" | "theory_ap" | "lab" | "ca_env" | "ca_eh";
export type CaPattern = "2ca" | "3ca";

export interface MarkComponent {
  key: string;
  label: string;
  max: number;
  value: number | null;
  isPending?: boolean;
  isAbsent?: boolean;
  isOptional?: boolean;
  group: "test" | "assignment" | "mcq" | "lab_ir" | "lab_plro" | "ca";
}

export interface InternalMarkCourseRecord {
  courseCode: string;
  courseName: string;
  category: InternalMarkCategory;
  hasEndSemesterExam: boolean;
  eseWeight: number;
  testTotalMax?: number;
  mcqTotalMax?: number;
  rawMax: number;
  convertedMax: number;
  portalTestTotal?: number | null;
  portalMcqTotal?: number | null;
  portalRawTotal?: number | null;
  portalConvertedTotal?: number | null;
  hasPortalPending?: boolean;
  publishedConvertedOverride?: number;
  components: MarkComponent[];
}

export interface InternalMarksData {
  semesterLabel: string;
  termKey?: string | null;
  caPattern?: CaPattern;
  courses: InternalMarkCourseRecord[];
}

export type GradeLetter = "S" | "A+" | "A" | "B+" | "B" | "C+" | "C" | "U" | "SA" | "WC";

export type PassingGradeLetter = "S" | "A+" | "A" | "B+" | "B" | "C+" | "C";

export interface GradeCutoffRule {
  grade: PassingGradeLetter;
  minTotal: number;
  maxTotal: number;
  points: number;
}

export interface GradeRequirement {
  grade: PassingGradeLetter;
  minTotal: number;
  points: number;
  requiredEse: number | null;
  achievable: boolean;
  flooredByPassRule: boolean;
}

export interface ComputedInternalSummary {
  courseCode: string;
  testTotal: number | null;
  mcqTotal: number | null;
  rawTotal: number | null;
  rawMax: number;
  convertedTotal: number | null;
  convertedMax: number;
  hasPending: boolean;
  usesSimulation: boolean;
  usedRetest: boolean;
  droppedTestKey?: string | null;
  gradeRequirements: GradeRequirement[];
}

// --- Semester Grades & CGPA ---

export interface SemesterCourseResult {
  courseCode: string;
  title: string;
  credits: number;
  grade: GradeLetter;
  gradePoint: number;
  category?: string;
  courseOption?: string;
  passingSession?: string;
}

export interface EnrolledSemesterCourse {
  courseCode: string;
  title: string;
  credits: number;
  category?: string;
  courseOption?: string;
}

export interface SemesterResult {
  semesterNumber: number;
  label: string;
  examSession: string;
  status: "published" | "not_published";
  sgpa?: number | null;
  gpaCredits?: number;
  courses: SemesterCourseResult[];
  enrolledCourses?: EnrolledSemesterCourse[];
}

export interface GpaProgressionPoint {
  semesterNumber: number;
  label: string;
  examSession: string;
  sgpa: number;
  cgpa: number;
  credits: number;
  cumulativeCredits: number;
  isSimulated?: boolean;
  /** Separate keys for solid vs dashed Recharts rendering */
  actualSgpa?: number | null;
  simulatedSgpa?: number | null;
  actualCgpa?: number | null;
  simulatedCgpa?: number | null;
}

export interface HypotheticalSemester {
  id: string;
  label: string;
  credits: number;
  sgpa: number;
}

export interface ResultsData {
  studentName: string;
  rollNumber: string;
  cgpa?: number | null;
  totalCredits?: number;
  semesters: SemesterResult[];
}

// --- Settings & Theming ---

export type ThemeMode = "dark" | "light" | "system";
export type FontSizeScale = "compact" | "standard" | "large";
export type AnimationLevel = "full" | "reduced" | "off";

export type ThemePaletteId =
  | "cobalt-aurora"
  | "emerald-mist"
  | "solar-terracotta"
  | "cyber-orchid"
  | "sakura-dusk"
  | "nordic-ocean"
  | "custom";

export interface CustomThemeColors {
  primary: string;
  accent: string;
  background: string;
  surface: string;
}

export interface UserPreferences {
  palette: ThemePaletteId;
  customColors: CustomThemeColors;
  themeMode: ThemeMode;
  fontSize: FontSizeScale;
  animationLevel: AnimationLevel;
  sidebarDefaultCollapsed: boolean;
  mobileDockTabs: TabType[];
  defaultLandingTab: TabType;
  minAttendancePercent: number;
  minEsePassMark: number;
  lastWorkingDayOverride: string;
  includeExemptions: boolean;
}

// --- Events & Admin Portal ---

export type UserRole = "student" | "admin" | "super_admin";

export interface CampusEvent {
  id: number;
  title: string;
  description: string;
  eventDate: string; // YYYY-MM-DD
  eventTime: string; // HH:MM
  venue: string | null;
  registrationUrl: string | null;
  hasPoster: boolean;
  posterUrl: string | null;
  openToAll: boolean;
  departments: string[];
  years: number[];
  createdAt: string;
  updatedAt: string;
}

export interface AdminSession {
  authenticated: boolean;
  id: number;
  username: string;
  displayName: string;
  role: "admin" | "super_admin";
  expiresAt: string;
}

export interface AdminUserRecord {
  id: number;
  username: string;
  displayName: string;
  role: "admin" | "super_admin";
  isActive: boolean;
  createdBy: number | null;
  createdAt: string;
  updatedAt: string;
  lastLoginAt: string | null;
}

export interface DepartmentRecord {
  code: string;
  name: string;
  isSeeded: boolean;
  mergedInto: string | null;
  aliases: string[];
  studentCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface AuditLogEntry {
  id: number;
  actorId: number | null;
  actorUsername: string;
  actorRole: string;
  action: string;
  entityType: string;
  entityId: string | null;
  details: Record<string, unknown>;
  ipAddress: string | null;
  createdAt: string;
}
