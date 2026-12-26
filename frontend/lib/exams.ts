import {
  diffDays,
  getIstDateParts,
  parseIstDateTime,
  toIstTimestampMs,
} from "~/lib/date";
import type {
  ExamCategory,
  ExamEntry,
  ExamSeatingEntry,
  ExamStatus,
  ExamWithSeating,
  ExamWithStatus,
  OverviewUpcomingExamsResult,
} from "~/types";

const HHMM_RE = /^(\d{1,2}):(\d{2})$/;

function isValidSessionTime(hhmm: string | undefined | null): hhmm is string {
  if (!hhmm) return false;
  const m = HHMM_RE.exec(hhmm.trim());
  if (!m) return false;
  const h = Number(m[1]);
  const min = Number(m[2]);
  return h >= 0 && h <= 23 && min >= 0 && min <= 59 && !(h === 0 && min === 0);
}

function normalizeSlotPeriod(raw: string | undefined | null): "forenoon" | "afternoon" | null {
  const s = (raw ?? "").trim().toUpperCase();
  if (!s) return null;
  if (s === "P1" || s === "FN" || s.includes("FORE") || /\bFN\b/.test(s) || /\bP1\b/.test(s)) {
    return "forenoon";
  }
  if (s === "P2" || s === "AN" || s.includes("AFTER") || /\bAN\b/.test(s) || /\bP2\b/.test(s)) {
    return "afternoon";
  }
  return null;
}

/**
 * Determines exam status relative to `now` evaluated in Asia/Kolkata (IST).
 * A test counts as completed strictly AFTER its session END time (Asia/Kolkata),
 * never at the start of the exam day.
 */
export function getExamStatus(
  exam: Pick<ExamEntry, "date" | "startTime" | "endTime"> | string,
  now: Date | string
): ExamStatus {
  const nowDate = parseIstDateTime(now);
  const istNow = getIstDateParts(nowDate);

  if (typeof exam === "string") {
    if (exam < istNow.dateKey) return "completed";
    if (exam === istNow.dateKey) return "today";
    return "upcoming";
  }

  if (exam.date < istNow.dateKey) return "completed";
  if (exam.date > istNow.dateKey) return "upcoming";

  // Same IST calendar day: evaluate strictly against session start/end in Asia/Kolkata.
  const nowMs = nowDate.getTime();
  const hasValidEnd = isValidSessionTime(exam.endTime);
  const endMs = hasValidEnd
    ? toIstTimestampMs(exam.date, exam.endTime, 0)
    : toIstTimestampMs(exam.date, "23:59", 59);

  if (nowMs > endMs) {
    return "completed";
  }

  if (isValidSessionTime(exam.startTime)) {
    const startMs = toIstTimestampMs(exam.date, exam.startTime, 0);
    if (nowMs >= startMs && nowMs <= endMs) {
      return "in_progress";
    }
  }

  return "today";
}

function compareExamsNearestFirst(a: ExamEntry, b: ExamEntry): number {
  return (
    a.date.localeCompare(b.date) ||
    a.startTime.localeCompare(b.startTime) ||
    a.courseCode.localeCompare(b.courseCode)
  );
}

export function enrichExamsWithStatus(
  exams: ExamEntry[],
  now: Date | string,
  category?: ExamCategory
): ExamWithStatus[] {
  const istTodayKey = getIstDateParts(parseIstDateTime(now)).dateKey;
  const filtered = category ? exams.filter((e) => e.category === category) : exams;
  return filtered
    .slice()
    .sort(compareExamsNearestFirst)
    .map((exam) => ({
      ...exam,
      status: getExamStatus(exam, now),
      daysUntil: diffDays(istTodayKey, exam.date),
    }));
}

function isSeatingMatchForExam(exam: ExamEntry, seating: ExamSeatingEntry): boolean {
  const examCode = exam.courseCode.trim().toUpperCase();
  const seatCode = seating.courseCode.trim().toUpperCase();
  const examDate = exam.date.trim();
  const seatDate = (seating.date || "").trim();

  // Never pair seating from a different exam date
  if (examDate && seatDate && examDate !== seatDate) {
    return false;
  }

  // Exact examId match (with non-conflicting date already enforced above)
  if (seating.examId && seating.examId === exam.id) {
    return true;
  }

  // Match by course code + exact exam date (+ compatible session when specified)
  if (!examCode || !seatCode || examCode !== seatCode) {
    return false;
  }
  if (!examDate || !seatDate || examDate !== seatDate) {
    return false;
  }

  const examPeriod = normalizeSlotPeriod(exam.slot) ?? normalizeSlotPeriod(exam.sessionLabel);
  const seatPeriod = normalizeSlotPeriod(seating.session);
  if (examPeriod && seatPeriod && examPeriod !== seatPeriod) {
    return false;
  }

  return true;
}

/**
 * Pairs each exam strictly with the seating entry matching that exact exam
 * (never leaking semester exam halls onto CA tests or vice versa).
 */
export function joinExamsWithSeating(
  exams: ExamWithStatus[],
  seating: ExamSeatingEntry[]
): ExamWithSeating[] {
  return exams.map((exam) => {
    const exactIdMatch = seating.find(
      (s) => s.examId === exam.id && isSeatingMatchForExam(exam, s)
    );
    const matched = exactIdMatch ?? seating.find((s) => isSeatingMatchForExam(exam, s));
    return {
      ...exam,
      seating: matched,
    };
  });
}

/**
 * Returns remaining (upcoming, today, or in-progress) semester exams paired with seating details.
 */
export function getUpcomingSemesterExams(
  exams: ExamEntry[],
  seating: ExamSeatingEntry[],
  now: Date | string
): ExamWithSeating[] {
  const semesterExams = enrichExamsWithStatus(exams, now, "semester");
  const remaining = semesterExams.filter((e) => e.status !== "completed");
  return joinExamsWithSeating(remaining, seating);
}

/**
 * Computes what the Overview "Upcoming Exams" section should display:
 * - If any published CA test is upcoming or in progress: show ONLY remaining CA tests, nearest first.
 * - Show semester exams ONLY when no published CA test remains.
 * - Exam halls are matched strictly to the exams being shown.
 * - If nothing is published yet: state = "not_published".
 * - If all published exams are over: state = "completed".
 */
export function getOverviewUpcomingExams(
  exams: ExamEntry[],
  seating: ExamSeatingEntry[],
  now: Date | string
): OverviewUpcomingExamsResult {
  const caExams = enrichExamsWithStatus(exams, now, "ca2");
  const semesterExams = enrichExamsWithStatus(exams, now, "semester");

  const remainingCa = caExams.filter((e) => e.status !== "completed");
  if (remainingCa.length > 0) {
    const label = remainingCa[0].testLabel?.trim() || "CA Tests";
    return {
      state: "ca",
      category: "ca2",
      label,
      exams: joinExamsWithSeating(remainingCa, seating),
    };
  }

  const remainingSemester = semesterExams.filter((e) => e.status !== "completed");
  if (remainingSemester.length > 0) {
    const label = remainingSemester[0].examSession?.trim() || "Semester Exams";
    return {
      state: "semester",
      category: "semester",
      label,
      exams: joinExamsWithSeating(remainingSemester, seating),
    };
  }

  if (caExams.length === 0 && semesterExams.length === 0) {
    return {
      state: "not_published",
      category: null,
      label: "",
      exams: [],
    };
  }

  return {
    state: "completed",
    category: null,
    label: "",
    exams: [],
  };
}
