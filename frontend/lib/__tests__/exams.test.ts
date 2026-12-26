import { describe, expect, it } from "vitest";
import {
  enrichExamsWithStatus,
  getExamStatus,
  getOverviewUpcomingExams,
  getUpcomingSemesterExams,
} from "~/lib/exams";
import type { ExamEntry, ExamSeatingEntry } from "~/types";

const SAMPLE_CA_EXAMS: ExamEntry[] = [
  {
    id: "ca-23Z302-2026-12-01",
    category: "ca2",
    testLabel: "Test 2",
    courseCode: "23Z302",
    courseName: "Computer Organization and Architecture",
    date: "2026-12-01",
    slot: "P2",
    sessionLabel: "Slot P2 · Afternoon",
    startTime: "13:45",
    endTime: "15:15",
    displayTime: "1:45 PM – 3:15 PM",
  },
  {
    id: "ca-23Z301-2026-12-01",
    category: "ca2",
    testLabel: "Test 2",
    courseCode: "23Z301",
    courseName: "Linear Algebra",
    date: "2026-12-01",
    slot: "P1",
    sessionLabel: "Slot P1 · Forenoon",
    startTime: "08:30",
    endTime: "10:00",
    displayTime: "8:30 AM – 10:00 AM",
  },
  {
    id: "ca-23Z303-2026-12-03",
    category: "ca2",
    testLabel: "Test 2",
    courseCode: "23Z303",
    courseName: "Data Structures",
    date: "2026-12-03",
    slot: "P1",
    sessionLabel: "Slot P1 · Forenoon",
    startTime: "08:30",
    endTime: "10:00",
    displayTime: "8:30 AM – 10:00 AM",
  },
];

const SAMPLE_SEMESTER_EXAMS: ExamEntry[] = [
  {
    id: "sem-23Z303-2026-12-21",
    category: "semester",
    examSession: "SEMESTER EXAMINATIONS DEC 2026",
    courseCode: "23Z303",
    courseName: "Data Structures",
    date: "2026-12-21",
    slot: "AN",
    sessionLabel: "Afternoon Session",
    startTime: "13:55",
    endTime: "17:05",
    displayTime: "1:55 – 5:05 PM",
  },
  {
    id: "sem-23Z301-2026-12-16",
    category: "semester",
    examSession: "SEMESTER EXAMINATIONS DEC 2026",
    courseCode: "23Z301",
    courseName: "Linear Algebra",
    date: "2026-12-16",
    slot: "AN",
    sessionLabel: "Afternoon Session",
    startTime: "13:55",
    endTime: "17:05",
    displayTime: "1:55 – 5:05 PM",
  },
];

const ALL_EXAMS: ExamEntry[] = [...SAMPLE_CA_EXAMS, ...SAMPLE_SEMESTER_EXAMS];

const SAMPLE_SEATING: ExamSeatingEntry[] = [
  {
    // CA seating (note: seating parser uses sem- prefix from EpsWfSeating.aspx; matching by date+course+slot must still pair it!)
    examId: "sem-23Z301-2026-12-01",
    courseCode: "23Z301",
    courseName: "Linear Algebra",
    date: "2026-12-01",
    session: "FORENOON",
    displayTime: "8:30 AM – 10:00 AM",
    hall: "A-101",
    block: "A Block",
    floor: "1st Floor",
    seatNumber: "A-05",
    reportingTime: "8:15 AM",
  },
  {
    examId: "sem-23Z301-2026-12-16",
    courseCode: "23Z301",
    courseName: "Linear Algebra",
    date: "2026-12-16",
    session: "Afternoon (AN)",
    displayTime: "1:55 – 5:05 PM",
    hall: "J-304",
    block: "J Block",
    floor: "3rd Floor",
    seatNumber: "B-14",
    reportingTime: "1:35 PM",
  },
  {
    examId: "sem-23Z303-2026-12-21",
    courseCode: "23Z303",
    courseName: "Data Structures",
    date: "2026-12-21",
    session: "Afternoon (AN)",
    displayTime: "1:55 – 5:05 PM",
    hall: "F-202",
    block: "F Block",
    floor: "2nd Floor",
    seatNumber: "C-08",
    reportingTime: "1:35 PM",
  },
];

