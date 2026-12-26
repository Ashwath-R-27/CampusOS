import { ACADEMIC_CONFIG } from "~/config/academic";
import { addDays, getWeekday } from "~/lib/date";
import type {
  AttendanceData,
  ExamEntry,
  HolidayEntry,
  TimetableData,
} from "~/types";

export const BUNK_TARGET_PERCENT = 75;

export type LastWorkingDaySource = "portal" | "admin" | null;
export type BunkCourseStatus = "ready" | "cannot_reach" | "yet_to_be_published";

export interface BunkAllowanceResult {
  attended: number;
  conducted: number;
  classesLeft: number;
  currentPercentage: number;
  belowTarget: boolean;
  classesNeeded: number;
  rawBunks: number;
  bunksPossible: number | null;
  canReachTarget: boolean;
  bestPossiblePercentage: number;
  targetPercent: number;
  status: "ready" | "cannot_reach";
  message: string | null;
}

export interface CourseBunkSummary {
  courseCode: string;
  courseName: string;
  conducted: number;
  attended: number;
  present: number;
  exempted: number;
  absent: number;
  attendanceFrom: string | null;
  attendanceUpTo: string | null;
  entriesStartDate: string | null;
  currentPercentage: number;
  belowTarget: boolean;
  classesNeeded: number | null;
  classesLeft: number | null;
  rawBunks: number | null;
  bunksPossible: number | null;
  bunksWithoutExemption: number | null;
  bunksWithExemption: number | null;
  canReachTarget: boolean | null;
  bestPossiblePercentage: number | null;
  targetPercent: number;
  status: BunkCourseStatus;
  message: string | null;
}

