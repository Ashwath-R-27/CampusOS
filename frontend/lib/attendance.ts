import { ACADEMIC_CONFIG } from "~/config/academic";
import { addDays, findHolidayEntry, formatPortalDateDDMMYYYY, getWeekday } from "~/lib/date";
import type {
  AttendanceData,
  CourseAttendanceSummary,
  ExamEntry,
  HolidayEntry,
  OfficialCourseAttendance,
  OverallAttendanceSummary,
  SimulatedAttendanceMark,
} from "~/types";

export interface AttendanceCalcOptions {
  minPercent?: number;
  exemptionCountsAsAttended?: boolean;
}

export function roundPercent(value: number): number {
  return Math.round(value * 100) / 100;
}

/**
 * Formats a portal or calculated percentage cleanly without appending `.0` to integers:
 * - Portal integers: 84 -> "84%", 67 -> "67%", 100 -> "100%"
 * - Decimals: 85.42 -> "85.42%", 81.5 -> "81.5%"
 */
export function formatPortalPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (Number.isInteger(value)) return `${value}%`;
  return `${Number(value.toFixed(2))}%`;
}

export function calculateAttendancePercentage(attended: number, total: number): number {
  if (total <= 0) return 0;
  return roundPercent((attended / total) * 100);
}

/**
 * Returns the inclusive ISO lock cutoff date for a subject.
 * Everything from `from` through `to` AND anything earlier (`<= to`) is locked;
 * entries start the day after `to`.
 */
export function getCourseLockDate(
  course: Pick<OfficialCourseAttendance, "attendanceFrom" | "attendanceTo">,
  fallbackLastSyncedDate?: string | null
): string | null {
  const to = (course.attendanceTo || "").trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(to)) return to;
  const from = (course.attendanceFrom || "").trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(from)) return from;
  const fb = (fallbackLastSyncedDate || "").trim().slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(fb)) return fb;
  return null;
}

export function isCourseDateLocked(
  dateKey: string,
  course: Pick<OfficialCourseAttendance, "attendanceFrom" | "attendanceTo">,
  fallbackLastSyncedDate?: string | null
): boolean {
  const lockDate = getCourseLockDate(course, fallbackLastSyncedDate);
  return Boolean(lockDate && dateKey <= lockDate);
}

/**
 * Maximum number of consecutive future classes a student can miss
 * while remaining at or above `minPercent` (using raw hours).
 */
export function calculateSafeSkips(
  attended: number,
  total: number,
  minPercent: number = ACADEMIC_CONFIG.attendance.minAttendancePercent
): number {
  if (total <= 0 || minPercent <= 0) return 0;
  const maxTotalAllowed = Math.floor((attended * 100) / minPercent + 1e-9);
  return Math.max(0, maxTotalAllowed - total);
}

/**
 * Minimum number of consecutive future classes a student must attend
 * to reach at least `minPercent` (using raw hours).
 */
export function calculateClassesNeeded(
  attended: number,
  total: number,
  minPercent: number = ACADEMIC_CONFIG.attendance.minAttendancePercent
): number {
  if (total <= 0) return 0;
  if (attended * 100 >= minPercent * total - 1e-9) return 0;
  if (minPercent >= 100) return Infinity;
  const numerator = minPercent * total - 100 * attended;
  const denominator = 100 - minPercent;
  return Math.max(0, Math.ceil(numerator / denominator - 1e-9));
}

export type CalendarDayBlockReason =
  | "synced"
  | "no_snapshot"
  | "weekend"
  | "holiday"
  | "ca_exam"
  | "semester_exam"
  | "after_last_working_day"
  | null;

export interface CourseLockInfo {
  isLocked: boolean;
  lockedUntil: string | null;
  entriesStartDate: string | null;
}

export interface DayAvailability {
  canSimulate: boolean;
  isLocked: boolean;
  partiallyLocked?: boolean;
  hasRegularClasses: boolean;
  reasonType: CalendarDayBlockReason;
  label: string;
}

/**
 * Evaluates per-subject lock status on a specific calendar date.
 */
