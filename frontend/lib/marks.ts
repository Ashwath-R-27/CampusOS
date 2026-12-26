import { ACADEMIC_CONFIG } from "~/config/academic";
import type {
  ComputedInternalSummary,
  GradeCutoffRule,
  GradeRequirement,
  InternalMarkCourseRecord,
  MarkComponent,
} from "~/types";

/**
 * True when the portal explicitly marked this assessment component as Absent.
 */
export function isComponentAbsent(comp: Pick<MarkComponent, "isAbsent">): boolean {
  return Boolean(comp.isAbsent);
}

/**
 * True ONLY when a required component is genuinely pending mark entry (`*`).
 * Never treats an Absent component or an empty optional retest column as pending.
 */
export function isComponentPending(
  comp: Pick<MarkComponent, "value" | "isPending" | "isAbsent" | "isOptional">
): boolean {
  if (comp.isAbsent || comp.isOptional) return false;
  if (comp.isPending === true) return true;
  if (comp.isPending === false) return false;
  return comp.value === null;
}

/**
 * True when a component may be simulated with a slider.
 * Absent assessments are NEVER simulatable (neither in Pending Marks Simulator nor What-If Simulator).
 */
export function isComponentSimulatable(
  comp: Pick<MarkComponent, "key" | "value" | "isPending" | "isAbsent" | "isOptional">,
  pendingOnly: boolean
): boolean {
  if (comp.isAbsent || comp.isOptional) return false;
  if (pendingOnly) {
    return isComponentPending(comp);
  }
  return (
    comp.key === "T1" ||
    comp.key === "T2" ||
    comp.key === "T3" ||
    comp.key === "MQ2" ||
    comp.key === "IR2"
  );
}

/**
 * Exact half-up decimal rounding (avoids IEEE-754 float errors like 44.885 -> 44.88).
 */
export function roundHalfUp(val: number, decimals: number): number {
  if (!Number.isFinite(val)) return 0;
  const factor = 10 ** decimals;
  // Convert to precision-cleaned string first so 8.835 stays 8.835 (not 8.834999999999999)
  const scaled = Number(`${val.toPrecision(12)}e${decimals}`);
  return Math.floor(scaled + 0.5) / factor;
}

export interface EsePredictionOptions {
  cutoffs?: readonly GradeCutoffRule[];
  minEsePassMark?: number;
}

/**
 * Returns true ONLY for theory courses eligible for "Required End-Semester Marks"
 * and possible grade predictions. Practical/lab and CA-only courses are excluded
 * strictly from course data (never hardcoded course codes).
 */
export function isTheoryCourseForEsePrediction(
  record: Pick<
    InternalMarkCourseRecord,
    "category" | "hasEndSemesterExam" | "eseWeight" | "components"
  >
): boolean {
  if (!record.hasEndSemesterExam || record.eseWeight <= 0) return false;
  if (record.category !== "theory_at" && record.category !== "theory_ap") return false;
  if (record.components?.some((c) => c.group === "lab_ir" || c.group === "lab_plro")) {
    return false;
  }
  return true;
}

export function getEsePredictionEligibleCourses(
  courses: InternalMarkCourseRecord[]
): InternalMarkCourseRecord[] {
  return courses.filter(isTheoryCourseForEsePrediction);
}

/**
 * Computes required End-Semester Examination mark (out of 100) for every PSG Tech 2025-26 grade.
 * Formula: Required ESE = max(minEsePassMark, ceil((cutoff - internal) / weight)).
 * Any requirement above 100 is marked unachievable (`requiredEse: null`).
 */