export interface BunkCalculatorResult {
  status: "ready" | "yet_to_be_published" | "not_published";
  message: string | null;
  targetPercent: number;
  exemptionCountsAsAttended: boolean;
  attendanceUpTo: string | null;
  lastWorkingDay: string | null;
  lastWorkingDaySource: LastWorkingDaySource;
  portalLastWorkingDay: string | null;
  adminLastWorkingDay: string | null;
  courses: CourseBunkSummary[];
  byCourseCode: Record<string, CourseBunkSummary>;
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function normalizeIsoDate(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const s = raw.trim().slice(0, 10);
  return ISO_DATE_RE.test(s) ? s : null;
}

function roundPct(value: number): number {
  return Math.round(value * 100) / 100;
}

/**
 * Resolves the authoritative Last Working Day for the Bunk Calculator:
 * 1. Portal academic schedule last working day
 * 2. Otherwise Admin setting
 * 3. Otherwise null ("Yet to be Published")
 */
export function resolveLastWorkingDay(
  portalLastWorkingDay: string | null | undefined,
  adminLastWorkingDay: string | null | undefined
): { lastWorkingDay: string | null; source: LastWorkingDaySource } {
  const portal = normalizeIsoDate(portalLastWorkingDay);
  if (portal) return { lastWorkingDay: portal, source: "portal" };
  const admin = normalizeIsoDate(adminLastWorkingDay);
  if (admin) return { lastWorkingDay: admin, source: "admin" };
  return { lastWorkingDay: null, source: null };
}

/**
 * Computes bunks possible for a single subject using scaled integer math on RAW hours
 * (never rounded portal percentages):
 *   T = conducted, P = attended, R = classesLeft, target = 75%
 *   Bunks possible = min(R, floor(P + R - 0.75 * (T + R)))
 */
export function calculateBunkAllowance(
  attended: number,
  conducted: number,
  classesLeft: number,
  targetPercent: number = BUNK_TARGET_PERCENT
): BunkAllowanceResult {
  const p = Math.max(0, Math.trunc(attended));
  const t = Math.max(0, Math.trunc(conducted));
  const r = Math.max(0, Math.trunc(classesLeft));

  const scaledTarget = Math.round(targetPercent * 100); // 7500 for 75%
  const currentPercentage = t > 0 ? roundPct((p / t) * 100) : 0;
  const belowTarget = t > 0 && 10000 * p < scaledTarget * t;

  const totalFinal = t + r;
  const bestPossiblePercentage = totalFinal > 0 ? roundPct(((p + r) / totalFinal) * 100) : 0;

  const numerator = 10000 * (p + r) - scaledTarget * totalFinal;
  const rawBunks = Math.min(r, Math.floor(numerator / 10000));

  let classesNeeded = 0;
  if (belowTarget && scaledTarget < 10000) {
    const deficit = scaledTarget * t - 10000 * p;
    const denom = 10000 - scaledTarget;
    classesNeeded = Math.max(0, Math.ceil(deficit / denom));
  }

  const targetLabel = `${targetPercent}%`;

  if (rawBunks < 0) {
    return {
      attended: p,
      conducted: t,
      classesLeft: r,
      currentPercentage,
      belowTarget,
      classesNeeded,
      rawBunks,
      bunksPossible: null,
      canReachTarget: false,
      bestPossiblePercentage,
      targetPercent,
      status: "cannot_reach",
      message: belowTarget
        ? `Below ${targetLabel} — no recovery possible`
        : `Cannot reach ${targetLabel}`,
    };
  }

  return {
    attended: p,
    conducted: t,
    classesLeft: r,
    currentPercentage,
    belowTarget,
    classesNeeded,
    rawBunks,
    bunksPossible: rawBunks,
    canReachTarget: true,
    bestPossiblePercentage,
    targetPercent,
    status: "ready",
    message: null,
  };
}

/**
 * Counts remaining scheduled periods per subject strictly AFTER `afterDate`
 * (starting the day after `to`) up to and including `lastWorkingDay`,
 * excluding weekends, active holidays, and exam days (CA tests + semester exams).
 * Labs count every period.
 */
export function countRemainingClassesByCourse(
  timetable: TimetableData | null | undefined,
  afterDate: string | null | undefined,
  lastWorkingDay: string | null | undefined,
  holidays: HolidayEntry[] = [],
  exams: ExamEntry[] = []
): Record<string, number> | null {
  const startAfter = normalizeIsoDate(afterDate);
  const endInclusive = normalizeIsoDate(lastWorkingDay);
  if (!startAfter || !endInclusive) return null;
  if (!timetable || !Array.isArray(timetable.schedule) || timetable.schedule.length === 0) {
    return null;
  }

  const slotsByWeekday = new Map<number, string[]>();
  for (const row of timetable.schedule) {
    const codes = (row.slots ?? [])
      .filter((c): c is string => typeof c === "string" && c.trim().length > 0)
      .map((c) => c.trim().toUpperCase());
    slotsByWeekday.set(row.day, codes);
  }
  if (slotsByWeekday.size === 0) return null;

  const blockedDates = new Set<string>();
  for (const h of holidays) {
    if (h.isHidden || !h.isHoliday) continue;
    const d = normalizeIsoDate(h.date);
    if (d) blockedDates.add(d);
  }
  for (const ex of exams) {
    const d = normalizeIsoDate(ex.date);
    if (d) blockedDates.add(d);
  }

  const counts: Record<string, number> = {};
  let cursor = addDays(startAfter, 1);
  // Guard against unreasonable multi-year ranges (> 400 days)
  let steps = 0;
  while (cursor <= endInclusive && steps < 400) {
    steps++;
    const dow = getWeekday(cursor); // 0=Sun, 1=Mon..5=Fri, 6=Sat
    if (dow >= 1 && dow <= 5 && !blockedDates.has(cursor)) {
      const codes = slotsByWeekday.get(dow);
      if (codes) {
        for (const code of codes) {
          counts[code] = (counts[code] ?? 0) + 1;
        }
      }
    }
    cursor = addDays(cursor, 1);
  }

  return counts;
}

/**
 * Formats the per-subject bunk label cleanly:
 * - When exemptions are toggled ON and `exempted > 0`: e.g. "2 exemp + 3 bunks"
 * - Otherwise: "3 bunks" (or "1 bunk")
 */
export function formatBunkAllowanceLabel(
  bunk: Pick<CourseBunkSummary, "bunksPossible" | "exempted">,
  includeExemptions: boolean
): string {
  const bunks = bunk.bunksPossible ?? 0;
  const bunkWord = bunks === 1 ? "bunk" : "bunks";
  if (includeExemptions && bunk.exempted > 0) {
    return `${bunk.exempted} exemp + ${bunks} ${bunkWord}`;
  }
  return `${bunks} ${bunkWord}`;
}

export function computeBunkCalculator(params: {
  attendance: AttendanceData | null | undefined;
  timetable: TimetableData | null | undefined;
  holidays?: HolidayEntry[];
  exams?: ExamEntry[];
  portalLastWorkingDay?: string | null;
  adminLastWorkingDay?: string | null;
  targetPercent?: number;
  exemptionCountsAsAttended?: boolean;
}): BunkCalculatorResult {
  const targetPercent = params.targetPercent ?? BUNK_TARGET_PERCENT;
  const exemptionCounts =
    params.exemptionCountsAsAttended ?? ACADEMIC_CONFIG.attendance.exemptionCountsAsAttended;
  const { lastWorkingDay, source } = resolveLastWorkingDay(
    params.portalLastWorkingDay,
    params.adminLastWorkingDay
  );
  const portalLwd = normalizeIsoDate(params.portalLastWorkingDay);
  const adminLwd = normalizeIsoDate(params.adminLastWorkingDay);

  const attendance = params.attendance;
  const globalUpTo = normalizeIsoDate(attendance?.lastSyncedDate);
  if (!attendance || !attendance.courses.some((c) => c.total > 0)) {
    return {
      status: "not_published",
      message: "Yet to be Published",
      targetPercent,
      exemptionCountsAsAttended: exemptionCounts,
      attendanceUpTo: null,
      lastWorkingDay,
      lastWorkingDaySource: source,
      portalLastWorkingDay: portalLwd,
      adminLastWorkingDay: adminLwd,
      courses: [],
      byCourseCode: {},
    };
  }

  const countsCache = new Map<string, Record<string, number> | null>();
  const getCountsFor = (upTo: string | null): Record<string, number> | null => {
    if (!upTo || !lastWorkingDay) return null;
    if (!countsCache.has(upTo)) {
      countsCache.set(
        upTo,
        countRemainingClassesByCourse(
          params.timetable,
          upTo,
          lastWorkingDay,
          params.holidays ?? [],
          params.exams ?? []
        )
      );
    }
    return countsCache.get(upTo) ?? null;
  };

  const courses: CourseBunkSummary[] = [];
  const byCourseCode: Record<string, CourseBunkSummary> = {};

  for (const c of attendance.courses) {
    const code = c.courseCode.trim().toUpperCase();
    const conducted = Math.max(0, Math.trunc(c.total));
    const present = Math.max(0, Math.trunc(c.present));
    const exempted = Math.max(0, Math.trunc(c.exempted));
    const absent = Math.max(0, Math.trunc(c.absent));
    // Portal `present` excludes `exempted`
    const attended = present + (exemptionCounts ? exempted : 0);
    const currentPercentage = conducted > 0 ? roundPct((attended / conducted) * 100) : 0;
    const courseFrom = normalizeIsoDate(c.attendanceFrom);
    const courseUpTo = normalizeIsoDate(c.attendanceTo) ?? courseFrom ?? globalUpTo;
    const entriesStartDate = courseUpTo ? addDays(courseUpTo, 1) : null;

    const counts = getCountsFor(courseUpTo);
    let summary: CourseBunkSummary;
    if (!counts) {
      const scaledTarget = Math.round(targetPercent * 100);
      const belowTarget = conducted > 0 && 10000 * attended < scaledTarget * conducted;
      summary = {
        courseCode: code,
        courseName: c.courseName || code,
        conducted,
        attended,
        present,
        exempted,
        absent,
        attendanceFrom: courseFrom,
        attendanceUpTo: courseUpTo,
        entriesStartDate,
        currentPercentage,
        belowTarget,
        classesNeeded: null,
        classesLeft: null,
        rawBunks: null,
        bunksPossible: null,
        bunksWithoutExemption: null,
        bunksWithExemption: null,
        canReachTarget: null,
        bestPossiblePercentage: null,
        targetPercent,
        status: "yet_to_be_published",
        message: "Yet to be Published",
      };
    } else {
      const classesLeft = counts[code] ?? 0;
      const calc = calculateBunkAllowance(attended, conducted, classesLeft, targetPercent);
      const calcRegular = calculateBunkAllowance(present, conducted, classesLeft, targetPercent);
      const calcWithExemp = calculateBunkAllowance(
        present + exempted,
        conducted,
        classesLeft,
        targetPercent
      );
      summary = {
        courseCode: code,
        courseName: c.courseName || code,
        conducted,
        attended,
        present,
        exempted,
        absent,
        attendanceFrom: courseFrom,
        attendanceUpTo: courseUpTo,
        entriesStartDate,
        currentPercentage: calc.currentPercentage,
        belowTarget: calc.belowTarget,
        classesNeeded: calc.classesNeeded,
        classesLeft: calc.classesLeft,
        rawBunks: calc.rawBunks,
        bunksPossible: calc.bunksPossible,
        bunksWithoutExemption: calcRegular.bunksPossible,
        bunksWithExemption: calcWithExemp.bunksPossible,
        canReachTarget: calc.canReachTarget,
        bestPossiblePercentage: calc.bestPossiblePercentage,
        targetPercent: calc.targetPercent,
        status: calc.status,
        message: calc.message,
      };
    }
    courses.push(summary);
    byCourseCode[code] = summary;
  }

  const hasTimetable = Boolean(params.timetable && params.timetable.schedule.length > 0);
  const anyReady = courses.some((c) => c.status === "ready" || c.status === "cannot_reach");
  const overallStatus = lastWorkingDay && hasTimetable && anyReady ? "ready" : "yet_to_be_published";

  return {
    status: overallStatus,
    message: overallStatus === "ready" ? null : "Yet to be Published",
    targetPercent,
    exemptionCountsAsAttended: exemptionCounts,
    attendanceUpTo: globalUpTo,
    lastWorkingDay,
    lastWorkingDaySource: source,
    portalLastWorkingDay: portalLwd,
    adminLastWorkingDay: adminLwd,
    courses,
    byCourseCode,
  };
}
