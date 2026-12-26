import { describe, expect, it } from "vitest";
import {
  calculateAttendancePercentage,
  calculateClassesNeeded,
  calculateCourseWhatIf,
  calculateProjectedAttendance,
  calculateSafeSkips,
  evaluateCalendarDayAvailability,
  evaluateDayCourseLocks,
  formatPortalPercent,
} from "~/lib/attendance";
import type { AttendanceData, ExamEntry, HolidayEntry, SimulatedAttendanceMark } from "~/types";

const SAMPLE_ATTENDANCE: AttendanceData = {
  studentName: "Demo Student",
  rollNumber: "00X000",
  semesterLabel: "Semester 3",
  lastSyncedDate: "2026-12-09",
  hasPerDayRecords: false,
  courses: [
    {
      courseCode: "23Z301",
      courseName: "Linear Algebra",
      total: 48,
      present: 41,
      exempted: 2,
      absent: 5,
      percentage: 85.42,
      medicalExemptionPercentage: 89.58,
    },
    {
      courseCode: "23Z302",
      courseName: "COA",
      total: 48,
      present: 33,
      exempted: 1,
      absent: 14,
      percentage: 68.75,
      medicalExemptionPercentage: 70.83,
    },
    {
      courseCode: "23Z310",
      courseName: "OOP Lab",
      total: 44,
      present: 40,
      exempted: 0,
      absent: 4,
    },
  ],
};

