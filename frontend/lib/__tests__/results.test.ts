import { describe, expect, it } from "vitest";
import { GRADE_POINTS } from "~/config/academic";
import {
  buildGpaProgression,
  buildSimulatedGpaProgression,
  calculateCgpa,
  calculateSgpa,
  calculateTargetCgpa,
  calculateTotalCredits,
} from "~/lib/results";
import type { SemesterResult } from "~/types";

const SAMPLE_SEMESTERS: SemesterResult[] = [
  {
    semesterNumber: 1,
    label: "Semester 1",
    examSession: "Jan 2026",
    status: "published",
    courses: [
      { courseCode: "23G105", title: "English", credits: 4, grade: "A", gradePoint: 8 },
      { courseCode: "23IP15", title: "Induction", credits: 0, grade: "C", gradePoint: 5 },
      { courseCode: "23Z101", title: "Calculus", credits: 4, grade: "S", gradePoint: 10 },
      { courseCode: "23Z102", title: "Electrical", credits: 3, grade: "A", gradePoint: 8 },
      { courseCode: "23Z103", title: "Chemistry", credits: 3, grade: "A", gradePoint: 8 },
      { courseCode: "23Z104", title: "Comp Thinking", credits: 4, grade: "A+", gradePoint: 9 },
      { courseCode: "23Z110", title: "Python Lab", credits: 2, grade: "S", gradePoint: 10 },
      { courseCode: "23Z111", title: "Science Lab", credits: 2, grade: "S", gradePoint: 10 },
    ],
  },
  {
    semesterNumber: 2,
    label: "Semester 2",
    examSession: "Jun 2026",
    status: "published",
    courses: [
      { courseCode: "23G001", title: "Comm Skills", credits: 2, grade: "A+", gradePoint: 9 },
      { courseCode: "23Q213", title: "Problem Solving", credits: 0, grade: "C", gradePoint: 5 },
      { courseCode: "23Z201", title: "Transforms", credits: 4, grade: "S", gradePoint: 10 },
      { courseCode: "23Z202", title: "Sensors", credits: 4, grade: "A", gradePoint: 8 },
      { courseCode: "23Z203", title: "Digital Design", credits: 3, grade: "A+", gradePoint: 9 },
      { courseCode: "23Z204", title: "C Programming", credits: 3, grade: "A+", gradePoint: 9 },
      { courseCode: "23Z211", title: "Engg Practices", credits: 2, grade: "S", gradePoint: 10 },
      { courseCode: "23Z212", title: "C Lab", credits: 2, grade: "S", gradePoint: 10 },
      { courseCode: "23Z214", title: "Engg Graphics", credits: 1, grade: "A+", gradePoint: 9 },
      { courseCode: "23Z215", title: "Activity Points", credits: 0, grade: "C", gradePoint: 5 },
    ],
  },
  {
    semesterNumber: 3,
    label: "Semester 3",
    examSession: "Current Semester",
    status: "not_published",
    courses: [],
    enrolledCourses: [
      { courseCode: "23Z301", title: "Linear Algebra", credits: 4 },
      { courseCode: "23Z302", title: "COA", credits: 4 },
      { courseCode: "23K312", title: "Env Science", credits: 0 },
    ],
  },
];

describe("CGPA, PSG 2025-26 grade points, simulator, and target calculator", () => {
  it("uses PSG 2025-26 grade points including B=6.5 and C+=6 and ignores 0-credit courses", () => {
    expect(GRADE_POINTS["B"]).toBe(6.5);
    expect(GRADE_POINTS["C+"]).toBe(6);
    expect(calculateSgpa(SAMPLE_SEMESTERS[0].courses)).toBe(8.91);
    expect(calculateSgpa(SAMPLE_SEMESTERS[1].courses)).toBe(9.19);
    expect(calculateTotalCredits(SAMPLE_SEMESTERS)).toBe(43);
    expect(calculateCgpa(SAMPLE_SEMESTERS)).toBe(9.05);
  });

  it("simulates current semester grades and future semesters with dashed graph series", () => {
    const sim = buildSimulatedGpaProgression(
      SAMPLE_SEMESTERS,
      3,
      SAMPLE_SEMESTERS[2].enrolledCourses!,
      { "23Z301": "S", "23Z302": "A+", "23K312": "C" },
      [{ id: "fut-1", label: "Sem 4", credits: 22, sgpa: 9.5 }]
    );

    expect(sim.hasSimulation).toBe(true);
    // 23K312 has 0 credits so only 4*10 + 4*9 = 76 / 8 = 9.50
    expect(sim.projectedCurrentSgpa).toBe(9.5);
    expect(sim.points).toHaveLength(4);
    expect(sim.points[1].simulatedCgpa).toBe(9.05); // bridge point
    expect(sim.points[2].isSimulated).toBe(true);
    expect(sim.points[2].simulatedSgpa).toBe(9.5);
    expect(sim.points[3].isSimulated).toBe(true);
    expect(sim.projectedTotalCredits).toBe(43 + 8 + 22);
  });

  it("computes required SGPA in target CGPA calculator", () => {
    const target = calculateTargetCgpa(SAMPLE_SEMESTERS, 9.2, 25);
    expect(target.currentCgpa).toBe(9.05);
    expect(target.achievable).toBe(true);
    expect(target.requiredSgpa).toBeGreaterThan(9.4);
    expect(target.requiredSgpa).toBeLessThanOrEqual(10);

    const impossible = calculateTargetCgpa(SAMPLE_SEMESTERS, 9.95, 10);
    expect(impossible.achievable).toBe(false);
    expect(buildGpaProgression(SAMPLE_SEMESTERS)).toHaveLength(2);
  });
});
