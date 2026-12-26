import { GRADE_POINTS } from "~/config/academic";
import { roundHalfUp } from "~/lib/marks";
import type {
  EnrolledSemesterCourse,
  GpaProgressionPoint,
  GradeLetter,
  HypotheticalSemester,
  SemesterCourseResult,
  SemesterResult,
} from "~/types";

/**
 * SGPA = Σ(credits × gradePoint) / Σ(credits), ignoring 0-credit courses.
 */
export function calculateSgpa(courses: SemesterCourseResult[]): number | null {
  let weightedSum = 0;
  let creditSum = 0;

  for (const course of courses) {
    if (course.credits <= 0) continue;
    const pts = GRADE_POINTS[course.grade] ?? course.gradePoint;
    weightedSum += course.credits * pts;
    creditSum += course.credits;
  }

  if (creditSum === 0) return null;
  return roundHalfUp(weightedSum / creditSum, 2);
}

/**
 * Sums earned credits across all published semesters (0-credit courses contribute 0).
 */
export function calculateTotalCredits(semesters: SemesterResult[]): number {
  let total = 0;
  for (const sem of semesters) {
    if (sem.status !== "published") continue;
    for (const course of sem.courses) {
      if (course.credits > 0) total += course.credits;
    }
  }
  return total;
}

/**
 * Cumulative GPA across all published semesters, ignoring 0-credit courses.
 */
export function calculateCgpa(semesters: SemesterResult[]): number | null {
  let weightedSum = 0;
  let creditSum = 0;

  for (const sem of semesters) {
    if (sem.status !== "published") continue;
    for (const course of sem.courses) {
      if (course.credits <= 0) continue;
      const pts = GRADE_POINTS[course.grade] ?? course.gradePoint;
      weightedSum += course.credits * pts;
      creditSum += course.credits;
    }
  }

  if (creditSum === 0) return null;
  return roundHalfUp(weightedSum / creditSum, 2);
}

/**
 * Builds per-semester SGPA vs running CGPA points for chart rendering.
 */
export function buildGpaProgression(semesters: SemesterResult[]): GpaProgressionPoint[] {
  const published = semesters
    .filter((s) => s.status === "published")
    .slice()
    .sort((a, b) => a.semesterNumber - b.semesterNumber);

  let runningWeighted = 0;
  let runningCredits = 0;
  const points: GpaProgressionPoint[] = [];

  for (const sem of published) {
    let semWeighted = 0;
    let semCredits = 0;

    for (const course of sem.courses) {
      if (course.credits <= 0) continue;
      const pts = GRADE_POINTS[course.grade] ?? course.gradePoint;
      semWeighted += course.credits * pts;
      semCredits += course.credits;
    }

    if (semCredits === 0) continue;

    runningWeighted += semWeighted;
    runningCredits += semCredits;

    const sgpa = roundHalfUp(semWeighted / semCredits, 2);
    const cgpa = roundHalfUp(runningWeighted / runningCredits, 2);

    points.push({
      semesterNumber: sem.semesterNumber,
      label: `Sem ${sem.semesterNumber}`,
      examSession: sem.examSession,
      sgpa,
      cgpa,
      credits: semCredits,
      cumulativeCredits: runningCredits,
      isSimulated: false,
      actualSgpa: sgpa,
      simulatedSgpa: null,
      actualCgpa: cgpa,
      simulatedCgpa: null,
    });
  }

  return points;
}

/**
 * Builds live simulated progression appending:
 * 1) Expected grades picked for the current unpublished semester's credit-bearing courses
 * 2) Hypothetical future semesters (credits + SGPA)
 * Bridges the last published point into `simulatedCgpa` so Recharts draws a continuous dashed line.
 */
