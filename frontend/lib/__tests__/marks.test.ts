import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  MarksSimulatorSection,
  RequiredEndSemesterMarksSection,
  TheoryCell,
} from "@/components/views/InternalMarks";
import {
  calculateCourseInternal,
  calculateRequiredEse,
  generatePlausiblePendingMarks,
  getEsePredictionEligibleCourses,
  isComponentAbsent,
  isComponentPending,
  isComponentSimulatable,
  isTheoryCourseForEsePrediction,
  roundHalfUp,
} from "~/lib/marks";
import { buildSimulatedGpaProgression } from "~/lib/results";
import type { InternalMarkCourseRecord } from "~/types";

function makeTheory(
  courseCode: string,
  courseName: string,
  category: "theory_at" | "theory_ap",
  comps: InternalMarkCourseRecord["components"]
): InternalMarkCourseRecord {
  return {
    courseCode,
    courseName,
    category,
    hasEndSemesterExam: true,
    eseWeight: 0.6,
    rawMax: 50,
    convertedMax: 40,
    components: comps,
  };
}

describe("internal marks rounding & PSG Tech 2025-26 absolute grading", () => {
  it("fixes the MQ rounding bug: Linear Algebra = 44.89 and Discrete Structures = 44.54", () => {
    expect(roundHalfUp((9 + 8.67) / 2, 2)).toBe(8.84);

    const linearAlgebra = makeTheory("23Z301", "Linear Algebra", "theory_at", [
      { key: "T1", label: "T1", max: 30, value: 26.1, group: "test" },
      { key: "T2", label: "T2", max: 30, value: 28.5, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 4.6, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 4.15, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 8.67, group: "mcq" },
    ]);

    const discreteStructures = makeTheory("23Z304", "Discrete Structures", "theory_at", [
      { key: "T1", label: "T1", max: 30, value: 27.3, group: "test" },
      { key: "T2", label: "T2", max: 30, value: 26.1, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 4, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 5, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 8.67, group: "mcq" },
    ]);

    const laSum = calculateCourseInternal(linearAlgebra);
    expect(laSum.mcqTotal).toBe(8.84);
    expect(laSum.rawTotal).toBe(44.89);
    expect(laSum.convertedTotal).toBe(36);

    const dsSum = calculateCourseInternal(discreteStructures);
    expect(dsSum.mcqTotal).toBe(8.84);
    expect(dsSum.rawTotal).toBe(44.54);
    expect(dsSum.convertedTotal).toBe(36);
  });

  it("matches PSG Tech 2025-26 absolute grading test case: internal 37/40 -> S 90, A+ 74, A 57, B+ 49, B 45, C+ 45, C 45", () => {
    const reqs = calculateRequiredEse(37, 0.6);
    const byGrade = Object.fromEntries(reqs.map((r) => [r.grade, r.requiredEse]));
    expect(byGrade["S"]).toBe(90);
    expect(byGrade["A+"]).toBe(74);
    expect(byGrade["A"]).toBe(57);
    expect(byGrade["B+"]).toBe(49);
    expect(byGrade["B"]).toBe(45);
    expect(byGrade["C+"]).toBe(45);
    expect(byGrade["C"]).toBe(45);

    // Check grade points follow PSG 2025-26 circular (B = 6.5, C+ = 6, B+ = 7)
    const pts = Object.fromEntries(reqs.map((r) => [r.grade, r.points]));
    expect(pts["B+"]).toBe(7);
    expect(pts["B"]).toBe(6.5);
    expect(pts["C+"]).toBe(6);
    expect(pts["C"]).toBe(5);
  });

  it("respects configurable minEsePassMark", () => {
    const reqs = calculateRequiredEse(37, 0.6, { minEsePassMark: 50 });
    const byGrade = Object.fromEntries(reqs.map((r) => [r.grade, r.requiredEse]));
    expect(byGrade["B+"]).toBe(50);
    expect(byGrade["B"]).toBe(50);
  });

  it("marks grades requiring > 100 ESE as not achievable", () => {
    const reqs = calculateRequiredEse(28, 0.6);
    const sGrade = reqs.find((r) => r.grade === "S")!;
    expect(sGrade.achievable).toBe(false);
    expect(sGrade.requiredEse).toBeNull();
  });

  it("uses hidden retest RT in best-two calculation and flags usedRetest", () => {
    const coa = makeTheory("23Z302", "COA", "theory_at", [
      { key: "T1", label: "T1", max: 30, value: 24.9, group: "test" },
      { key: "T2", label: "T2", max: 30, value: 24, group: "test" },
      { key: "RT", label: "RT", max: 30, value: 29, isOptional: true, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 4.5, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 4, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 7, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 4, group: "mcq" },
    ]);
    const summary = calculateCourseInternal(coa);
    expect(summary.usedRetest).toBe(true);
    expect(summary.testTotal).toBe(26.95);
    expect(summary.rawTotal).toBe(40.95);
    expect(summary.convertedTotal).toBe(33);
  });

  it("shows portal totals directly when not simulating and simulates pending * components", () => {
    const pendingCourse = makeTheory("23Z303", "Data Structures", "theory_ap", [
      { key: "T1", label: "T1", max: 30, value: 28.2, group: "test" },
      { key: "T2", label: "T2", max: 30, value: null, isPending: true, group: "test" },
      { key: "AP", label: "AP", max: 10, value: 9.5, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: null, isPending: true, group: "mcq" },
    ]);

    const withoutSim = calculateCourseInternal(pendingCourse);
    expect(withoutSim.hasPending).toBe(true);
    expect(withoutSim.convertedTotal).toBeNull();

    const sim = generatePlausiblePendingMarks([pendingCourse], () => 0.5);
    const withSim = calculateCourseInternal(pendingCourse, sim["23Z303"]);
    expect(withSim.usesSimulation).toBe(true);
    expect(withSim.convertedTotal).not.toBeNull();
    expect(withSim.gradeRequirements).toHaveLength(7);
  });

  it("computes best 2 of 3 CAs in 3-CA pattern and identifies dropped CA", () => {
    const osCourse = makeTheory("23Z401", "Operating Systems", "theory_at", [
      { key: "T1", label: "CA1", max: 30, value: 28, group: "test" },
      { key: "T2", label: "CA2", max: 30, value: 20, group: "test" },
      { key: "T3", label: "CA3", max: 30, value: 26, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 4.5, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 4.5, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 8, group: "mcq" },
    ]);

    const summary = calculateCourseInternal(osCourse);
    expect(summary.testTotal).toBe(27);
    expect(summary.droppedTestKey).toBe("T2");
    expect(summary.mcqTotal).toBe(8.5);
    expect(summary.rawTotal).toBe(44.5);
    expect(summary.convertedTotal).toBe(36);
  });

  it("simulates one, two, or all three pending CAs in 3-CA pattern", () => {
    const onePending = makeTheory("23Z402", "Database Systems", "theory_at", [
      { key: "T1", label: "CA1", max: 30, value: 27, group: "test" },
      { key: "T2", label: "CA2", max: 30, value: 21, group: "test" },
      { key: "T3", label: "CA3", max: 30, value: null, isPending: true, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 5, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 4, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 8, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 9, group: "mcq" },
    ]);

    const simHigh = calculateCourseInternal(onePending, { T3: 29 });
    expect(simHigh.usesSimulation).toBe(true);
    expect(simHigh.testTotal).toBe(28); // best 2 of [27, 21, 29]
    expect(simHigh.droppedTestKey).toBe("T2");

    const twoPending = makeTheory("23Z403", "Computer Networks", "theory_ap", [
      { key: "T1", label: "CA1", max: 30, value: 24, group: "test" },
      { key: "T2", label: "CA2", max: 30, value: null, isPending: true, group: "test" },
      { key: "T3", label: "CA3", max: 30, value: null, isPending: true, group: "test" },
      { key: "AP", label: "AP", max: 10, value: 9, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 8, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 8, group: "mcq" },
    ]);
    const seeded = generatePlausiblePendingMarks([twoPending], () => 0.5);
    expect(seeded["23Z403"].T2).toBeDefined();
    expect(seeded["23Z403"].T3).toBeDefined();
    const simTwo = calculateCourseInternal(twoPending, { T2: 26, T3: 28 });
    expect(simTwo.testTotal).toBe(27); // best 2 of [24, 26, 28]
    expect(simTwo.droppedTestKey).toBe("T1");

    const allThreePending = makeTheory("23Z405", "AI", "theory_ap", [
      { key: "T1", label: "CA1", max: 30, value: null, isPending: true, group: "test" },
      { key: "T2", label: "CA2", max: 30, value: null, isPending: true, group: "test" },
      { key: "T3", label: "CA3", max: 30, value: null, isPending: true, group: "test" },
      { key: "AP", label: "AP", max: 10, value: 8, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 9, group: "mcq" },
    ]);
    const seeded3 = generatePlausiblePendingMarks([allThreePending], () => 0.5);
    expect(Object.keys(seeded3["23Z405"]).sort()).toEqual(["T1", "T2", "T3"]);
    const simThree = calculateCourseInternal(allThreePending, seeded3["23Z405"]);
    expect(simThree.convertedTotal).not.toBeNull();
  });

  it("scales 3-CA totals dynamically using portal maximum marks", () => {
    const scaledCourse: InternalMarkCourseRecord = {
      courseCode: "23Z404",
      courseName: "Algorithms",
      category: "theory_ap",
      hasEndSemesterExam: true,
      eseWeight: 0.6,
      testTotalMax: 30,
      mcqTotalMax: 10,
      rawMax: 50,
      convertedMax: 40,
      components: [
        { key: "T1", label: "CA1", max: 50, value: 40, group: "test" },
        { key: "T2", label: "CA2", max: 50, value: 30, group: "test" },
        { key: "T3", label: "CA3", max: 50, value: 50, group: "test" },
        { key: "AP", label: "AP", max: 10, value: 9, group: "assignment" },
        { key: "MQ1", label: "MQ1", max: 10, value: 8, group: "mcq" },
        { key: "MQ2", label: "MQ2", max: 10, value: 10, group: "mcq" },
      ],
    };

    const sum = calculateCourseInternal(scaledCourse);
    expect(sum.testTotal).toBe(27);
    expect(sum.mcqTotal).toBe(9);
    expect(sum.rawTotal).toBe(45);
    expect(sum.convertedTotal).toBe(36);
  });

  it("shows Required End-Semester Marks and possible grades ONLY for theory courses across departments (never labs or CA-only)", () => {
    const theoryAt = makeTheory("23Z301", "Linear Algebra", "theory_at", [
      { key: "T1", label: "T1", max: 30, value: 26, group: "test" },
      { key: "T2", label: "T2", max: 30, value: 28, group: "test" },
      { key: "AT1", label: "AT1", max: 5, value: 5, group: "assignment" },
      { key: "AT2", label: "AT2", max: 5, value: 4, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 9, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 9, group: "mcq" },
    ]);
    const otherDeptTheory = makeTheory("24M501", "Thermodynamics", "theory_ap", [
      { key: "T1", label: "T1", max: 30, value: 27, group: "test" },
      { key: "T2", label: "T2", max: 30, value: 29, group: "test" },
      { key: "AP", label: "AP", max: 10, value: 9, group: "assignment" },
      { key: "MQ1", label: "MQ1", max: 10, value: 8, group: "mcq" },
      { key: "MQ2", label: "MQ2", max: 10, value: 9, group: "mcq" },
    ]);
    const oopLab: InternalMarkCourseRecord = {
      courseCode: "23Z310",
      courseName: "Object Oriented Programming Laboratory",
      category: "lab",
      hasEndSemesterExam: true,
      eseWeight: 0.4,
      rawMax: 50,
      convertedMax: 60,
      portalRawTotal: 49,
      portalConvertedTotal: 59,
      components: [
        { key: "IR1", label: "IR I", max: 15, value: 15, group: "lab_ir" },
        { key: "IR2", label: "IR II", max: 15, value: 14, group: "lab_ir" },
        { key: "PLRO1", label: "PLRO I", max: 10, value: 10, group: "lab_plro" },
        { key: "PLRO2", label: "PLRO II", max: 10, value: 10, group: "lab_plro" },
      ],
    };
    const dsaLab: InternalMarkCourseRecord = {
      courseCode: "23Z311",
      courseName: "Data Structures Laboratory",
      category: "lab",
      hasEndSemesterExam: true,
      eseWeight: 0.4,
      rawMax: 50,
      convertedMax: 60,
      components: [
        { key: "IR1", label: "IR I", max: 15, value: 15, group: "lab_ir" },
        { key: "IR2", label: "IR II", max: 15, value: 15, group: "lab_ir" },
        { key: "PLRO1", label: "PLRO I", max: 10, value: 8, group: "lab_plro" },
        { key: "PLRO2", label: "PLRO II", max: 10, value: 10, group: "lab_plro" },
      ],
    };
    const mechLab: InternalMarkCourseRecord = {
      courseCode: "24M510",
      courseName: "CAD/CAM Laboratory",
      category: "lab",
      hasEndSemesterExam: true,
      eseWeight: 0.4,
      rawMax: 50,
      convertedMax: 60,
      components: [
        { key: "IR1", label: "IR I", max: 15, value: 14, group: "lab_ir" },
        { key: "IR2", label: "IR II", max: 15, value: 15, group: "lab_ir" },
        { key: "PLRO1", label: "PLRO I", max: 10, value: 9, group: "lab_plro" },
        { key: "PLRO2", label: "PLRO II", max: 10, value: 9, group: "lab_plro" },
      ],
    };
    const caEnv: InternalMarkCourseRecord = {
      courseCode: "23K312",
      courseName: "Environmental Science",
      category: "ca_env",
      hasEndSemesterExam: false,
      eseWeight: 0,
      rawMax: 100,
      convertedMax: 100,
      components: [
        { key: "A1", label: "A I", max: 50, value: 34, group: "ca" },
        { key: "A2", label: "A II", max: 50, value: 42, group: "ca" },
      ],
    };
    const caEh: InternalMarkCourseRecord = {
      courseCode: "23Z315",
      courseName: "Activity Point Programme",
      category: "ca_eh",
      hasEndSemesterExam: false,
      eseWeight: 0,
      rawMax: 150,
      convertedMax: 100,
      publishedConvertedOverride: 50,
      components: [{ key: "EH", label: "EH", max: 150, value: 50, group: "ca" }],
    };

    const allCourses = [theoryAt, otherDeptTheory, oopLab, dsaLab, mechLab, caEnv, caEh];

    // Eligibility check is purely data-driven (only theory_at / theory_ap)
    expect(isTheoryCourseForEsePrediction(theoryAt)).toBe(true);
    expect(isTheoryCourseForEsePrediction(otherDeptTheory)).toBe(true);
    expect(isTheoryCourseForEsePrediction(oopLab)).toBe(false);
    expect(isTheoryCourseForEsePrediction(dsaLab)).toBe(false);
    expect(isTheoryCourseForEsePrediction(mechLab)).toBe(false);
    expect(isTheoryCourseForEsePrediction(caEnv)).toBe(false);
    expect(isTheoryCourseForEsePrediction(caEh)).toBe(false);

    const eligible = getEsePredictionEligibleCourses(allCourses);
    expect(eligible.map((c) => c.courseCode)).toEqual(["23Z301", "24M501"]);

    // Lab internal totals still calculate cleanly, while gradeRequirements stay empty
    const summaries = new Map(allCourses.map((c) => [c.courseCode, calculateCourseInternal(c)]));
    expect(summaries.get("23Z301")?.gradeRequirements).toHaveLength(7);
    expect(summaries.get("24M501")?.gradeRequirements).toHaveLength(7);
    expect(summaries.get("23Z310")?.rawTotal).toBe(49);
    expect(summaries.get("23Z310")?.convertedTotal).toBe(59);
    expect(summaries.get("23Z310")?.gradeRequirements).toEqual([]);
    expect(summaries.get("23Z311")?.rawTotal).toBe(48);
    expect(summaries.get("23Z311")?.convertedTotal).toBe(58);
    expect(summaries.get("23Z311")?.gradeRequirements).toEqual([]);
    expect(summaries.get("24M510")?.gradeRequirements).toEqual([]);
    expect(summaries.get("23K312")?.gradeRequirements).toEqual([]);
    expect(summaries.get("23Z315")?.gradeRequirements).toEqual([]);

    // Rendered Required End-Semester Marks section contains ONLY theory courses
    const mixedHtml = renderToStaticMarkup(
      React.createElement(RequiredEndSemesterMarksSection, {
        courses: allCourses,
        summaries,
        selectedCourseCode: "23Z310", // even if a lab code were passed, it is ignored
        onSelectCourse: () => {},
      })
    );
    expect(mixedHtml).toContain("Required End-Semester Marks");
    expect(mixedHtml).toContain("23Z301");
    expect(mixedHtml).toContain("24M501");
    expect(mixedHtml).not.toContain("23Z310");
    expect(mixedHtml).not.toContain("23Z311");
    expect(mixedHtml).not.toContain("24M510");
    expect(mixedHtml).not.toContain("23K312");
    expect(mixedHtml).not.toContain("23Z315");

    // When only lab and CA-only courses exist, the section renders nothing (no empty placeholder)
    const noTheoryHtml = renderToStaticMarkup(
      React.createElement(RequiredEndSemesterMarksSection, {
        courses: [oopLab, dsaLab, mechLab, caEnv, caEh],
        summaries,
        selectedCourseCode: "",
        onSelectCourse: () => {},
      })
    );
    expect(noTheoryHtml).toBe("");

    // CGPA simulator remains unaffected: lab credits still count toward SGPA/CGPA
    const gpaSim = buildSimulatedGpaProgression(
      [],
      3,
      [
        { courseCode: "23Z301", title: "Linear Algebra", credits: 4 },
        { courseCode: "23Z310", title: "OOP Laboratory", credits: 2 },
      ],
      { "23Z301": "A+", "23Z310": "S" },
      []
    );
    expect(gpaSim.projectedTotalCredits).toBe(6);
    expect(gpaSim.projectedCgpa).toBe(9.33);
  });

  it("handles Absent tests accurately across absent+retest, absent+pending, 3-CA absent, and UI rendering", () => {
    // 1. Absent in T1 + Present in T2 (21) + Retest RT1 (20.4) -> matches portal published totals (20.7, 34.8, 28)
    const absentWithRetest: InternalMarkCourseRecord = {
      courseCode: "23I303",
      courseName: "Operating Systems",
      category: "theory_ap",
      hasEndSemesterExam: true,
      eseWeight: 0.6,
      testTotalMax: 30,
      mcqTotalMax: 10,
      rawMax: 50,
      convertedMax: 40,
      portalTestTotal: 20.7,
      portalMcqTotal: 5.6,
      portalRawTotal: 34.8,
      portalConvertedTotal: 28,
      hasPortalPending: false,
      components: [
        { key: "T1", label: "T1", max: 30, value: null, isPending: false, isAbsent: true, group: "test" },
        { key: "T2", label: "T2", max: 30, value: 21, isPending: false, isAbsent: false, group: "test" },
        { key: "RT", label: "RT", max: 30, value: null, isPending: false, isAbsent: false, isOptional: true, group: "test" },
        { key: "RT1", label: "RT 1", max: 30, value: 20.4, isPending: false, isAbsent: false, isOptional: true, group: "test" },
        { key: "AP", label: "AP", max: 10, value: 8.5, isPending: false, isAbsent: false, group: "assignment" },
        { key: "MQ1", label: "MQ 1", max: 10, value: 5.6, isPending: false, isAbsent: false, group: "mcq" },
        { key: "MQ2", label: "MQ 2", max: 10, value: 5.6, isPending: false, isAbsent: false, group: "mcq" },
      ],
    };

    const t1Comp = absentWithRetest.components[0];
    expect(isComponentAbsent(t1Comp)).toBe(true);
    expect(isComponentPending(t1Comp)).toBe(false);
    expect(isComponentSimulatable(t1Comp, true)).toBe(false);
    expect(isComponentSimulatable(t1Comp, false)).toBe(false);

    // Must NOT generate simulated marks for Absent T1
    expect(generatePlausiblePendingMarks([absentWithRetest], () => 0.5)).toEqual({});

    const sumRetest = calculateCourseInternal(absentWithRetest);
    expect(sumRetest.hasPending).toBe(false);
    expect(sumRetest.usesSimulation).toBe(false);
    expect(sumRetest.usedRetest).toBe(true);
    expect(sumRetest.testTotal).toBe(20.7);
    expect(sumRetest.rawTotal).toBe(34.8);
    expect(sumRetest.convertedTotal).toBe(28);
    expect(sumRetest.gradeRequirements).toHaveLength(7);

    // Passing a simulated override for Absent T1 is strictly ignored
    const sumIgnoreOverride = calculateCourseInternal(absentWithRetest, { T1: 30 });
    expect(sumIgnoreOverride.usesSimulation).toBe(false);
    expect(sumIgnoreOverride.convertedTotal).toBe(28);

    // 2. Absent in T1 + Pending (*) in T2 and MQ2 -> only T2 & MQ2 are simulated, NEVER T1
    const absentWithPending: InternalMarkCourseRecord = {
      courseCode: "23I305",
      courseName: "Computer Networks",
      category: "theory_ap",
      hasEndSemesterExam: true,
      eseWeight: 0.6,
      testTotalMax: 30,
      mcqTotalMax: 10,
      rawMax: 50,
      convertedMax: 40,
      hasPortalPending: true,
      components: [
        { key: "T1", label: "T1", max: 30, value: null, isPending: false, isAbsent: true, group: "test" },
        { key: "T2", label: "T2", max: 30, value: null, isPending: true, isAbsent: false, group: "test" },
        { key: "RT1", label: "RT 1", max: 30, value: null, isPending: false, isAbsent: false, isOptional: true, group: "test" },
        { key: "AP", label: "AP", max: 10, value: 8, isPending: false, isAbsent: false, group: "assignment" },
        { key: "MQ1", label: "MQ 1", max: 10, value: 9, isPending: false, isAbsent: false, group: "mcq" },
        { key: "MQ2", label: "MQ 2", max: 10, value: null, isPending: true, isAbsent: false, group: "mcq" },
      ],
    };

    const seededPending = generatePlausiblePendingMarks([absentWithPending], () => 0.5);
    expect(Object.keys(seededPending["23I305"]).sort()).toEqual(["MQ2", "T2"]);
    expect(seededPending["23I305"].T1).toBeUndefined();

    // Without retest: Best 2 of [T2=24, Absent] -> (24 + 0) / 2 = 12; + 8 AP + 8.5 MQ = 28.5 -> 23/40
    const simNoRetest = calculateCourseInternal(absentWithPending, { T2: 24, MQ2: 8 });
    expect(simNoRetest.usesSimulation).toBe(true);
    expect(simNoRetest.usedRetest).toBe(false);
    expect(simNoRetest.testTotal).toBe(12);
    expect(simNoRetest.mcqTotal).toBe(8.5);
    expect(simNoRetest.rawTotal).toBe(28.5);
    expect(simNoRetest.convertedTotal).toBe(23);

    // With retest RT1=20.4 present alongside pending T2: Best 2 of [24, 20.4] = 22.2
    const absentWithPendingAndRt: InternalMarkCourseRecord = {
      ...absentWithPending,
      components: absentWithPending.components.map((c) =>
        c.key === "RT1" ? { ...c, value: 20.4 } : c
      ),
    };
    const simWithRt = calculateCourseInternal(absentWithPendingAndRt, { T2: 24, MQ2: 8 });
    expect(simWithRt.usedRetest).toBe(true);
    expect(simWithRt.testTotal).toBe(22.2);

    // 3. 3-CA with Absent in CA1 + Present in CA2 (26) + Pending CA3 (*) -> Best 2 of [26, sim(28)] = 27
    const threeCaAbsent: InternalMarkCourseRecord = {
      courseCode: "23Z406",
      courseName: "Compiler Design",
      category: "theory_at",
      hasEndSemesterExam: true,
      eseWeight: 0.6,
      testTotalMax: 30,
      mcqTotalMax: 10,
      rawMax: 50,
      convertedMax: 40,
      hasPortalPending: true,
      components: [
        { key: "T1", label: "CA1", max: 30, value: null, isPending: false, isAbsent: true, group: "test" },
        { key: "T2", label: "CA2", max: 30, value: 26, isPending: false, isAbsent: false, group: "test" },
        { key: "T3", label: "CA3", max: 30, value: null, isPending: true, isAbsent: false, group: "test" },
        { key: "AT1", label: "AT1", max: 5, value: 4.5, isPending: false, isAbsent: false, group: "assignment" },
        { key: "AT2", label: "AT2", max: 5, value: 4.5, isPending: false, isAbsent: false, group: "assignment" },
        { key: "MQ1", label: "MQ1", max: 10, value: 8, isPending: false, isAbsent: false, group: "mcq" },
        { key: "MQ2", label: "MQ2", max: 10, value: 9, isPending: false, isAbsent: false, group: "mcq" },
      ],
    };
    const sum3Ca = calculateCourseInternal(threeCaAbsent, { T3: 28 });
    expect(sum3Ca.testTotal).toBe(27);
    expect(sum3Ca.droppedTestKey).toBeNull();
    expect(sum3Ca.convertedTotal).toBe(36);

    // 4. UI Cell & Simulator Rendering tests (present, absent, pending, retest)
    const absentCellHtml = renderToStaticMarkup(
      React.createElement("table", null,
        React.createElement("tbody", null,
          React.createElement("tr", null,
            React.createElement(TheoryCell, { comp: t1Comp, simVal: 25 })
          )
        )
      )
    );
    expect(absentCellHtml).toContain("Absent");
    expect(absentCellHtml).not.toContain("25");
    expect(absentCellHtml).not.toContain("Sim");
    expect(absentCellHtml).not.toContain("*");

    const pendingCellHtml = renderToStaticMarkup(
      React.createElement("table", null,
        React.createElement("tbody", null,
          React.createElement("tr", null,
            React.createElement(TheoryCell, { comp: absentWithPending.components[1] })
          )
        )
      )
    );
    expect(pendingCellHtml).toContain("*");
    expect(pendingCellHtml).not.toContain("Absent");

    const presentCellHtml = renderToStaticMarkup(
      React.createElement("table", null,
        React.createElement("tbody", null,
          React.createElement("tr", null,
            React.createElement(TheoryCell, { comp: absentWithRetest.components[1] })
          )
        )
      )
    );
    expect(presentCellHtml).toContain("21");
    expect(presentCellHtml).not.toContain("Absent");

    // Pending Marks Simulator must NOT render for absent-only course, and MUST render sliders ONLY for pending marks (not CA1)
    const simAbsentOnlyHtml = renderToStaticMarkup(
      React.createElement(MarksSimulatorSection, {
        courses: [absentWithRetest],
        summaries: new Map([["23I303", sumRetest]]),
        simulatedMarks: {},
        hasAnyPending: true,
        onReroll: () => {},
        onReset: () => {},
        onUpdateSimValue: () => {},
      })
    );
    expect(simAbsentOnlyHtml).toBe("");

    const simPendingHtml = renderToStaticMarkup(
      React.createElement(MarksSimulatorSection, {
        courses: [absentWithPending],
        summaries: new Map([["23I305", simNoRetest]]),
        simulatedMarks: { "23I305": { T2: 24, MQ2: 8 } },
        hasAnyPending: true,
        onReroll: () => {},
        onReset: () => {},
        onUpdateSimValue: () => {},
      })
    );
    expect(simPendingHtml).toContain("CA2");
    expect(simPendingHtml).toContain("MQ 2");
    expect(simPendingHtml).not.toContain("CA1");

    // What-If Simulator on absentWithRetest must exclude absent CA1 while allowing CA2 / MQ2
    const simWhatIfHtml = renderToStaticMarkup(
      React.createElement(MarksSimulatorSection, {
        courses: [absentWithRetest],
        summaries: new Map([["23I303", sumRetest]]),
        simulatedMarks: {},
        hasAnyPending: false,
        onReroll: () => {},
        onReset: () => {},
        onUpdateSimValue: () => {},
      })
    );
    expect(simWhatIfHtml).toContain("CA2");
    expect(simWhatIfHtml).toContain("MQ 2");
    expect(simWhatIfHtml).not.toContain("CA1");
  });
});
