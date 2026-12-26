import {
  findHolidayEntry,
  findNextWorkingDay,
  formatDateKey,
  getWeekday,
  isCollegeHoliday,
  timeToMinutes,
} from "~/lib/date";
import type {
  CourseMeta,
  HolidayEntry,
  MergedTimetableBlock,
  PeriodSlot,
  TimetableData,
  TimetableDaySchedule,
  UpcomingClassesResult,
  UpcomingClassItem,
} from "~/types";

export interface ScheduledDayPeriod {
  period: number; // 1..8
  courseCode: string;
  course: CourseMeta;
  slot: PeriodSlot;
}

export function getDaySchedule(
  timetable: TimetableData,
  weekday: number
): TimetableDaySchedule | undefined {
  return timetable.schedule.find((d) => d.day === weekday);
}

/**
 * Returns every scheduled period on `dateKey` derived directly from the weekly
 * timetable. Returns an empty array on weekends and college holidays
 * (`isHoliday === true`), while still returning periods on decoration-only days.
 */
export function getDayPeriods(
  timetable: TimetableData,
  dateKey: string,
  holidays: HolidayEntry[]
): ScheduledDayPeriod[] {
  if (isCollegeHoliday(dateKey, holidays)) return [];
  const dow = getWeekday(dateKey);
  const daySchedule = getDaySchedule(timetable, dow);
  if (!daySchedule) return [];

  const results: ScheduledDayPeriod[] = [];
  daySchedule.slots.forEach((courseCode, idx) => {
    if (!courseCode) return;
    const slot = timetable.periods[idx];
    const course = timetable.courses[courseCode];
    if (!slot || !course) return;
    results.push({
      period: slot.period,
      courseCode,
      course,
      slot,
    });
  });

  return results;
}

/**
 * Returns only attendance-tracked periods for a given date (excludes TWM).
 */
export function getTrackableDayPeriods(
  timetable: TimetableData,
  dateKey: string,
  holidays: HolidayEntry[]
): ScheduledDayPeriod[] {
  return getDayPeriods(timetable, dateKey, holidays).filter((p) => p.course.tracksAttendance);
}

/**
 * Merges consecutive identical course slots into contiguous blocks (e.g., 4-period labs
 * or 2-period blocks) for the weekly timetable table and daily timeline.
 */
export function getMergedDayBlocks(
  timetable: TimetableData,
  daySchedule: TimetableDaySchedule
): MergedTimetableBlock[] {
  const blocks: MergedTimetableBlock[] = [];
  let i = 0;

  while (i < daySchedule.slots.length) {
    const code = daySchedule.slots[i];
    const startSlot = timetable.periods[i];

    if (code === null) {
      blocks.push({
        courseCode: null,
        startPeriod: startSlot.period,
        endPeriod: startSlot.period,
        span: 1,
        startTime: startSlot.startTime,
        endTime: startSlot.endTime,
        isLab: false,
      });
      i++;
      continue;
    }

    let endIdx = i;
    while (endIdx + 1 < daySchedule.slots.length && daySchedule.slots[endIdx + 1] === code) {
      endIdx++;
    }

    const endSlot = timetable.periods[endIdx];
    const course = timetable.courses[code];
    blocks.push({
      courseCode: code,
      startPeriod: startSlot.period,
      endPeriod: endSlot.period,
      span: endIdx - i + 1,
      startTime: startSlot.startTime,
      endTime: endSlot.endTime,
      isLab: course?.kind === "lab",
    });

    i = endIdx + 1;
  }

  return blocks;
}

export function getCurrentPeriodNumber(periods: PeriodSlot[], now: Date): number | null {
  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  for (const p of periods) {
    const start = timeToMinutes(p.startTime);
    const end = timeToMinutes(p.endTime);
    if (nowMinutes >= start && nowMinutes < end) {
      return p.period;
    }
  }
  return null;
}

function format12Hour(hhmm: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  const suffix = h >= 12 ? "PM" : "AM";
  const hr12 = h % 12 === 0 ? 12 : h % 12;
  return `${hr12}:${String(m).padStart(2, "0")} ${suffix}`;
}