export function evaluateDayCourseLocks(
  dateKey: string,
  courseCodes: string[],
  official: Pick<AttendanceData, "courses" | "lastSyncedDate"> | null | undefined
): {
  allLocked: boolean;
  someLocked: boolean;
  unlockedCodes: string[];
  byCourseCode: Record<string, CourseLockInfo>;
} {
  const courseMap = new Map<string, OfficialCourseAttendance>();
  for (const c of official?.courses ?? []) {
    courseMap.set(c.courseCode.trim().toUpperCase(), c);
  }
  const fallback = official?.lastSyncedDate ?? null;

  const byCourseCode: Record<string, CourseLockInfo> = {};
  const unlockedCodes: string[] = [];
  let lockedCount = 0;

  const uniqueCodes = Array.from(new Set(courseCodes.map((c) => c.trim().toUpperCase())));
  for (const code of uniqueCodes) {
    const course = courseMap.get(code);
    const lockUntil = course
      ? getCourseLockDate(course, fallback)
      : fallback && /^\d{4}-\d{2}-\d{2}$/.test(fallback)
        ? fallback
        : null;
    const isLocked = Boolean(lockUntil && dateKey <= lockUntil);
    byCourseCode[code] = {
      isLocked,
      lockedUntil: lockUntil,
      entriesStartDate: lockUntil ? addDays(lockUntil, 1) : null,
    };
    if (isLocked) lockedCount++;
    else unlockedCodes.push(code);
  }

  return {
    allLocked: uniqueCodes.length > 0 && lockedCount === uniqueCodes.length,
    someLocked: lockedCount > 0 && lockedCount < uniqueCodes.length,
    unlockedCodes,
    byCourseCode,
  };
}

/**
 * Enforces all attendance calendar rules:
 * - Per-subject lock from `from` through `to` AND anything earlier (entries start day after `to`).
 * - No attendance or simulation on CA test days, semester exam days, holidays,
 *   weekends, or after `lastWorkingDay` — each with an explicit label.
 */
export function evaluateCalendarDayAvailability(
  dateKey: string,
  ctx: {
    hasAttendanceSnapshot?: boolean;
    lastSyncedDate?: string | null;
    lastWorkingDay?: string | null;
    holidays: HolidayEntry[];
    exams: ExamEntry[];
    courses?: OfficialCourseAttendance[];
    scheduledCourseCodes?: string[];
  }
): DayAvailability {
  const holiday = findHolidayEntry(dateKey, ctx.holidays);
  if (holiday?.isHoliday) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: false,
      reasonType: "holiday",
      label: `Holiday · ${holiday.name}`,
    };
  }

  const dow = getWeekday(dateKey);
  if (dow === 0 || dow === 6) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: false,
      reasonType: "weekend",
      label: "Weekend",
    };
  }

  const dayExams = ctx.exams.filter((e) => e.date === dateKey);
  if (dayExams.some((e) => e.category === "semester")) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: false,
      reasonType: "semester_exam",
      label: "Semester Exam Day",
    };
  }
  if (dayExams.some((e) => e.category === "ca2")) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: false,
      reasonType: "ca_exam",
      label: "CA Test Day",
    };
  }

  if (ctx.lastWorkingDay && dateKey > ctx.lastWorkingDay) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: false,
      reasonType: "after_last_working_day",
      label: "After Last Working Day",
    };
  }

  if (ctx.hasAttendanceSnapshot === false) {
    return {
      canSimulate: false,
      isLocked: false,
      hasRegularClasses: true,
      reasonType: "no_snapshot",
      label: "Yet to be Published",
    };
  }

  // Per-subject lock check when courses & scheduled courses on this day are supplied
  if (ctx.courses && ctx.courses.length > 0 && ctx.scheduledCourseCodes && ctx.scheduledCourseCodes.length > 0) {
    const lockEval = evaluateDayCourseLocks(dateKey, ctx.scheduledCourseCodes, {
      courses: ctx.courses,
      lastSyncedDate: ctx.lastSyncedDate ?? "",
    });
    if (lockEval.allLocked) {
      const lockDates = Object.values(lockEval.byCourseCode)
        .map((x) => x.lockedUntil)
        .filter((d): d is string => Boolean(d));
      const maxLocked = lockDates.sort().at(-1) ?? ctx.lastSyncedDate ?? "";
      return {
        canSimulate: false,
        isLocked: true,
        partiallyLocked: false,
        hasRegularClasses: true,
        reasonType: "synced",
        label: maxLocked
          ? `Locked through ${formatPortalDateDDMMYYYY(maxLocked)}`
          : "Locked",
      };
    }
    if (lockEval.someLocked) {
      return {
        canSimulate: true,
        isLocked: false,
        partiallyLocked: true,
        hasRegularClasses: true,
        reasonType: null,
        label: "Partially Locked (Some Subjects Open)",
      };
    }
    return {
      canSimulate: true,
      isLocked: false,
      partiallyLocked: false,
      hasRegularClasses: true,
      reasonType: null,
      label: "Working Day",
    };
  }

  // Fallback global lock when caller doesn't pass per-subject lists
  if (ctx.lastSyncedDate && dateKey <= ctx.lastSyncedDate) {
    return {
      canSimulate: false,
      isLocked: true,
      hasRegularClasses: true,
      reasonType: "synced",
      label: `Attendance up to ${ctx.lastSyncedDate}`,
    };
  }

  return {
    canSimulate: true,
    isLocked: false,
    hasRegularClasses: true,
    reasonType: null,
    label: "Working Day",
  };
}

