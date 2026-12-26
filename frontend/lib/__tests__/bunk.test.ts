import { describe, expect, it } from "vitest";
import {
  calculateBunkAllowance,
  computeBunkCalculator,
  countRemainingClassesByCourse,
  formatBunkAllowanceLabel,
  resolveLastWorkingDay,
} from "~/lib/bunk";
import type { AttendanceData, ExamEntry, HolidayEntry, TimetableData } from "~/types";

describe("bunk calculator", () => {
  it("computes P=40, T=45, R=20 -> 11 bunks possible at 75% target", () => {
    const res = calculateBunkAllowance(40, 45, 20, 75);
    expect(res.bunksPossible).toBe(11);
    expect(res.rawBunks).toBe(11);
    expect(res.canReachTarget).toBe(true);
    expect(res.status).toBe("ready");
    expect(res.message).toBeNull();
    expect(res.currentPercentage).toBe(88.89);
    expect(res.bestPossiblePercentage).toBe(92.31);
  });

  it("caps bunks possible at R and reports Cannot reach 75% with best possible % when negative", () => {
    const capped = calculateBunkAllowance(50, 50, 3, 75);
    expect(capped.bunksPossible).toBe(3);
    expect(capped.canReachTarget).toBe(true);

    const unreachable = calculateBunkAllowance(20, 40, 10, 75);
    expect(unreachable.canReachTarget).toBe(false);
    expect(unreachable.belowTarget).toBe(true);
    expect(unreachable.bunksPossible).toBeNull();
    expect(unreachable.rawBunks).toBe(-8);
    expect(unreachable.status).toBe("cannot_reach");
    expect(unreachable.message).toBe("Below 75% — no recovery possible");
    expect(unreachable.bestPossiblePercentage).toBe(60);
    expect(unreachable.currentPercentage).toBe(50);

    const exact = calculateBunkAllowance(27, 36, 4, 75);
    expect(exact.bunksPossible).toBe(1);
    expect(exact.canReachTarget).toBe(true);
  });

  it("supports exemption toggle (present excludes exemp) and formats '2 exemp + 3 bunks'", () => {
    const attendance: AttendanceData = {
      studentName: "Demo",
      rollNumber: "DEMO01",
      semesterLabel: "Semester 4",
      lastSyncedDate: "2026-10-05",
      courses: [
        {
          courseCode: "24CS403",
          courseName: "DBMS",
          total: 12,
          present: 8,
          exempted: 2,
          absent: 2,
          percentage: 67,
          exemptionPercentage: 84,
          medicalExemptionPercentage: 84,
          attendanceFrom: "2026-09-14",
          attendanceTo: "2026-10-05",
        },
      ],
    };
    const timetable: TimetableData = {
      semesterLabel: "Semester 4",
      periods: [],
      courses: {},
      schedule: [
        { day: 1, dayName: "Monday", shortName: "Mon", slots: ["24CS403", "24CS403", "24CS403", "24CS403"] },
      ],
    };

    const on = computeBunkCalculator({
      attendance,
      timetable,
      portalLastWorkingDay: "2026-10-19",
      exemptionCountsAsAttended: true,
    });
    expect(on.courses[0].classesLeft).toBe(8);
    expect(on.courses[0].bunksPossible).toBe(3);
    expect(formatBunkAllowanceLabel(on.courses[0], true)).toBe("2 exemp + 3 bunks");

    const off = computeBunkCalculator({
      attendance,
      timetable,
      portalLastWorkingDay: "2026-10-19",
      exemptionCountsAsAttended: false,
    });
    expect(off.courses[0].bunksPossible).toBe(1);
    expect(formatBunkAllowanceLabel(off.courses[0], false)).toBe("1 bunk");
  });

  it("counts remaining classes excluding weekends, holidays, and exam days, counting every lab period", () => {
    const timetable: TimetableData = {
      semesterLabel: "Semester 3",
      periods: [],
      courses: {},
      schedule: [
        { day: 1, dayName: "Monday", shortName: "Mon", slots: ["23Z301", null, "23Z310", "23Z310", "23Z310", null, null, null] },
        { day: 2, dayName: "Tuesday", shortName: "Tue", slots: ["23Z301", "23Z301", null, "23Z310", "23Z310", "23Z310", "23Z310", null] },
        { day: 3, dayName: "Wednesday", shortName: "Wed", slots: ["23Z301", "23Z301", "23Z301", null, null, null, null, null] },
        { day: 4, dayName: "Thursday", shortName: "Thu", slots: ["23Z301", "23Z310", "23Z310", null, null, null, null, null] },
        { day: 5, dayName: "Friday", shortName: "Fri", slots: ["23Z301", null, null, null, null, null, null, null] },
      ],
    };
    const holidays: HolidayEntry[] = [
      { date: "2026-10-07", name: "Holiday", isHoliday: true, hasDecoration: false },
      { date: "2026-10-09", name: "Hidden", isHoliday: false, isHidden: true, hasDecoration: false },
    ];
    const exams: ExamEntry[] = [
      {
        id: "ca-1",
        category: "ca2",
        courseCode: "23Z301",
        courseName: "Linear Algebra",
        date: "2026-10-08",
        slot: "P1",
        sessionLabel: "Slot P1",
        startTime: "08:30",
        endTime: "10:00",
        displayTime: "8:30 – 10:00",
      },
    ];

    const counts = countRemainingClassesByCourse(
      timetable,
      "2026-10-05",
      "2026-10-12",
      holidays,
      exams
    );
    expect(counts).not.toBeNull();
    expect(counts!["23Z301"]).toBe(4);
    expect(counts!["23Z310"]).toBe(7);
  });

  it("prefers portal last working day, falls back to admin, otherwise shows Yet to be Published", () => {
    expect(resolveLastWorkingDay("2026-11-20", "2026-11-25")).toEqual({
      lastWorkingDay: "2026-11-20",
      source: "portal",
    });
    expect(resolveLastWorkingDay(null, "2026-11-25")).toEqual({
      lastWorkingDay: "2026-11-25",
      source: "admin",
    });
    expect(resolveLastWorkingDay(null, null)).toEqual({
      lastWorkingDay: null,
      source: null,
    });

    const attendance: AttendanceData = {
      studentName: "Demo",
      rollNumber: "25Z001",
      semesterLabel: "Semester 3",
      lastSyncedDate: "2026-10-05",
      courses: [
        {
          courseCode: "23Z301",
          courseName: "Linear Algebra",
          total: 45,
          present: 40,
          exempted: 0,
          absent: 5,
          attendanceTo: "2026-10-05",
        },
      ],
    };
    const timetable: TimetableData = {
      semesterLabel: "Semester 3",
      periods: [],
      courses: {},
      schedule: [
        { day: 1, dayName: "Monday", shortName: "Mon", slots: ["23Z301", "23Z301", "23Z301", "23Z301"] },
      ],
    };

    const unpublished = computeBunkCalculator({
      attendance,
      timetable,
      portalLastWorkingDay: null,
      adminLastWorkingDay: null,
    });
    expect(unpublished.status).toBe("yet_to_be_published");
    expect(unpublished.message).toBe("Yet to be Published");
    expect(unpublished.courses[0].message).toBe("Yet to be Published");
    expect(unpublished.courses[0].classesLeft).toBeNull();
    expect(unpublished.courses[0].bunksPossible).toBeNull();

    const fromAdmin = computeBunkCalculator({
      attendance,
      timetable,
      portalLastWorkingDay: null,
      adminLastWorkingDay: "2026-11-09",
    });
    expect(fromAdmin.status).toBe("ready");
    expect(fromAdmin.lastWorkingDaySource).toBe("admin");
    expect(fromAdmin.courses[0].classesLeft).toBe(20);
    expect(fromAdmin.courses[0].bunksPossible).toBe(11);
  });
});