export function buildSimulatedGpaProgression(
  semesters: SemesterResult[],
  currentSemesterNumber: number | null,
  currentEnrolledCourses: EnrolledSemesterCourse[],
  expectedGrades: Record<string, GradeLetter>,
  futureSemesters: HypotheticalSemester[]
): {
  points: GpaProgressionPoint[];
  projectedCurrentSgpa: number | null;
  projectedCgpa: number | null;
  projectedTotalCredits: number;
  hasSimulation: boolean;
} {
  const basePoints = buildGpaProgression(semesters);

  // Sum exact published weighted points & credits
  let runningWeighted = 0;
  let runningCredits = 0;
  for (const sem of semesters) {
    if (sem.status !== "published") continue;
    for (const c of sem.courses) {
      if (c.credits <= 0) continue;
      runningWeighted += c.credits * (GRADE_POINTS[c.grade] ?? c.gradePoint);
      runningCredits += c.credits;
    }
  }

  const points: GpaProgressionPoint[] = basePoints.map((p) => ({ ...p }));
  let hasSimulation = false;
  let projectedCurrentSgpa: number | null = null;

  // 1. Current unpublished semester expected grades (ignoring 0-credit courses)
  const creditCourses = currentEnrolledCourses.filter((c) => c.credits > 0);
  const pickedCourses = creditCourses.filter((c) => expectedGrades[c.courseCode] !== undefined);
  if (pickedCourses.length > 0) {
    let semW = 0;
    let semC = 0;
    for (const c of pickedCourses) {
      const g = expectedGrades[c.courseCode];
      semW += c.credits * GRADE_POINTS[g];
      semC += c.credits;
    }
    if (semC > 0) {
      hasSimulation = true;
      projectedCurrentSgpa = roundHalfUp(semW / semC, 2);
      runningWeighted += semW;
      runningCredits += semC;
      const nextCgpa = roundHalfUp(runningWeighted / runningCredits, 2);
      const nextSemNum =
        currentSemesterNumber ??
        (points.length > 0 ? points[points.length - 1].semesterNumber + 1 : 1);

      if (points.length > 0) {
        points[points.length - 1].simulatedCgpa = points[points.length - 1].cgpa;
      }

      points.push({
        semesterNumber: nextSemNum,
        label: `Sem ${nextSemNum} (Sim)`,
        examSession: "Simulated",
        sgpa: projectedCurrentSgpa,
        cgpa: nextCgpa,
        credits: semC,
        cumulativeCredits: runningCredits,
        isSimulated: true,
        actualSgpa: null,
        simulatedSgpa: projectedCurrentSgpa,
        actualCgpa: null,
        simulatedCgpa: nextCgpa,
      });
    }
  }

  // 2. Hypothetical future semesters
  let lastSemNum =
    points.length > 0 ? points[points.length - 1].semesterNumber : (currentSemesterNumber ?? 0);

  for (const fut of futureSemesters) {
    if (fut.credits <= 0 || fut.sgpa < 0 || fut.sgpa > 10) continue;
    if (!hasSimulation && points.length > 0) {
      points[points.length - 1].simulatedCgpa = points[points.length - 1].cgpa;
    }
    hasSimulation = true;
    lastSemNum += 1;
    runningWeighted += fut.credits * fut.sgpa;
    runningCredits += fut.credits;
    const nextCgpa = roundHalfUp(runningWeighted / runningCredits, 2);
    const roundedSgpa = roundHalfUp(fut.sgpa, 2);

    points.push({
      semesterNumber: lastSemNum,
      label: fut.label.trim() || `Sem ${lastSemNum} (Sim)`,
      examSession: "Hypothetical",
      sgpa: roundedSgpa,
      cgpa: nextCgpa,
      credits: fut.credits,
      cumulativeCredits: runningCredits,
      isSimulated: true,
      actualSgpa: null,
      simulatedSgpa: roundedSgpa,
      actualCgpa: null,
      simulatedCgpa: nextCgpa,
    });
  }

  const projectedCgpa = runningCredits > 0 ? roundHalfUp(runningWeighted / runningCredits, 2) : null;
  return {
    points,
    projectedCurrentSgpa,
    projectedCgpa,
    projectedTotalCredits: runningCredits,
    hasSimulation,
  };
}

export interface TargetCgpaResult {
  currentCgpa: number | null;
  currentCredits: number;
  requiredSgpa: number | null;
  achievable: boolean;
  alreadyAchieved: boolean;
  maxPossibleCgpa: number | null;
}

/**
 * Target CGPA calculator: given completed semesters, a target CGPA, and remaining
 * GPA credits, returns the exact average SGPA needed across the remaining credits.
 */
export function calculateTargetCgpa(
  semesters: SemesterResult[],
  targetCgpa: number,
  remainingCredits: number
): TargetCgpaResult {
  let currentWeighted = 0;
  let currentCredits = 0;

  for (const sem of semesters) {
    if (sem.status !== "published") continue;
    for (const c of sem.courses) {
      if (c.credits <= 0) continue;
      currentWeighted += c.credits * (GRADE_POINTS[c.grade] ?? c.gradePoint);
      currentCredits += c.credits;
    }
  }

  const currentCgpa =
    currentCredits > 0 ? roundHalfUp(currentWeighted / currentCredits, 2) : null;

  if (remainingCredits <= 0) {
    return {
      currentCgpa,
      currentCredits,
      requiredSgpa: null,
      achievable: currentCgpa !== null && currentCgpa >= targetCgpa,
      alreadyAchieved: currentCgpa !== null && currentCgpa >= targetCgpa,
      maxPossibleCgpa: currentCgpa,
    };
  }

  const totalCredits = currentCredits + remainingCredits;
  const maxPossibleCgpa = roundHalfUp((currentWeighted + remainingCredits * 10) / totalCredits, 2);
  const neededWeighted = targetCgpa * totalCredits - currentWeighted;
  const rawRequired = neededWeighted / remainingCredits;

  if (rawRequired <= 0) {
    return {
      currentCgpa,
      currentCredits,
      requiredSgpa: 0,
      achievable: true,
      alreadyAchieved: true,
      maxPossibleCgpa,
    };
  }

  const requiredSgpa = roundHalfUp(rawRequired, 2);
  return {
    currentCgpa,
    currentCredits,
    requiredSgpa,
    achievable: rawRequired <= 10.0 + 1e-9,
    alreadyAchieved: false,
    maxPossibleCgpa,
  };
}