/**
 * Computes per-subject official + projected attendance consistently across the app.
 * - Enforces PER-SUBJECT locking: only simulated marks STRICTLY AFTER that subject's
 *   `attendanceTo` date (starting `attendanceTo + 1 day`) are applied.
 * - When a subject has no simulated marks, displays the portal's percentages as given
 *   (e.g. 5/6 -> 84, 4/6 -> 67).
 * - Shortage (`meetsMinimum`), `safeSkips`, and `classesNeeded` ALWAYS use raw hours.
 * - Portal `present` excludes `exempted`:
 *     exemptionCounts=true  => attended = present + exempted
 *     exemptionCounts=false => attended = present
 */
export function calculateProjectedAttendance(
  official: AttendanceData,
  simulatedMarks: SimulatedAttendanceMark[],
  options: AttendanceCalcOptions = {}
): OverallAttendanceSummary {
  const minPercent = options.minPercent ?? ACADEMIC_CONFIG.attendance.minAttendancePercent;
  const exemptionCounts =
    options.exemptionCountsAsAttended ?? ACADEMIC_CONFIG.attendance.exemptionCountsAsAttended;

  const courseByCode = new Map<string, OfficialCourseAttendance>();
  for (const c of official.courses) {
    courseByCode.set(c.courseCode.trim().toUpperCase(), c);
  }

  const deltaByCourse = new Map<
    string,
    { present: number; exempted: number; absent: number; total: number }
  >();

  const seenSlots = new Set<string>();
  let appliedSimulatedMarksCount = 0;
  let ignoredStaleMarksCount = 0;

  for (const mark of simulatedMarks) {
    const normCode = mark.courseCode.trim().toUpperCase();
    const course = courseByCode.get(normCode);
    if (!course) {
      continue;
    }
    if (isCourseDateLocked(mark.date, course, official.lastSyncedDate)) {
      ignoredStaleMarksCount++;
      continue;
    }
    const slotKey = `${mark.date}|${mark.period}`;
    if (seenSlots.has(slotKey)) continue;
    seenSlots.add(slotKey);

    const bucket = deltaByCourse.get(normCode) ?? {
      present: 0,
      exempted: 0,
      absent: 0,
      total: 0,
    };

    if (mark.status === "present") bucket.present++;
    else if (mark.status === "exemption") bucket.exempted++;
    else if (mark.status === "absent") bucket.absent++;
    bucket.total++;

    deltaByCourse.set(normCode, bucket);
    appliedSimulatedMarksCount++;
  }

  let overallTotal = 0;
  let overallPresent = 0;
  let overallExempted = 0;
  let overallAbsent = 0;

  const courses: CourseAttendanceSummary[] = official.courses.map((course) => {
    const normCode = course.courseCode.trim().toUpperCase();
    const delta = deltaByCourse.get(normCode) ?? {
      present: 0,
      exempted: 0,
      absent: 0,
      total: 0,
    };

    const present = course.present + delta.present;
    const exempted = course.exempted + delta.exempted;
    const absent = course.absent + delta.absent;
    const total = course.total + delta.total;
    const attended = present + (exemptionCounts ? exempted : 0);

    const rawPercentage = calculateAttendancePercentage(attended, total);
    const rawRegularPercentage = calculateAttendancePercentage(present, total);
    const rawExemptionPercentage = calculateAttendancePercentage(present + exempted, total);

    const regularPercentage =
      delta.total === 0 && course.percentage !== undefined
        ? course.percentage
        : rawRegularPercentage;

    const exemptionPercentage =
      delta.total === 0 && course.exemptionPercentage !== undefined
        ? course.exemptionPercentage
        : rawExemptionPercentage;

    const medicalExemptionPercentage =
      delta.total === 0 && course.medicalExemptionPercentage !== undefined
        ? course.medicalExemptionPercentage
        : delta.total === 0 && course.exemptionPercentage !== undefined
          ? course.exemptionPercentage
          : rawExemptionPercentage;

    // Show portal's exact percentage as given when unmodified; raw-hour projection when simulated
    const percentage =
      delta.total === 0
        ? exemptionCounts
          ? exemptionPercentage
          : regularPercentage
        : rawPercentage;

    // Raw-hour threshold check (never based on rounded/ceilinged portal percentage)
    const meetsMinimum = total > 0 ? attended * 100 >= minPercent * total - 1e-9 : true;

    const lockDate = getCourseLockDate(course, official.lastSyncedDate);
    const attendanceFrom = (course.attendanceFrom || "").trim().slice(0, 10) || null;
    const attendanceTo = (course.attendanceTo || "").trim().slice(0, 10) || null;
    const entriesStartDate = lockDate ? addDays(lockDate, 1) : null;

    overallTotal += total;
    overallPresent += present;
    overallExempted += exempted;
    overallAbsent += absent;

    return {
      courseCode: course.courseCode,
      courseName: course.courseName,
      total,
      present,
      exempted,
      absent,
      attended,
      percentage,
      rawPercentage,
      regularPercentage,
      exemptionPercentage,
      medicalExemptionPercentage,
      attendanceFrom,
      attendanceTo,
      entriesStartDate,
      safeSkips: meetsMinimum ? calculateSafeSkips(attended, total, minPercent) : 0,
      classesNeeded: meetsMinimum ? 0 : calculateClassesNeeded(attended, total, minPercent),
      meetsMinimum,
      simulatedDelta: delta,
    };
  });

  const overallAttended = overallPresent + (exemptionCounts ? overallExempted : 0);
  const overallPercentage = calculateAttendancePercentage(overallAttended, overallTotal);
  const overallRegularPercentage = calculateAttendancePercentage(overallPresent, overallTotal);
  const overallMeets =
    overallTotal > 0 ? overallAttended * 100 >= minPercent * overallTotal - 1e-9 : true;

  return {
    total: overallTotal,
    present: overallPresent,
    exempted: overallExempted,
    absent: overallAbsent,
    attended: overallAttended,
    percentage: overallPercentage,
    regularPercentage: overallRegularPercentage,
    safeSkips: overallMeets ? calculateSafeSkips(overallAttended, overallTotal, minPercent) : 0,
    classesNeeded: overallMeets
      ? 0
      : calculateClassesNeeded(overallAttended, overallTotal, minPercent),
    meetsMinimum: overallMeets,
    appliedSimulatedMarksCount,
    ignoredStaleMarksCount,
    courses,
  };
}

