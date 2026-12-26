import type { CourseColorToken, GradeCutoffRule, GradeLetter } from "~/types";

/**
 * PSG Tech academic rules & portal configuration.
 * Absolute grading follows the PSG Tech circular for 2025-26 admissions onwards.
 */
export const ACADEMIC_CONFIG = {
  attendance: {
    /** Default minimum attendance percentage required to avoid shortage (configurable in Settings) */
    minAttendancePercent: 75,
    /** Caution threshold slightly above minimum */
    cautionAttendancePercent: 85,
    /** Whether exempted sessions count as attended for primary calculation */
    exemptionCountsAsAttended: true,
  },

  grading: {
    /** Minimum End-Semester Examination mark out of 100 required to pass (configurable) */
    minEsePassMark: 45,
    /** Minimum overall course total out of 100 required to pass */
    minTotalPassMark: 50,
    /** Theory courses: 40 internal + 60% of 100 ESE */
    theoryInternalMax: 40,
    theoryEseWeight: 0.6,
    /** Lab courses: 60 converted internal + 40% of 100 ESE */
    labInternalMax: 60,
    labEseWeight: 0.4,
    /** PSG Tech circular (2025-26 admissions onwards, absolute grading) */
    cutoffs: [
      { grade: "S", minTotal: 91, maxTotal: 100, points: 10 },
      { grade: "A+", minTotal: 81, maxTotal: 90, points: 9 },
      { grade: "A", minTotal: 71, maxTotal: 80, points: 8 },
      { grade: "B+", minTotal: 66, maxTotal: 70, points: 7 },
      { grade: "B", minTotal: 61, maxTotal: 65, points: 6.5 },
      { grade: "C+", minTotal: 56, maxTotal: 60, points: 6 },
      { grade: "C", minTotal: 50, maxTotal: 55, points: 5 },
    ] satisfies GradeCutoffRule[],
  },
} as const;

export const GRADE_POINTS: Record<GradeLetter, number> = {
  S: 10,
  "A+": 9,
  A: 8,
  "B+": 7,
  B: 6.5,
  "C+": 6,
  C: 5,
  U: 0,
  SA: 0,
  WC: 0,
};

export const ALL_GRADE_ROWS: Array<{
  grade: GradeLetter;
  marks: string;
  points: number;
  note?: string;
}> = [
  { grade: "S", marks: "91–100", points: 10 },
  { grade: "A+", marks: "81–90", points: 9 },
  { grade: "A", marks: "71–80", points: 8 },
  { grade: "B+", marks: "66–70", points: 7 },
  { grade: "B", marks: "61–65", points: 6.5 },
  { grade: "C+", marks: "56–60", points: 6 },
  { grade: "C", marks: "50–55", points: 5 },
  { grade: "U", marks: "Below 50", points: 0, note: "Reappearance" },
  { grade: "SA", marks: "—", points: 0, note: "Shortage of Attendance" },
  { grade: "WC", marks: "—", points: 0, note: "Withdrawal" },
];

/**
 * Distinct vivid course color palette; deterministically assigned to any real
 * portal course code so every semester and department stays colorful and consistent.
 */
const COURSE_COLOR_SWATCHES: CourseColorToken[] = [
  {
    hex: "#6E8BFF",
    rgb: "110, 139, 255",
    badgeBg: "rgba(110, 139, 255, 0.16)",
    badgeBorder: "rgba(110, 139, 255, 0.45)",
    badgeText: "#8BA2FF",
  },
  {
    hex: "#2DD4BF",
    rgb: "45, 212, 191",
    badgeBg: "rgba(45, 212, 191, 0.16)",
    badgeBorder: "rgba(45, 212, 191, 0.45)",
    badgeText: "#2DD4BF",
  },
  {
    hex: "#A78BFA",
    rgb: "167, 139, 250",
    badgeBg: "rgba(167, 139, 250, 0.16)",
    badgeBorder: "rgba(167, 139, 250, 0.45)",
    badgeText: "#B79CFF",
  },
  {
    hex: "#F472B6",
    rgb: "244, 114, 182",
    badgeBg: "rgba(244, 114, 182, 0.16)",
    badgeBorder: "rgba(244, 114, 182, 0.45)",
    badgeText: "#F472B6",
  },
  {
    hex: "#F59E0B",
    rgb: "245, 158, 11",
    badgeBg: "rgba(245, 158, 11, 0.16)",
    badgeBorder: "rgba(245, 158, 11, 0.45)",
    badgeText: "#F59E0B",
  },
  {
    hex: "#38BDF8",
    rgb: "56, 189, 248",
    badgeBg: "rgba(56, 189, 248, 0.16)",
    badgeBorder: "rgba(56, 189, 248, 0.45)",
    badgeText: "#38BDF8",
  },
  {
    hex: "#34D399",
    rgb: "52, 211, 153",
    badgeBg: "rgba(52, 211, 153, 0.16)",
    badgeBorder: "rgba(52, 211, 153, 0.45)",
    badgeText: "#34D399",
  },
  {
    hex: "#FB923C",
    rgb: "251, 146, 60",
    badgeBg: "rgba(251, 146, 60, 0.16)",
    badgeBorder: "rgba(251, 146, 60, 0.45)",
    badgeText: "#FB923C",
  },
  {
    hex: "#84CC16",
    rgb: "132, 204, 22",
    badgeBg: "rgba(132, 204, 22, 0.16)",
    badgeBorder: "rgba(132, 204, 22, 0.45)",
    badgeText: "#84CC16",
  },
  {
    hex: "#E879F9",
    rgb: "232, 121, 249",
    badgeBg: "rgba(232, 121, 249, 0.16)",
    badgeBorder: "rgba(232, 121, 249, 0.45)",
    badgeText: "#E879F9",
  },
];

const MENTORING_COLOR: CourseColorToken = {
  hex: "#94A3B8",
  rgb: "148, 163, 184",
  badgeBg: "rgba(148, 163, 184, 0.16)",
  badgeBorder: "rgba(148, 163, 184, 0.38)",
  badgeText: "#94A3B8",
};

export function getCourseColor(courseCode: string): CourseColorToken {
  const norm = (courseCode || "").trim().toUpperCase();
  if (!norm || norm === "TWM") return MENTORING_COLOR;
  let hash = 0;
  for (let i = 0; i < norm.length; i++) {
    hash = (hash * 31 + norm.charCodeAt(i)) >>> 0;
  }
  return COURSE_COLOR_SWATCHES[hash % COURSE_COLOR_SWATCHES.length];
}