describe("attendance calculations, locking & day blocking", () => {
  it("calculates percentage, safe skips, and classes needed accurately", () => {
    expect(calculateAttendancePercentage(0, 0)).toBe(0);
    expect(calculateAttendancePercentage(30, 40)).toBe(75);
    expect(calculateSafeSkips(30, 35, 75)).toBe(5);
    expect(calculateClassesNeeded(20, 30, 75)).toBe(10);
  });

  it("ignores simulated marks on or before lastSyncedDate and counts multi-period labs", () => {
    const marks: SimulatedAttendanceMark[] = [
      { date: "2026-12-08", period: 2, courseCode: "23Z301", status: "absent", updatedAt: "t" },
      { date: "2026-12-09", period: 3, courseCode: "23Z301", status: "absent", updatedAt: "t" },
      { date: "2026-12-10", period: 5, courseCode: "23Z310", status: "absent", updatedAt: "t" },
      { date: "2026-12-10", period: 6, courseCode: "23Z310", status: "absent", updatedAt: "t" },
    ];

    const projected = calculateProjectedAttendance(SAMPLE_ATTENDANCE, marks);
    expect(projected.ignoredStaleMarksCount).toBe(2);
    expect(projected.appliedSimulatedMarksCount).toBe(2);
    const lab = projected.courses.find((c) => c.courseCode === "23Z310")!;
    expect(lab.absent).toBe(6);
    expect(lab.total).toBe(46);
  });

  it("evaluates calendar day availability for synced lock, CA tests, semester exams, holidays, weekends, and last working day", () => {
    const holidays: HolidayEntry[] = [
      { date: "2026-12-25", name: "Christmas", isHoliday: true, hasDecoration: true },
    ];
    const exams: ExamEntry[] = [
      {
        id: "ca-1",
        category: "ca2",
        courseCode: "23Z301",
        courseName: "LA",
        date: "2026-12-01",
        slot: "P1",
        sessionLabel: "Slot P1",
        startTime: "08:30",
        endTime: "10:00",
        displayTime: "8:30 – 10:00 AM",
      },
      {
        id: "sem-1",
        category: "semester",
        courseCode: "23Z301",
        courseName: "LA",
        date: "2026-12-16",
        slot: "AN",
        sessionLabel: "AN",
        startTime: "13:55",
        endTime: "17:05",
        displayTime: "1:55 – 5:05 PM",
      },
    ];
    const ctx = {
      lastSyncedDate: "2026-11-20",
      lastWorkingDay: "2026-11-30",
      holidays,
      exams,
    };

    expect(evaluateCalendarDayAvailability("2026-11-22", ctx).reasonType).toBe("weekend");
    expect(evaluateCalendarDayAvailability("2026-12-25", ctx).reasonType).toBe("holiday");
    expect(evaluateCalendarDayAvailability("2026-12-01", ctx).reasonType).toBe("ca_exam");
    expect(evaluateCalendarDayAvailability("2026-12-16", ctx).reasonType).toBe("semester_exam");
    expect(evaluateCalendarDayAvailability("2026-12-04", ctx).reasonType).toBe(
      "after_last_working_day"
    );

    const locked = evaluateCalendarDayAvailability("2026-11-20", ctx);
    expect(locked.isLocked).toBe(true);
    expect(locked.canSimulate).toBe(false);
    expect(locked.label).toBe("Attendance up to 2026-11-20");

    const open = evaluateCalendarDayAvailability("2026-11-25", ctx);
    expect(open.canSimulate).toBe(true);
    expect(open.reasonType).toBeNull();

    // No attendance snapshot disables predictor on working days while keeping holidays/weekends visible
    const noSnapCtx = {
      hasAttendanceSnapshot: false,
      lastSyncedDate: null,
      lastWorkingDay: "2026-11-30",
      holidays,
      exams,
    };
    const disabledWorkingDay = evaluateCalendarDayAvailability("2026-11-25", noSnapCtx);
    expect(disabledWorkingDay.canSimulate).toBe(false);
    expect(disabledWorkingDay.reasonType).toBe("no_snapshot");
    expect(disabledWorkingDay.label).toBe("Yet to be Published");
    expect(evaluateCalendarDayAvailability("2026-12-25", noSnapCtx).reasonType).toBe("holiday");
  });

  it("blocks attendance on tentative, solemn, and admin custom holidays while keeping plain weekends distinct", () => {
    const holidays: HolidayEntry[] = [
      {
        date: "2027-03-23",
        name: "Holi",
        festivalTheme: "holi",
        isHoliday: true,
        hasDecoration: true,
        isTentative: true,
        source: "fallback",
      },
      {
        date: "2027-03-26",
        name: "Good Friday",
        festivalTheme: "solemn",
        isHoliday: true,
        hasDecoration: true,
        isTentative: true,
        source: "fallback",
      },
      {
        date: "2027-02-18",
        name: "Founder's Day",
        festivalTheme: "festive",
        isHoliday: true,
        hasDecoration: true,
        isTentative: false,
        source: "admin",
      },
    ];
    const ctx = {
      hasAttendanceSnapshot: true,
      lastSyncedDate: "2027-02-01",
      lastWorkingDay: "2027-05-15",
      holidays,
      exams: [],
    };

    for (const d of ["2027-03-23", "2027-03-26", "2027-02-18"]) {
      const av = evaluateCalendarDayAvailability(d, ctx);
      expect(av.canSimulate).toBe(false);
      expect(av.reasonType).toBe("holiday");
    }

    const sat = evaluateCalendarDayAvailability("2027-02-20", ctx);
    expect(sat.canSimulate).toBe(false);
    expect(sat.reasonType).toBe("weekend");
  });

  it("projects per-course what-if slider changes", () => {
    const summary = calculateProjectedAttendance(SAMPLE_ATTENDANCE, []);
    const coa = summary.courses.find((c) => c.courseCode === "23Z302")!;
    expect(coa.meetsMinimum).toBe(false);
    const afterAttending8 = calculateCourseWhatIf(coa, 8, 75);
    expect(afterAttending8.meetsMinimum).toBe(true);
    expect(afterAttending8.percentage).toBe(75);
  });

  it("displays exact portal percentages (5/6 -> 84%, 4/6 -> 67%) and enforces per-subject locks", () => {
    expect(formatPortalPercent(84)).toBe("84%");
    expect(formatPortalPercent(67)).toBe("67%");
    expect(formatPortalPercent(85.42)).toBe("85.42%");

    const portalAtt: AttendanceData = {
      studentName: "Demo",
      rollNumber: "DEMO01",
      semesterLabel: "Semester 4",
      lastSyncedDate: "2026-12-20",
      attendanceFrom: "2026-12-07",
      courses: [
        {
          courseCode: "24CS401",
          courseName: "Algorithms",
          total: 6,
          present: 5,
          exempted: 0,
          absent: 1,
          percentage: 84,
          exemptionPercentage: 84,
          medicalExemptionPercentage: 84,
          attendanceFrom: "2026-12-07",
          attendanceTo: "2026-12-20",
        },
        {
          courseCode: "24CS402",
          courseName: "OS",
          total: 6,
          present: 4,
          exempted: 0,
          absent: 2,
          percentage: 67,
          exemptionPercentage: 67,
          medicalExemptionPercentage: 67,
          attendanceFrom: "2026-12-07",
          attendanceTo: "2026-12-16",
        },
      ],
    };

    // Marks:
    // - 2026-12-04 (before `from`) -> locked for BOTH
    // - 2026-12-16 (`to` of OS) -> locked for OS
    // - 2026-12-17 (day after OS `to`, still <= Algo `to`) -> applied ONLY to OS, ignored for Algo
    const marks: SimulatedAttendanceMark[] = [
      { date: "2026-12-04", period: 1, courseCode: "24CS402", status: "present", updatedAt: "t" },
      { date: "2026-12-16", period: 1, courseCode: "24CS402", status: "present", updatedAt: "t" },
      { date: "2026-12-17", period: 1, courseCode: "24CS401", status: "absent", updatedAt: "t" },
      { date: "2026-12-17", period: 2, courseCode: "24CS402", status: "present", updatedAt: "t" },
    ];

    const official = calculateProjectedAttendance(portalAtt, []);
    const algoOff = official.courses.find((c) => c.courseCode === "24CS401")!;
    const osOff = official.courses.find((c) => c.courseCode === "24CS402")!;
    expect(algoOff.percentage).toBe(84);
    expect(osOff.percentage).toBe(67);
    expect(algoOff.entriesStartDate).toBe("2026-12-21");
    expect(osOff.entriesStartDate).toBe("2026-12-17");

    const proj = calculateProjectedAttendance(portalAtt, marks);
    expect(proj.ignoredStaleMarksCount).toBe(3);
    expect(proj.appliedSimulatedMarksCount).toBe(1);
    const osProj = proj.courses.find((c) => c.courseCode === "24CS402")!;
    expect(osProj.present).toBe(5);
    expect(osProj.total).toBe(7);

    // Per-subject calendar day availability on 2026-12-17 (mixed locked/unlocked day)
    const locks = evaluateDayCourseLocks("2026-12-17", ["24CS401", "24CS402"], portalAtt);
    expect(locks.allLocked).toBe(false);
    expect(locks.someLocked).toBe(true);
    expect(locks.byCourseCode["24CS401"].isLocked).toBe(true);
    expect(locks.byCourseCode["24CS402"].isLocked).toBe(false);

    const mixedAvail = evaluateCalendarDayAvailability("2026-12-17", {
      hasAttendanceSnapshot: true,
      lastSyncedDate: portalAtt.lastSyncedDate,
      lastWorkingDay: "2026-12-31",
      holidays: [],
      exams: [],
      courses: portalAtt.courses,
      scheduledCourseCodes: ["24CS401", "24CS402"],
    });
    expect(mixedAvail.canSimulate).toBe(true);
    expect(mixedAvail.isLocked).toBe(false);
    expect(mixedAvail.partiallyLocked).toBe(true);
  });
});