export function getOfficialAttendanceSummary(
  official: AttendanceData,
  options: AttendanceCalcOptions = {}
): OverallAttendanceSummary {
  return calculateProjectedAttendance(official, [], options);
}

/**
 * Per-course What-If slider projection (always on raw hours, starting after `to`):
 * - delta > 0 => attend next `delta` classes
 * - delta < 0 => miss next `|delta|` classes
 */
export function calculateCourseWhatIf(
  course: CourseAttendanceSummary,
  deltaClasses: number,
  minPercent: number = ACADEMIC_CONFIG.attendance.minAttendancePercent
) {
  const addedTotal = Math.abs(deltaClasses);
  const addedAttended = deltaClasses > 0 ? deltaClasses : 0;
  const newAttended = course.attended + addedAttended;
  const newTotal = course.total + addedTotal;
  const newPercentage = calculateAttendancePercentage(newAttended, newTotal);
  const meetsMinimum = newTotal > 0 ? newAttended * 100 >= minPercent * newTotal - 1e-9 : true;

  return {
    attended: newAttended,
    total: newTotal,
    percentage: newPercentage,
    meetsMinimum,
    safeSkips: meetsMinimum ? calculateSafeSkips(newAttended, newTotal, minPercent) : 0,
    classesNeeded: meetsMinimum ? 0 : calculateClassesNeeded(newAttended, newTotal, minPercent),
  };
}