export function calculateRequiredEse(
  internalMark: number,
  eseWeight: number,
  options: EsePredictionOptions = {}
): GradeRequirement[] {
  if (eseWeight <= 0) return [];
  const cutoffs = options.cutoffs ?? ACADEMIC_CONFIG.grading.cutoffs;
  const minEsePassMark = options.minEsePassMark ?? ACADEMIC_CONFIG.grading.minEsePassMark;

  return cutoffs.map((rule) => {
    const rawNeeded = (rule.minTotal - internalMark) / eseWeight;
    const ceiled = Math.ceil(rawNeeded - 1e-9);
    const required = Math.max(minEsePassMark, ceiled);

    if (required > 100) {
      return {
        grade: rule.grade,
        minTotal: rule.minTotal,
        points: rule.points,
        requiredEse: null,
        achievable: false,
        flooredByPassRule: false,
      };
    }

    return {
      grade: rule.grade,
      minTotal: rule.minTotal,
      points: rule.points,
      requiredEse: required,
      achievable: true,
      flooredByPassRule: ceiled < minEsePassMark,
    };
  });
}

/**
 * Evaluates a course's internal mark totals and ESE grade requirements.
 * - Supports both 2-CA (CA1, CA2) and 3-CA (CA1, CA2, CA3 -> best 2 of 3) patterns.
 * - Shows portal-published totals directly when not simulating.
 * - Uses portal max marks dynamically for scaling (`testTotalMax`, `mcqTotalMax`, `rawMax`, `convertedMax`).
 * - Uses retests (RT / RT1 / RT2 / RT3) in best-two calculation even though RT columns are hidden.
 * - Rounds the MQ average half-up to 2 decimals first (fixes Linear Algebra 44.89 & Discrete Structures 44.54).
 */