describe("exam schedule, Asia/Kolkata session end-time & overview selection", () => {
  it("before CA: shows only CA tests nearest first and pairs only matching CA halls", () => {
    const res = getOverviewUpcomingExams(ALL_EXAMS, SAMPLE_SEATING, "2026-11-28T09:00:00+05:30");

    expect(res.state).toBe("ca");
    expect(res.category).toBe("ca2");
    expect(res.label).toBe("Test 2");
    expect(res.exams.map((e) => e.courseCode)).toEqual(["23Z301", "23Z302", "23Z303"]);
    expect(res.exams.every((e) => e.category === "ca2")).toBe(true);
    expect(res.exams.every((e) => e.status === "upcoming")).toBe(true);
    // 23Z301 CA gets CA hall A-101 (NOT semester hall J-304)
    expect(res.exams[0].seating?.hall).toBe("A-101");
    // 23Z303 CA on Dec 3 must NOT inherit Dec 21 semester hall F-202
    expect(res.exams[2].seating).toBeUndefined();
  });

  it("during a CA session: keeps the in-progress CA test visible and evaluates in Asia/Kolkata", () => {
    // 2026-12-01 09:15 IST == 2026-12-01 03:45 UTC (during 23Z301 08:30-10:00 IST)
    const utcNow = new Date("2026-12-01T03:45:00Z");
    const res = getOverviewUpcomingExams(ALL_EXAMS, SAMPLE_SEATING, utcNow);

    expect(res.state).toBe("ca");
    expect(res.exams.map((e) => e.courseCode)).toEqual(["23Z301", "23Z302", "23Z303"]);
    expect(res.exams[0].status).toBe("in_progress");
    expect(res.exams[1].status).toBe("today");
    expect(res.exams[2].status).toBe("upcoming");
    expect(res.exams[0].seating?.hall).toBe("A-101");

    // Still in progress at exact session end minute (10:00:00 IST), completed at 10:00:01 IST
    expect(getExamStatus(SAMPLE_CA_EXAMS[1], "2026-12-01T10:00:00+05:30")).toBe("in_progress");
    expect(getExamStatus(SAMPLE_CA_EXAMS[1], "2026-12-01T10:00:01+05:30")).toBe("completed");
  });

  it("between two CA tests (same day and across days): hides finished CA test and keeps remaining CA tests", () => {
    // Same day at 11:00 IST: P1 (08:30-10:00) is completed; P2 (13:45-15:15) is still upcoming today
    const midDay = getOverviewUpcomingExams(ALL_EXAMS, SAMPLE_SEATING, "2026-12-01T11:00:00+05:30");
    expect(midDay.state).toBe("ca");
    expect(midDay.exams.map((e) => e.courseCode)).toEqual(["23Z302", "23Z303"]);
    expect(midDay.exams[0].status).toBe("today");
    expect(midDay.exams[1].status).toBe("upcoming");
    expect(midDay.exams.every((e) => e.category === "ca2")).toBe(true);

    // Same evening at 18:00 IST: both Dec 1 CA tests are completed; Dec 3 CA test remains
    const evening = getOverviewUpcomingExams(ALL_EXAMS, SAMPLE_SEATING, "2026-12-01T18:00:00+05:30");
    expect(evening.state).toBe("ca");
    expect(evening.exams.map((e) => e.courseCode)).toEqual(["23Z303"]);
    expect(evening.exams[0].daysUntil).toBe(2);
  });

  it("after the last CA (even on the same day after end time): switches to semester exams with matching semester halls", () => {
    // Dec 3 at 10:05 IST (5 minutes after the last CA test 08:30-10:00 ended)
    const res = getOverviewUpcomingExams(ALL_EXAMS, SAMPLE_SEATING, "2026-12-03T10:05:00+05:30");

    expect(res.state).toBe("semester");
    expect(res.category).toBe("semester");
    expect(res.exams.map((e) => e.courseCode)).toEqual(["23Z301", "23Z303"]);
    expect(res.exams[0].daysUntil).toBe(13);
    // Semester exam 23Z301 gets Dec 16 semester hall J-304 (NOT Dec 1 CA hall A-101)
    expect(res.exams[0].seating?.hall).toBe("J-304");
    expect(res.exams[1].seating?.hall).toBe("F-202");
  });

  it("during and after semester exams: stays visible until session end time, then reports all exams completed", () => {
    // During the last semester exam (Dec 21, 13:55-17:05 IST) at 17:00 IST -> still active
    const duringLast = getOverviewUpcomingExams(
      ALL_EXAMS,
      SAMPLE_SEATING,
      "2026-12-21T17:00:00+05:30"
    );
    expect(duringLast.state).toBe("semester");
    expect(duringLast.exams.map((e) => e.courseCode)).toEqual(["23Z303"]);
    expect(duringLast.exams[0].status).toBe("in_progress");

    // 5 minutes after the last semester exam ended (Dec 21, 17:10 IST) -> all exams completed
    const afterLast = getOverviewUpcomingExams(
      ALL_EXAMS,
      SAMPLE_SEATING,
      "2026-12-21T17:10:00+05:30"
    );
    expect(afterLast.state).toBe("completed");
    expect(afterLast.exams).toHaveLength(0);

    // Days after all semester exams -> still completed
    const daysAfter = getOverviewUpcomingExams(
      ALL_EXAMS,
      SAMPLE_SEATING,
      "2026-12-24T10:00:00+05:30"
    );
    expect(daysAfter.state).toBe("completed");
    expect(daysAfter.exams).toHaveLength(0);
  });

  it("returns not_published when nothing is published, and completed when only CA existed and all CA ended", () => {
    const none = getOverviewUpcomingExams([], [], "2026-11-15T10:00:00+05:30");
    expect(none.state).toBe("not_published");
    expect(none.exams).toHaveLength(0);

    const onlyCaDone = getOverviewUpcomingExams(
      SAMPLE_CA_EXAMS,
      SAMPLE_SEATING,
      "2026-12-03T11:00:00+05:30"
    );
    expect(onlyCaDone.state).toBe("completed");
    expect(onlyCaDone.exams).toHaveLength(0);
  });

  it("does not mark an exam completed at start of day when session endTime is missing/00:00", () => {
    const unparsed: ExamEntry = {
      ...SAMPLE_CA_EXAMS[1],
      startTime: "00:00",
      endTime: "00:00",
    };
    expect(getExamStatus(unparsed, "2026-12-01T08:00:00+05:30")).toBe("today");
    expect(getExamStatus(unparsed, "2026-12-02T00:01:00+05:30")).toBe("completed");
  });

  it("preserves legacy enrichExamsWithStatus and getUpcomingSemesterExams behavior", () => {
    const ca2 = enrichExamsWithStatus(ALL_EXAMS, "2026-12-10", "ca2");
    expect(ca2.every((e) => e.status === "completed")).toBe(true);

    const upcoming = getUpcomingSemesterExams(ALL_EXAMS, SAMPLE_SEATING, "2026-12-10");
    expect(upcoming).toHaveLength(2);
    expect(upcoming[0].daysUntil).toBe(6);
    expect(upcoming[0].seating?.hall).toBe("J-304");

    const today = enrichExamsWithStatus(ALL_EXAMS, "2026-12-16", "semester");
    expect(today[0].status).toBe("today");

    expect(getUpcomingSemesterExams(ALL_EXAMS, SAMPLE_SEATING, "2026-12-24")).toHaveLength(0);
  });
});