function buildItemsForDay(
  timetable: TimetableData,
  dateKey: string,
  daySchedule: TimetableDaySchedule,
  nowMinutes: number | null
): UpcomingClassItem[] {
  const merged = getMergedDayBlocks(timetable, daySchedule).filter((b) => b.courseCode !== null);
  let assignedNext = false;

  return merged.map((block) => {
    const code = block.courseCode!;
    const course = timetable.courses[code];
    const startMin = timeToMinutes(block.startTime);
    const endMin = timeToMinutes(block.endTime);

    let state: UpcomingClassItem["state"] = "upcoming";
    let minutesUntilStart: number | null = null;
    let minutesRemaining: number | null = null;

    if (nowMinutes === null) {
      // Next working day: highlight first class as "next"
      if (!assignedNext) {
        state = "next";
        assignedNext = true;
      } else {
        state = "upcoming";
      }
    } else if (nowMinutes >= endMin) {
      state = "completed";
    } else if (nowMinutes >= startMin && nowMinutes < endMin) {
      state = "now";
      minutesRemaining = endMin - nowMinutes;
    } else {
      minutesUntilStart = startMin - nowMinutes;
      if (!assignedNext) {
        state = "next";
        assignedNext = true;
      } else {
        state = "upcoming";
      }
    }

    return {
      id: `${dateKey}-p${block.startPeriod}-${code}`,
      courseCode: code,
      courseName: course?.name ?? code,
      kind: course?.kind ?? "theory",
      startPeriod: block.startPeriod,
      endPeriod: block.endPeriod,
      periodCount: block.span,
      startTime: block.startTime,
      endTime: block.endTime,
      displayRange: `${format12Hour(block.startTime)} – ${format12Hour(block.endTime)}`,
      state,
      minutesUntilStart,
      minutesRemaining,
    };
  });
}

/**
 * Derives the Upcoming Classes timeline directly from the weekly timetable.
 * - On a working day before the last class ends: shows today's classes with
 *   "Now" / "Next" badges and countdowns.
 * - After the last class (or on a weekend / holiday): automatically advances
 *   to the next working day.
 */
export function getUpcomingClasses(
  timetable: TimetableData,
  holidays: HolidayEntry[],
  now: Date
): UpcomingClassesResult {
  const todayKey = formatDateKey(now);
  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  const todayHoliday = isCollegeHoliday(todayKey, holidays);

  if (!todayHoliday) {
    const dow = getWeekday(todayKey);
    const daySchedule = getDaySchedule(timetable, dow);
    if (daySchedule) {
      const items = buildItemsForDay(timetable, todayKey, daySchedule, nowMinutes);
      const hasRemaining = items.some((item) => item.state !== "completed");
      if (hasRemaining) {
        return {
          dateKey: todayKey,
          dayName: daySchedule.dayName,
          isToday: true,
          isNextWorkingDay: false,
          items,
        };
      }
    }
  }

  // Advance to next working day
  const holidayEntry = findHolidayEntry(todayKey, holidays);
  const dow = getWeekday(todayKey);
  const reason = holidayEntry?.isHoliday
    ? `Holiday today (${holidayEntry.name})`
    : dow === 0 || dow === 6
      ? "Weekend — showing next working day"
      : "Today's classes have ended — showing next working day";

  const nextKey = findNextWorkingDay(todayKey, holidays);
  if (!nextKey) {
    return {
      dateKey: todayKey,
      dayName: "",
      isToday: false,
      isNextWorkingDay: true,
      reason,
      items: [],
    };
  }

  const nextSchedule = getDaySchedule(timetable, getWeekday(nextKey));
  if (!nextSchedule) {
    return {
      dateKey: nextKey,
      dayName: "",
      isToday: false,
      isNextWorkingDay: true,
      reason,
      items: [],
    };
  }

  return {
    dateKey: nextKey,
    dayName: nextSchedule.dayName,
    isToday: false,
    isNextWorkingDay: true,
    reason,
    items: buildItemsForDay(timetable, nextKey, nextSchedule, null),
  };
}