export function calculateCourseInternal(
  record: InternalMarkCourseRecord,
  simulatedValues: Record<string, number> = {},
  eseOptions: EsePredictionOptions = {}
): ComputedInternalSummary {
  const requiredComponents = record.components.filter((c) => !c.isOptional);
  const hasPending =
    Boolean(record.hasPortalPending) ||
    requiredComponents.some((c) => isComponentPending(c));

  let usesSimulation = false;
  const resolved = record.components.map((comp) => {
    // Absent components are never simulated and never treated as numeric 0/pending
    if (isComponentAbsent(comp)) {
      return { ...comp, effectiveValue: null };
    }

    const simOverride = simulatedValues[comp.key];
    const isPublished = comp.value !== null && !comp.isPending;

    if (!comp.isOptional && simOverride !== undefined) {
      const clamped = Math.max(0, Math.min(comp.max > 0 ? comp.max : simOverride, simOverride));
      if (!isPublished || clamped !== comp.value) {
        usesSimulation = true;
        return { ...comp, effectiveValue: clamped };
      }
    }

    if (isPublished) {
      return { ...comp, effectiveValue: comp.value };
    }

    return { ...comp, effectiveValue: null };
  });

  // Detect whether any optional retest (RT/RT1/RT2/RT3) enters the top-2 tests
  const regularTestEntries = resolved.filter(
    (c) => c.group === "test" && !c.isOptional && !c.isAbsent && c.effectiveValue !== null
  );
  const regularScoresDesc = regularTestEntries
    .map((c) => c.effectiveValue as number)
    .sort((a, b) => b - a);
  const retestScores = resolved
    .filter((c) => c.group === "test" && c.isOptional && !c.isAbsent && c.effectiveValue !== null)
    .map((c) => c.effectiveValue as number);
  const usedRetest =
    regularScoresDesc.length >= 2
      ? retestScores.some((r) => r > regularScoresDesc[1])
      : retestScores.length > 0;

  // Identify dropped lowest CA when 3 regular present CAs are present (3-CA best-2-of-3)
  let droppedTestKey: string | null = null;
  if (regularTestEntries.length >= 3) {
    const sortedAsc = [...regularTestEntries].sort(
      (a, b) => (a.effectiveValue as number) - (b.effectiveValue as number)
    );
    droppedTestKey = sortedAsc[0].key;
  }

  // If NOT simulating and portal already published totals, trust portal totals directly!
  if (
    !usesSimulation &&
    !hasPending &&
    record.portalRawTotal !== undefined &&
    record.portalRawTotal !== null &&
    record.portalConvertedTotal !== undefined &&
    record.portalConvertedTotal !== null
  ) {
    const convertedTotal = record.portalConvertedTotal;
    return {
      courseCode: record.courseCode,
      testTotal: record.portalTestTotal ?? null,
      mcqTotal: record.portalMcqTotal ?? null,
      rawTotal: record.portalRawTotal,
      rawMax: record.rawMax,
      convertedTotal,
      convertedMax: record.convertedMax,
      hasPending: false,
      usesSimulation: false,
      usedRetest,
      droppedTestKey,
      gradeRequirements: isTheoryCourseForEsePrediction(record)
        ? calculateRequiredEse(convertedTotal, record.eseWeight, eseOptions)
        : [],
    };
  }

  const missingRequired = resolved.some(
    (c) => isComponentPending(c) && c.effectiveValue === null
  );
  if (missingRequired) {
    return {
      courseCode: record.courseCode,
      testTotal: !usesSimulation ? (record.portalTestTotal ?? null) : null,
      mcqTotal: !usesSimulation ? (record.portalMcqTotal ?? null) : null,
      rawTotal: null,
      rawMax: record.rawMax,
      convertedTotal: null,
      convertedMax: record.convertedMax,
      hasPending,
      usesSimulation,
      usedRetest,
      droppedTestKey,
      gradeRequirements: [],
    };
  }

  let testTotal: number | null = null;
  let mcqTotal: number | null = null;
  let rawTotal = 0;
  let convertedTotal = 0;

  if (record.category === "theory_at" || record.category === "theory_ap") {
    // Best 2 tests across CA1(T1), CA2(T2), CA3(T3), RT, RT1, RT2, RT3 scaled by portal maxes.
    // Absent tests do not contribute a score; if a retest or another CA exists, best 2 are averaged.
    // If only 1 non-absent score exists (no retest), the second best-2 slot contributes 0 out of 2*caMax.
    const testComps = resolved.filter(
      (c) => c.group === "test" && !c.isAbsent && c.effectiveValue !== null
    );
    const testScores = testComps
      .map((c) => c.effectiveValue as number)
      .sort((a, b) => b - a);
    const bestTwo = testScores.slice(0, 2);
    const caMax =
      resolved.find((c) => c.group === "test" && c.max > 0)?.max ?? 30;
    const testTotalMax = record.testTotalMax ?? 30;

    if (bestTwo.length > 0) {
      const topSum = (bestTwo[0] ?? 0) + (bestTwo[1] ?? 0);
      testTotal = roundHalfUp((topSum / (2 * caMax)) * testTotalMax, 2);
    } else {
      testTotal = 0;
    }

    // Assignment sum: AP (/10) or AT1 + AT2 (/10)
    const assignmentSum = resolved
      .filter((c) => c.group === "assignment" && !c.isAbsent && c.effectiveValue !== null)
      .reduce((sum, c) => sum + (c.effectiveValue as number), 0);

    // MCQ total scaled by portal maxes — MUST round half-up to 2 decimals BEFORE summing!
    const requiredMcqCount = resolved.filter(
      (c) => c.group === "mcq" && !c.isOptional
    ).length;
    const mcqComps = resolved.filter(
      (c) => c.group === "mcq" && !c.isAbsent && c.effectiveValue !== null
    );
    const mcqScores = mcqComps.map((c) => c.effectiveValue as number);
    const mcqCompMax =
      resolved.find((c) => c.group === "mcq" && c.max > 0)?.max ?? 10;
    const mcqTotalMax = record.mcqTotalMax ?? 10;
    const mcqDenomCount = Math.max(requiredMcqCount, mcqScores.length);
    mcqTotal =
      mcqScores.length > 0 && mcqDenomCount > 0
        ? roundHalfUp(
            (mcqScores.reduce((sum, v) => sum + v, 0) / (mcqDenomCount * mcqCompMax)) *
              mcqTotalMax,
            2
          )
        : 0;

    rawTotal = roundHalfUp(testTotal + assignmentSum + mcqTotal, 2);
    convertedTotal =
      record.rawMax > 0
        ? roundHalfUp((rawTotal / record.rawMax) * record.convertedMax, 0)
        : roundHalfUp(rawTotal * 0.8, 0);
  } else if (record.category === "lab") {
    rawTotal = roundHalfUp(
      resolved.reduce((sum, c) => sum + (c.effectiveValue ?? 0), 0),
      2
    );
    convertedTotal =
      record.rawMax > 0
        ? roundHalfUp((rawTotal / record.rawMax) * record.convertedMax, 0)
        : roundHalfUp(rawTotal, 0);
  } else if (record.category === "ca_env") {
    rawTotal = roundHalfUp(
      resolved.reduce((sum, c) => sum + (c.effectiveValue ?? 0), 0),
      2
    );
    convertedTotal = roundHalfUp(rawTotal, 0);
  } else {
    rawTotal = roundHalfUp(
      resolved.reduce((sum, c) => sum + (c.effectiveValue ?? 0), 0),
      2
    );
    convertedTotal =
      !usesSimulation && record.publishedConvertedOverride !== undefined
        ? record.publishedConvertedOverride
        : Math.min(record.convertedMax, roundHalfUp(rawTotal, 0));
  }

  const gradeRequirements = isTheoryCourseForEsePrediction(record)
    ? calculateRequiredEse(convertedTotal, record.eseWeight, eseOptions)
    : [];

  return {
    courseCode: record.courseCode,
    testTotal,
    mcqTotal,
    rawTotal,
    rawMax: record.rawMax,
    convertedTotal,
    convertedMax: record.convertedMax,
    hasPending,
    usesSimulation,
    usedRetest,
    droppedTestKey,
    gradeRequirements,
  };
}

