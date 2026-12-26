import type { HolidayEntry } from "~/types";

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/**
 * Safely parses `YYYY-MM-DD` in local time (avoiding UTC off-by-one shifts).
 */
export function parseDateKey(dateKey: string): Date {
  const [y, m, d] = dateKey.split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1, 0, 0, 0, 0);
}

export function formatDateKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

/**
 * Single source of current wall-clock time across CampusOS (no demo date overrides).
 */
export function getNow(): Date {
  return new Date();
}

export function getTodayDateKey(): string {
  return formatDateKey(getNow());
}

export const IST_TIME_ZONE = "Asia/Kolkata";
const IST_OFFSET_MS = 330 * 60_000;

export interface IstDateParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  dateKey: string;
  minutesOfDay: number;
}

/**
 * Extracts wall-clock date/time components in Asia/Kolkata (IST, UTC+05:30),
 * independent of the host or browser local timezone.
 */
export function getIstDateParts(date: Date): IstDateParts {
  const shifted = new Date(date.getTime() + IST_OFFSET_MS);
  const year = shifted.getUTCFullYear();
  const month = shifted.getUTCMonth() + 1;
  const day = shifted.getUTCDate();
  const hour = shifted.getUTCHours();
  const minute = shifted.getUTCMinutes();
  const second = shifted.getUTCSeconds();
  return {
    year,
    month,
    day,
    hour,
    minute,
    second,
    dateKey: `${year}-${pad2(month)}-${pad2(day)}`,
    minutesOfDay: hour * 60 + minute,
  };
}

/**
 * Converts a YYYY-MM-DD date and HH:mm time in Asia/Kolkata into UTC epoch ms.
 */
export function toIstTimestampMs(dateKey: string, hhmm: string, seconds = 0): number {
  const [y, m, d] = dateKey.split("-").map(Number);
  const [h, min] = hhmm.split(":").map(Number);
  return Date.UTC(y, (m || 1) - 1, d || 1, h || 0, min || 0, seconds) - IST_OFFSET_MS;
}

/**
 * Parses a Date or ISO date/datetime string into a Date instant.
 * - Date-only `YYYY-MM-DD` is anchored to 00:00:00+05:30 (Asia/Kolkata).
 * - Timezone-naive `YYYY-MM-DDTHH:mm[:ss]` is anchored to +05:30 (Asia/Kolkata).
 * - Strings with explicit `Z` or `±HH:MM` offset are parsed as exact instants.
 */
export function parseIstDateTime(input: Date | string): Date {
  if (input instanceof Date) return input;
  const raw = input.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    return new Date(`${raw}T00:00:00+05:30`);
  }
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?$/.test(raw)) {
    const normalized = raw.replace(" ", "T");
    const withSeconds = normalized.length === 16 ? `${normalized}:00` : normalized;
    return new Date(`${withSeconds}+05:30`);
  }
  return new Date(raw);
}

/**
 * Whole-day difference `toKey - fromKey` using UTC midnight to stay DST-safe.
 */
export function diffDays(fromKey: string, toKey: string): number {
  const [fy, fm, fd] = fromKey.split("-").map(Number);
  const [ty, tm, td] = toKey.split("-").map(Number);
  const fromUtc = Date.UTC(fy, fm - 1, fd);
  const toUtc = Date.UTC(ty, tm - 1, td);
  return Math.round((toUtc - fromUtc) / 86_400_000);
}

export function addDays(dateKey: string, days: number): string {
  const d = parseDateKey(dateKey);
  d.setDate(d.getDate() + days);
  return formatDateKey(d);
}

/** Returns JS weekday: 0=Sun, 1=Mon ... 6=Sat */
export function getWeekday(dateKey: string): number {
  return parseDateKey(dateKey).getDay();
}

export function timeToMinutes(hhmm: string): number {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
}

export function formatMinutesCountdown(minutes: number): string {
  const clamped = Math.max(0, Math.round(minutes));
  if (clamped < 60) return `${clamped}m`;
  const hrs = Math.floor(clamped / 60);
  const rem = clamped % 60;
  return rem === 0 ? `${hrs}h` : `${hrs}h ${rem}m`;
}

export function formatFriendlyDate(dateKey: string): string {
  const d = parseDateKey(dateKey);
  return d.toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatShortDate(dateKey: string): string {
  const d = parseDateKey(dateKey);
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

export function formatLongDate(dateKey: string): string {
  const d = parseDateKey(dateKey);
  return d.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
}

/**
 * Formats an ISO `YYYY-MM-DD` date as `DD-MM-YYYY` (matching the Studzone attendance portal).
 */
export function formatPortalDateDDMMYYYY(isoDate: string | null | undefined): string {
  if (!isoDate) return "—";
  const s = isoDate.trim().slice(0, 10);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (!m) return isoDate;
  return `${m[3]}-${m[2]}-${m[1]}`;
}

/**
 * Returns true if the college is closed (weekend OR `isHoliday === true`).
 * Decoration-only festivals (like Holi with `isHoliday: false`) return false.
 */
export function isCollegeHoliday(dateKey: string, holidays: HolidayEntry[]): boolean {
  const dow = getWeekday(dateKey);
  if (dow === 0 || dow === 6) return true;
  return holidays.some((h) => h.date === dateKey && h.isHoliday);
}

export function findHolidayEntry(
  dateKey: string,
  holidays: HolidayEntry[]
): HolidayEntry | undefined {
  return holidays.find((h) => h.date === dateKey);
}

export function findNextWorkingDay(
  afterDateKey: string,
  holidays: HolidayEntry[],
  maxLookahead = 60
): string | null {
  for (let offset = 1; offset <= maxLookahead; offset++) {
    const candidate = addDays(afterDateKey, offset);
    if (!isCollegeHoliday(candidate, holidays)) {
      return candidate;
    }
  }
  return null;
}
