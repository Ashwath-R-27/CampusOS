import { describe, expect, it } from "vitest";
import { findNextWorkingDay, isCollegeHoliday, parseDateKey } from "~/lib/date";
import { getDayPeriods, getMergedDayBlocks, getUpcomingClasses } from "~/lib/timetable";
import type { HolidayEntry, TimetableData } from "~/types";

const SAMPLE_HOLIDAYS: HolidayEntry[] = [
  { date: "2026-12-25", name: "Christmas", festivalTheme: "christmas", isHoliday: true, hasDecoration: true },
  { date: "2027-03-22", name: "Holi", festivalTheme: "holi", isHoliday: false, hasDecoration: true, isTentative: true },
];

const SAMPLE_TIMETABLE: TimetableData = {
  semesterLabel: "Semester 3",
  periods: [
    { period: 1, label: "P1", startTime: "08:30", endTime: "09:20", displayRange: "8:30 – 9:20" },
    { period: 2, label: "P2", startTime: "09:20", endTime: "10:10", displayRange: "9:20 – 10:10" },
    { period: 3, label: "P3", startTime: "10:30", endTime: "11:20", displayRange: "10:30 – 11:20" },
    { period: 4, label: "P4", startTime: "11:20", endTime: "12:10", displayRange: "11:20 – 12:10" },
    { period: 5, label: "P5", startTime: "13:40", endTime: "14:30", displayRange: "1:40 – 2:30" },
    { period: 6, label: "P6", startTime: "14:30", endTime: "15:20", displayRange: "2:30 – 3:20" },
    { period: 7, label: "P7", startTime: "15:30", endTime: "16:20", displayRange: "3:30 – 4:20" },
    { period: 8, label: "P8", startTime: "16:20", endTime: "17:10", displayRange: "4:20 – 5:10" },
  ],
  courses: {
    "23Z301": { code: "23Z301", name: "Linear Algebra", shortName: "Linear Algebra", kind: "theory", credits: 4, tracksAttendance: true },
    "23Z302": { code: "23Z302", name: "Computer Organization and Architecture", shortName: "COA", kind: "theory", credits: 4, tracksAttendance: true },
    "23Z303": { code: "23Z303", name: "Data Structures", shortName: "Data Structures", kind: "theory", credits: 3, tracksAttendance: true },
    "23Z304": { code: "23Z304", name: "Discrete Structures", shortName: "Discrete Structures", kind: "theory", credits: 4, tracksAttendance: true },
    "23O305": { code: "23O305", name: "Engineering Economics", shortName: "Engg. Economics", kind: "theory", credits: 4, tracksAttendance: true },
    "23Z310": { code: "23Z310", name: "OOP Lab", shortName: "OOP Lab", kind: "lab", credits: 2, tracksAttendance: true },
    "23Z311": { code: "23Z311", name: "Data Structures Lab", shortName: "DS Lab", kind: "lab", credits: 2, tracksAttendance: true },
    "23Z315": { code: "23Z315", name: "Activity Point Programme", shortName: "Activity Points", kind: "ca_only", credits: 0, tracksAttendance: true },
    "23K312": { code: "23K312", name: "Environmental Science", shortName: "Env. Science", kind: "ca_only", credits: 0, tracksAttendance: true },
    TWM: { code: "TWM", name: "Tutor Ward Meeting", shortName: "Tutor Ward", kind: "mentoring", credits: 0, tracksAttendance: false },
  },
  schedule: [
    { day: 1, dayName: "Monday", shortName: "Mon", slots: [null, "23Z301", "23O305", "23Z304", "23Z310", "23Z310", "23Z310", "23Z310"] },
    { day: 2, dayName: "Tuesday", shortName: "Tue", slots: [null, "23Z304", "23O305", "23Z301", "23Z311", "23Z311", "23Z311", "23Z311"] },
    { day: 3, dayName: "Wednesday", shortName: "Wed", slots: ["TWM", "23Z303", "23Z301", "23Z304", "23Z302", "23O305", null, null] },
    { day: 4, dayName: "Thursday", shortName: "Thu", slots: ["23Z303", "23Z315", "23Z302", "23O305", "23Z301", "23Z302", null, null] },
    { day: 5, dayName: "Friday", shortName: "Fri", slots: [null, "23Z303", "23K312", "23K312", "23Z302", "23Z304", null, null] },
  ],
};

describe("timetable & date calculations", () => {
  it("parses YYYY-MM-DD keys accurately in local time without UTC shift", () => {
    const d = parseDateKey("2026-12-10");
    expect(d.getFullYear()).toBe(2026);
    expect(d.getMonth()).toBe(11);
    expect(d.getDate()).toBe(10);
  });

  it("derives Thursday schedule accurately", () => {
    const periods = getDayPeriods(SAMPLE_TIMETABLE, "2026-12-10", SAMPLE_HOLIDAYS);
    expect(periods.map((p) => `${p.period}:${p.courseCode}`)).toEqual([
      "1:23Z303",
      "2:23Z315",
      "3:23Z302",
      "4:23O305",
      "5:23Z301",
      "6:23Z302",
    ]);
  });

  it("merges consecutive 4-period labs and 2-period blocks", () => {
    const mon = SAMPLE_TIMETABLE.schedule[0];
    const monBlocks = getMergedDayBlocks(SAMPLE_TIMETABLE, mon);
    const oopLab = monBlocks.find((b) => b.courseCode === "23Z310")!;
    expect(oopLab.span).toBe(4);
    expect(oopLab.isLab).toBe(true);

    const fri = SAMPLE_TIMETABLE.schedule[4];
    const envBlock = getMergedDayBlocks(SAMPLE_TIMETABLE, fri).find((b) => b.courseCode === "23K312")!;
    expect(envBlock.span).toBe(2);
  });

  it("treats holidays as no-class days while keeping decoration-only days active", () => {
    expect(isCollegeHoliday("2026-12-25", SAMPLE_HOLIDAYS)).toBe(true);
    expect(getDayPeriods(SAMPLE_TIMETABLE, "2026-12-25", SAMPLE_HOLIDAYS)).toHaveLength(0);
    expect(isCollegeHoliday("2027-03-22", SAMPLE_HOLIDAYS)).toBe(false);
    expect(getDayPeriods(SAMPLE_TIMETABLE, "2027-03-22", SAMPLE_HOLIDAYS)).toHaveLength(7);
  });

  it("identifies Now/Next badges and rolls over past holidays/weekends", () => {
    const result = getUpcomingClasses(
      SAMPLE_TIMETABLE,
      SAMPLE_HOLIDAYS,
      new Date(2026, 11, 10, 10, 45, 0, 0)
    );
    expect(result.items.find((i) => i.state === "now")?.courseCode).toBe("23Z302");
    expect(result.items.find((i) => i.state === "next")?.courseCode).toBe("23O305");
    expect(findNextWorkingDay("2026-12-24", SAMPLE_HOLIDAYS)).toBe("2026-12-28");
  });
});