/**
 * Generates plausible marks ONLY for pending (`*`) components (including one or more
 * pending CAs in 2-CA or 3-CA terms), anchored to the student's published performance ratio.
 */
export function generatePlausiblePendingMarks(
  courses: InternalMarkCourseRecord[],
  rng: () => number = Math.random
): Record<string, Record<string, number>> {
  let globalSum = 0;
  let globalMax = 0;
  for (const c of courses) {
    for (const comp of c.components) {
      if (!comp.isOptional && comp.value !== null && !comp.isPending && comp.max > 0) {
        globalSum += comp.value;
        globalMax += comp.max;
      }
    }
  }
  const globalRatio = globalMax > 0 ? globalSum / globalMax : 0.82;

  const result: Record<string, Record<string, number>> = {};

  for (const course of courses) {
    const pending = course.components.filter((c) => isComponentPending(c));
    if (pending.length === 0) continue;

    let courseSum = 0;
    let courseMax = 0;
    for (const comp of course.components) {
      if (
        !comp.isOptional &&
        !comp.isAbsent &&
        comp.value !== null &&
        !comp.isPending &&
        comp.max > 0
      ) {
        courseSum += comp.value;
        courseMax += comp.max;
      }
    }
    const anchorRatio = courseMax > 0 ? courseSum / courseMax : globalRatio;

    const courseSim: Record<string, number> = {};
    for (const comp of pending) {
      const jitter = (rng() * 2 - 1) * 0.08;
      const targetRatio = Math.max(0.5, Math.min(0.98, anchorRatio + jitter));
      const compMax = comp.max > 0 ? comp.max : 30;
      const raw = Math.round(targetRatio * compMax * 2) / 2;
      courseSim[comp.key] = Math.max(0, Math.min(compMax, raw));
    }

    result[course.courseCode] = courseSim;
  }

  return result;
}
