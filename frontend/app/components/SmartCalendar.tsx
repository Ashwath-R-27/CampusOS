"use client";

import { useMemo, useState } from "react";
import {
  CalendarOff,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Eraser,
  GraduationCap,
  History,
  Lock,
  RotateCcw,
  X,
} from "lucide-react";
import { getCourseColor } from "~/config/academic";
import {
  calculateProjectedAttendance,
  evaluateCalendarDayAvailability,
  evaluateDayCourseLocks,
  formatPortalPercent,
  getOfficialAttendanceSummary,
} from "~/lib/attendance";
import {
  findHolidayEntry,
  formatLongDate,
  formatPortalDateDDMMYYYY,
  getNow,
  getTodayDateKey,
} from "~/lib/date";
import { formatAttendanceUpToLabel } from "~/lib/sync-status";
import { getDayPeriods, getMergedDayBlocks, getTrackableDayPeriods } from "~/lib/timetable";
import type { AnchorRect } from "~/lib/popup-motion";
import { getAcademicSchedule, getAttendance, getExams, getTimetable } from "~/services";
import type { AttendanceStatus, ExamEntry, HolidayEntry, TimetableDaySchedule } from "~/types";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState } from "@/components/ui/DataState";
import { FestivalArtwork, FestivalBanner, getFestivalStyle } from "@/components/ui/FestivalEffects";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useAttendanceSimulation } from "@/hooks/useAttendanceSimulation";

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const WEEKDAY_HEADERS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"];

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function dateKey(y: number, m: number, d: number): string {
  return `${y}-${pad2(m + 1)}-${pad2(d)}`;
}

function buildMonthGrid(year: number, month: number): (number | null)[] {
  const firstDow = new Date(year, month, 1).getDay();
  const leading = (firstDow + 6) % 7;
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: (number | null)[] = [];
  for (let i = 0; i < leading; i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

const STATUS_META: Record<
  AttendanceStatus,
  { label: string; short: string; colorVar: string }
> = {
  present: { label: "Present", short: "P", colorVar: "var(--ec-present)" },
  exemption: { label: "Exemption", short: "E", colorVar: "var(--ec-exemption)" },
  absent: { label: "Absent", short: "A", colorVar: "var(--ec-absent)" },
};

export default function SmartCalendar() {
  const { dataVersion } = useAuth();
  const { prefs, updatePrefs } = usePreferences();

  const today = useMemo(() => getNow(), []);
  const todayKey = useMemo(() => getTodayDateKey(), []);

  const [year, setYear] = useState<number>(() => today.getFullYear());
  const [month, setMonth] = useState<number>(() => today.getMonth());
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [selectedAnchorRect, setSelectedAnchorRect] = useState<AnchorRect | null>(null);
  const [showCourseImpact, setShowCourseImpact] = useState(false);
  const [showHistory, setShowHistory] = useState(false);

  const attendanceReq = useAsyncData(() => getAttendance(), [dataVersion]);
  const timetableReq = useAsyncData(() => getTimetable(), [dataVersion]);
  const scheduleReq = useAsyncData(() => getAcademicSchedule(), [dataVersion]);
  const examsReq = useAsyncData(() => getExams(), [dataVersion]);

  const {
    marks,
    history,
    saving,
    setPeriodMark,
    clearPeriodMark,
    setMultipleMarks,
    clearMultipleMarks,
    clearDayMarks,
    resetSimulation,
  } = useAttendanceSimulation();

  const monthPills = useMemo(() => {
    const arr: { y: number; m: number }[] = [];
    for (let i = -2; i <= 4; i++) {
      const d = new Date(today.getFullYear(), today.getMonth() + i, 1);
      arr.push({ y: d.getFullYear(), m: d.getMonth() });
    }
    return arr;
  }, [today]);

  const grid = useMemo(() => buildMonthGrid(year, month), [year, month]);
  const holidays = useMemo(() => scheduleReq.data?.holidays ?? [], [scheduleReq.data]);
  const exams = useMemo(() => examsReq.data ?? [], [examsReq.data]);
  const includeExemptions = prefs.includeExemptions;

  const effectiveLastWorkingDay =
    scheduleReq.data?.lastWorkingDay || prefs.lastWorkingDayOverride || null;

  const examsByDate = useMemo(() => {
    const map: Record<string, ExamEntry[]> = {};
    for (const exam of exams) (map[exam.date] ??= []).push(exam);
    return map;
  }, [exams]);

  const markMap = useMemo(() => {
    const map = new Map<string, AttendanceStatus>();
    for (const m of marks) map.set(`${m.date}|${m.period}`, m.status);
    return map;
  }, [marks]);

  const hasAttendanceCourses = Boolean(
    attendanceReq.status === "ready" &&
      attendanceReq.data &&
      attendanceReq.data.courses.some((c) => c.total > 0)
  );
  const officialSummary = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceCourses) return null;
    return getOfficialAttendanceSummary(attendanceReq.data, {
      minPercent: prefs.minAttendancePercent,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [attendanceReq.data, hasAttendanceCourses, prefs.minAttendancePercent, includeExemptions]);

  const projectedSummary = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceCourses) return null;
    return calculateProjectedAttendance(attendanceReq.data, marks, {
      minPercent: prefs.minAttendancePercent,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [
    attendanceReq.data,
    hasAttendanceCourses,
    marks,
    prefs.minAttendancePercent,
    includeExemptions,
  ]);

  const monthFestivals = useMemo<HolidayEntry[]>(() => {
    const prefix = `${year}-${pad2(month + 1)}-`;
    return holidays.filter((h) => h.date.startsWith(prefix) && h.hasDecoration);
  }, [holidays, year, month]);

  const loading =
    attendanceReq.loading || timetableReq.loading || scheduleReq.loading || examsReq.loading;
  const error = timetableReq.error;

  if (loading) {
    return <LoadingState label="Loading Smart Calendar & Attendance Simulator..." rows={5} />;
  }

  if (error || !timetableReq.data) {
    return (
      <ErrorState
        title="Calendar data unavailable"
        message={error ?? "Unable to load timetable data."}
        onRetry={() => {
          attendanceReq.retry();
          timetableReq.retry();
          scheduleReq.retry();
          examsReq.retry();
        }}
      />
    );
  }

  const timetableData = timetableReq.data;
  const officialCourses = hasAttendanceCourses ? attendanceReq.data?.courses ?? [] : [];
  const lastSyncedDate = hasAttendanceCourses ? attendanceReq.data?.lastSyncedDate || "" : "";
  const isPortalUpdating = Boolean(hasAttendanceCourses && attendanceReq.data?.portalUpdating);
  const simActive = (projectedSummary?.appliedSimulatedMarksCount ?? 0) > 0;
  const safeSubjectsCount = projectedSummary
    ? projectedSummary.courses.filter((c) => c.meetsMinimum).length
    : 0;
  const belowSubjectsCount = projectedSummary
    ? projectedSummary.courses.length - safeSubjectsCount
    : 0;

  const evalDay = (dk: string) => {
    const trackableForDay = getTrackableDayPeriods(timetableData, dk, holidays);
    return evaluateCalendarDayAvailability(dk, {
      hasAttendanceSnapshot: hasAttendanceCourses,
      lastSyncedDate: lastSyncedDate || null,
      lastWorkingDay: effectiveLastWorkingDay,
      holidays,
      exams,
      courses: officialCourses,
      scheduledCourseCodes: trackableForDay.map((p) => p.courseCode),
    });
  };

  const selectedAvailability = selectedKey ? evalDay(selectedKey) : null;
  const selectedHoliday = selectedKey ? findHolidayEntry(selectedKey, holidays) : undefined;
  const selectedExams = selectedKey ? examsByDate[selectedKey] ?? [] : [];
  const selectedAllPeriods =
    selectedKey && selectedAvailability?.hasRegularClasses
      ? getDayPeriods(timetableData, selectedKey, holidays)
      : [];
  const selectedTrackable =
    selectedKey && selectedAvailability?.hasRegularClasses
      ? getTrackableDayPeriods(timetableData, selectedKey, holidays)
      : [];

  const selectedCourseLocks =
    selectedKey && hasAttendanceCourses
      ? evaluateDayCourseLocks(
          selectedKey,
          selectedTrackable.map((p) => p.courseCode),
          attendanceReq.data
        )
      : null;

  const selectedUnlockedTrackable = selectedTrackable.filter((p) => {
    if (!selectedCourseLocks) return true;
    return !selectedCourseLocks.byCourseCode[p.courseCode.trim().toUpperCase()]?.isLocked;
  });

  const selectedBlocks = (() => {
    if (!selectedKey || !selectedAvailability?.hasRegularClasses) return [];
    const dow = new Date(`${selectedKey}T00:00:00`).getDay();
    const sched: TimetableDaySchedule | undefined = timetableData.schedule.find(
      (s) => s.day === dow
    );
    if (!sched) return [];
    return getMergedDayBlocks(timetableData, sched).filter((b) => b.courseCode !== null);
  })();

  const selectedDayHasSimMarks = selectedKey
    ? marks.some((m) => m.date === selectedKey)
    : false;

  const selectedDayCoursesSummary = (() => {
    if (!projectedSummary || selectedBlocks.length === 0) return [];
    const codes = Array.from(
      new Set(
        selectedBlocks
          .map((b) => b.courseCode?.trim().toUpperCase())
          .filter((c): c is string => Boolean(c))
      )
    );
    return projectedSummary.courses.filter((c) => codes.includes(c.courseCode.trim().toUpperCase()));
  })();

  return (
    <div className="ec-card rounded-3xl p-4 sm:p-6 space-y-5 text-[var(--ec-text)]">
      {/* Header + Per-Subject Simulator Status */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-[var(--ec-muted)] ec-text-12 font-mono uppercase tracking-widest">
            <GraduationCap className="h-4 w-4 text-[var(--ec-primary)]" aria-hidden="true" />
            Per-Subject Attendance Simulator &amp; Calendar
          </div>
          <h3 className="ec-text-28 font-extrabold text-[var(--ec-text)]">
            {MONTH_NAMES[month]}{" "}
            <span className="text-[var(--ec-muted)] font-normal">{year}</span>
          </h3>
          <div className="flex flex-wrap items-center gap-2 ec-text-12 font-mono text-[var(--ec-muted)]">
            {hasAttendanceCourses && lastSyncedDate ? (
              <span>
                Entries locked per subject through each &ldquo;To&rdquo; date (latest:{" "}
                <span className="text-[var(--ec-text)]">
                  {formatPortalDateDDMMYYYY(lastSyncedDate)}
                </span>
                )
              </span>
            ) : (
              <span>Yet to be Published</span>
            )}
            {isPortalUpdating && (
              <span
                className="rounded-full border px-2 py-0.5 text-[11px] font-semibold text-[var(--ec-exemption)]"
                style={{
                  borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                  backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
                }}
              >
                {formatAttendanceUpToLabel(lastSyncedDate)}
              </span>
            )}
            {effectiveLastWorkingDay ? (
              <span>
                · Last working day:{" "}
                <span className="text-[var(--ec-text)]">
                  {formatPortalDateDDMMYYYY(effectiveLastWorkingDay)}
                </span>
              </span>
            ) : null}
          </div>
        </div>

        {/* Per-Subject Status Card (No Total Attendance %) */}
        <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3">
          <div className="space-y-2 min-w-[220px]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="ec-text-14 font-bold text-[var(--ec-text)]">
                {!projectedSummary
                  ? "Yet to be Published"
                  : simActive
                    ? `Simulated (${projectedSummary.appliedSimulatedMarksCount} mark${
                        projectedSummary.appliedSimulatedMarksCount === 1 ? "" : "s"
                      })`
                    : "Per-Subject Standing"}
              </span>
              {projectedSummary && (
                <div className="flex items-center gap-1.5 font-mono ec-text-12">
                  <span className="rounded-md bg-[var(--ec-present)]/14 px-2 py-0.5 font-bold text-[var(--ec-present)]">
                    {safeSubjectsCount} ≥{prefs.minAttendancePercent}%
                  </span>
                  {belowSubjectsCount > 0 && (
                    <span className="rounded-md bg-[var(--ec-absent)]/14 px-2 py-0.5 font-bold text-[var(--ec-absent)]">
                      {belowSubjectsCount} &lt;{prefs.minAttendancePercent}%
                    </span>
                  )}
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {projectedSummary && (
                <>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={includeExemptions}
                    onClick={() => updatePrefs({ includeExemptions: !includeExemptions })}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 ec-text-12 font-semibold cursor-pointer ${
                      includeExemptions
                        ? "border-[var(--ec-exemption)]/55 bg-[var(--ec-exemption)]/12 text-[var(--ec-text)]"
                        : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-muted)]"
                    }`}
                  >
                    {includeExemptions ? "Incl. Exemp" : "Regular Only"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowCourseImpact((v) => !v)}
                    className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-primary)] hover:border-[var(--ec-primary)] cursor-pointer"
                  >
                    Per-subject
                    {showCourseImpact ? (
                      <ChevronUp className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5" />
                    )}
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => setShowHistory((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
              >
                <History className="h-3.5 w-3.5" />
                History ({history.length})
              </button>
              <button
                type="button"
                onClick={() => void resetSimulation()}
                disabled={!hasAttendanceCourses || marks.length === 0 || saving}
                className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-absent)] disabled:opacity-40 cursor-pointer"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Reset
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Last Working Day control */}
      <div className="flex justify-end ec-text-12">
        <label className="inline-flex items-center gap-2 font-mono text-[var(--ec-muted)]">
          <span>Last Working Day:</span>
          <input
            type="date"
            value={effectiveLastWorkingDay ?? ""}
            onChange={(e) => updatePrefs({ lastWorkingDayOverride: e.target.value })}
            aria-label="Configure last working day"
            className="rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2 py-1 ec-text-12 text-[var(--ec-text)]"
          />
        </label>
      </div>

      {/* Collapsible Server Simulation History */}
      {showHistory && (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-4 space-y-2">
          <div className="flex items-center justify-between">
            <h4 className="ec-text-14 font-bold text-[var(--ec-text)] flex items-center gap-1.5">
              <History className="h-4 w-4 text-[var(--ec-primary)]" />
              Saved Simulation History
            </h4>
            <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
              {marks.length} active mark(s)
            </span>
          </div>
          {history.length === 0 ? (
            <p className="ec-text-14 text-[var(--ec-muted)]">No simulation changes recorded yet.</p>
          ) : (
            <ul className="space-y-1.5 max-h-40 overflow-y-auto custom-scrollbar ec-text-12 font-mono">
              {history.slice(0, 12).map((h) => (
                <li
                  key={h.id}
                  className="flex items-center justify-between gap-2 rounded-lg bg-[var(--ec-surface)] px-3 py-1.5"
                >
                  <span className="text-[var(--ec-text)]">{h.action}</span>
                  <span className="text-[var(--ec-muted)] truncate">
                    {JSON.stringify(h.detail)}
                  </span>
                  <span className="text-[var(--ec-muted)] shrink-0">
                    {h.createdAt.slice(0, 16).replace("T", " ")}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Per-Subject Projected Breakdown */}
      {(showCourseImpact || simActive) && projectedSummary && officialSummary && (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/70 p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 ec-text-14">
            <span className="font-semibold text-[var(--ec-text)] flex items-center gap-1.5">
              Per-Subject Projection
              {simActive && (
                <span className="font-mono ec-text-12 text-[var(--ec-accent)]">· Simulated</span>
              )}
            </span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {projectedSummary.courses.map((course) => {
              const base = officialSummary.courses.find((o) => o.courseCode === course.courseCode);
              const delta = base
                ? Math.round((course.rawPercentage - base.rawPercentage) * 100) / 100
                : 0;
              return (
                <div
                  key={course.courseCode}
                  className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-2 flex items-center justify-between gap-2"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <CourseBadge code={course.courseCode} size="xs" />
                      <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                        {course.attended}/{course.total}
                      </span>
                    </div>
                    <p className="text-[11px] font-mono text-[var(--ec-muted)] truncate mt-0.5">
                      {course.entriesStartDate
                        ? `Entries start ${formatPortalDateDDMMYYYY(course.entriesStartDate)}`
                        : course.meetsMinimum
                          ? `Can miss ${course.safeSkips}`
                          : `Attend next ${course.classesNeeded}`}
                    </p>
                  </div>
                  <div className="text-right shrink-0 font-mono">
                    <div
                      className="ec-text-14 font-bold"
                      style={{
                        color: !course.meetsMinimum ? "var(--ec-absent)" : "var(--ec-present)",
                      }}
                    >
                      {formatPortalPercent(course.percentage)}
                    </div>
                    {delta !== 0 && (
                      <div
                        className="text-[11px]"
                        style={{ color: delta > 0 ? "var(--ec-present)" : "var(--ec-absent)" }}
                      >
                        {delta > 0 ? `+${delta.toFixed(1)}%` : `${delta.toFixed(1)}%`}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Festival Banner(s) for Viewed Month */}
      {monthFestivals.length > 0 && (
        <div className="space-y-2.5">
          {monthFestivals.map((fest) => (
            <FestivalBanner key={`${fest.date}-${fest.name}`} entry={fest} compact />
          ))}
        </div>
      )}

      {/* Month Switcher + Legend */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            onClick={() => {
              const d = new Date(year, month - 1, 1);
              setYear(d.getFullYear());
              setMonth(d.getMonth());
            }}
            aria-label="Previous month"
            className="p-2 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:border-[var(--ec-primary)] cursor-pointer shrink-0"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>

          <div className="flex gap-1.5 overflow-x-auto no-scrollbar">
            {monthPills.map(({ y, m }) => {
              const active = y === year && m === month;
              return (
                <button
                  key={`${y}-${m}`}
                  type="button"
                  onClick={() => {
                    setYear(y);
                    setMonth(m);
                  }}
                  className={`whitespace-nowrap px-3 py-1.5 rounded-xl ec-text-12 font-mono border transition cursor-pointer shrink-0 ${
                    active
                      ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white font-bold"
                      : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
                  }`}
                >
                  {MONTH_NAMES[m].slice(0, 3).toUpperCase()} {y}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => {
              const d = new Date(year, month + 1, 1);
              setYear(d.getFullYear());
              setMonth(d.getMonth());
            }}
            aria-label="Next month"
            className="p-2 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:border-[var(--ec-primary)] cursor-pointer shrink-0"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 ec-text-12 font-mono text-[var(--ec-muted)]">
          <LegendDot color="var(--ec-present)" label="Present" />
          <LegendDot color="var(--ec-exemption)" label="Exemption" />
          <LegendDot color="var(--ec-absent)" label="Absent / Holiday" />
          <LegendDot color="var(--ec-primary)" label="CA / Exam" />
        </div>
      </div>

      {/* Calendar Grid */}
      <div className="rounded-2xl border border-[var(--ec-border)] overflow-hidden bg-[var(--ec-bg)]/50">
        <div className="grid grid-cols-7 border-b border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]">
          {WEEKDAY_HEADERS.map((w) => (
            <div
              key={w}
              className="text-center text-[11px] sm:ec-text-12 font-mono font-bold tracking-widest text-[var(--ec-muted)] py-2.5"
            >
              {w}
            </div>
          ))}
        </div>

        <div className="grid grid-cols-7">
          {grid.map((d, idx) => {
            if (d === null) {
              return (
                <div
                  key={`empty-${idx}`}
                  className="border-b border-r border-[var(--ec-border)]/50 min-h-[70px] sm:min-h-[108px] md:min-h-[124px] bg-[var(--ec-bg)]/30"
                />
              );
            }

            const dk = dateKey(year, month, d);
            const isToday = dk === todayKey;
            const avail = evalDay(dk);
            const holiday = findHolidayEntry(dk, holidays);
            const dayExams = examsByDate[dk] ?? [];
            const dayPeriods = avail.hasRegularClasses
              ? getDayPeriods(timetableData, dk, holidays)
              : [];
            const trackable = avail.hasRegularClasses
              ? getTrackableDayPeriods(timetableData, dk, holidays)
              : [];
            const festStyle =
              holiday?.isHoliday &&
              holiday.hasDecoration &&
              holiday.festivalTheme &&
              holiday.festivalTheme !== "none"
                ? getFestivalStyle(holiday.festivalTheme)
                : null;

            let pCount = 0;
            let eCount = 0;
            let aCount = 0;
            for (const p of trackable) {
              const st = markMap.get(`${dk}|${p.period}`);
              if (st === "present") pCount++;
              else if (st === "exemption") eCount++;
              else if (st === "absent") aCount++;
            }
            const markedCount = pCount + eCount + aCount;

            return (
              <button
                key={dk}
                type="button"
                onClick={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  setSelectedAnchorRect({
                    top: rect.top,
                    left: rect.left,
                    width: rect.width,
                    height: rect.height,
                  });
                  setSelectedKey(dk);
                }}
                aria-label={`${dk}, ${avail.label}`}
                style={festStyle ? { background: festStyle.cellGradient } : undefined}
                className={`group relative text-left border-b border-r border-[var(--ec-border)]/55 min-h-[70px] sm:min-h-[108px] md:min-h-[124px] p-1.5 sm:p-2.5 flex flex-col justify-between transition hover:bg-[var(--ec-primary)]/8 cursor-pointer overflow-hidden ${
                  isToday ? "ring-2 ring-inset ring-[var(--ec-primary)] bg-[var(--ec-primary)]/10" : ""
                }`}
              >
                {holiday?.isHoliday &&
                  holiday.hasDecoration &&
                  holiday.festivalTheme &&
                  holiday.festivalTheme !== "none" && (
                    <div
                      className="pointer-events-none absolute right-0.5 bottom-0.5 opacity-60 sm:opacity-85"
                      aria-hidden="true"
                    >
                      <FestivalArtwork theme={holiday.festivalTheme} variant="cell" />
                    </div>
                  )}

                <div className="relative z-10 flex items-center justify-between gap-1">
                  {isToday ? (
                    <span className="inline-flex items-center justify-center w-6 h-6 rounded-full bg-[var(--ec-primary)] text-white font-mono text-xs font-extrabold">
                      {d}
                    </span>
                  ) : (
                    <span
                      className="font-mono text-xs sm:ec-text-14 font-bold"
                      style={{
                        color:
                          avail.reasonType === "holiday" || avail.reasonType === "weekend"
                            ? "var(--ec-absent)"
                            : avail.reasonType === "after_last_working_day"
                              ? "var(--ec-muted)"
                              : "var(--ec-text)",
                      }}
                    >
                      {d}
                    </span>
                  )}

                  <div className="flex items-center gap-1">
                    {dayExams.length > 0 && (
                      <span
                        title={dayExams.map((e) => `${e.courseCode} Exam`).join(", ")}
                        className="h-2 w-2 rounded-full bg-[var(--ec-primary)]"
                      />
                    )}
                    {avail.isLocked && (
                      <Lock
                        className="h-3.5 w-3.5 text-[var(--ec-muted)]"
                        aria-label="Locked"
                      />
                    )}
                    {avail.partiallyLocked && (
                      <Lock
                        className="h-3 w-3 text-[var(--ec-exemption)]"
                        aria-label="Partially locked"
                      />
                    )}
                  </div>
                </div>

                {/* Cell status badge with explicit reason label */}
                <div className="relative z-10 mt-1 space-y-1">
                  {avail.reasonType === "weekend" ? (
                    <span className="hidden sm:inline-block text-[11px] font-mono text-[var(--ec-muted)]">
                      Weekend
                    </span>
                  ) : avail.reasonType === "holiday" ? (
                    <>
                      <span className="sm:hidden inline-block h-2 w-2 rounded-full bg-[var(--ec-absent)]" />
                      <div className="hidden sm:flex items-center gap-1 text-[11px] font-semibold text-[var(--ec-absent)] truncate">
                        <span>Holiday</span>
                        {holiday?.isTentative && (
                          <span className="rounded px-1 text-[9px] font-mono bg-[var(--ec-exemption)]/20 text-[var(--ec-exemption)]">
                            Tentative
                          </span>
                        )}
                      </div>
                      <div className="hidden sm:block text-[11px] text-[var(--ec-text)] truncate">
                        {holiday?.name}
                      </div>
                    </>
                  ) : avail.reasonType === "ca_exam" || avail.reasonType === "semester_exam" ? (
                    <>
                      <span className="sm:hidden inline-block h-2 w-2 rounded-full bg-[var(--ec-primary)]" />
                      <div className="hidden sm:inline-flex rounded-md border border-[var(--ec-primary)]/40 bg-[var(--ec-primary)]/15 px-1.5 py-0.5 text-[10px] font-mono font-bold text-[var(--ec-primary)]">
                        {avail.reasonType === "ca_exam" ? "CA TEST" : "SEM EXAM"}
                      </div>
                      <div className="hidden md:block text-[11px] font-mono text-[var(--ec-text)] truncate">
                        {dayExams.map((e) => e.courseCode).join(", ")}
                      </div>
                    </>
                  ) : avail.reasonType === "after_last_working_day" ? (
                    <span className="hidden sm:inline-block text-[10px] font-mono text-[var(--ec-muted)]">
                      After LWD
                    </span>
                  ) : dayPeriods.length > 0 ? (
                    <>
                      <div className="sm:hidden flex items-center gap-1">
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{
                            backgroundColor:
                              markedCount > 0
                                ? aCount > 0
                                  ? "var(--ec-absent)"
                                  : "var(--ec-present)"
                                : "var(--ec-border)",
                          }}
                        />
                        <span className="font-mono text-[10px] text-[var(--ec-muted)]">
                          {dayPeriods.length}p
                        </span>
                      </div>
                      <div className="hidden sm:flex flex-col gap-0.5">
                        {avail.isLocked ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-md border border-[var(--ec-border)] bg-[var(--ec-surface)]/80 px-1.5 py-0.5 text-[10px] font-mono text-[var(--ec-muted)]">
                            <Lock className="h-2.5 w-2.5" /> Locked
                          </span>
                        ) : avail.reasonType === "no_snapshot" ? (
                          <span className="inline-flex w-fit rounded-md border border-[var(--ec-border)] bg-[var(--ec-surface)]/60 px-1.5 py-0.5 text-[10px] font-mono text-[var(--ec-muted)]">
                            Disabled
                          </span>
                        ) : markedCount > 0 ? (
                          <span
                            className="inline-flex w-fit rounded-md border px-1.5 py-0.5 text-[10px] font-mono font-bold"
                            style={{
                              borderColor:
                                aCount > 0 ? "var(--ec-absent)" : "var(--ec-present)",
                              color: aCount > 0 ? "var(--ec-absent)" : "var(--ec-present)",
                            }}
                          >
                            {aCount > 0
                              ? `${aCount} absent`
                              : eCount > 0 && pCount === 0
                                ? "Exempted"
                                : "Present"}
                          </span>
                        ) : avail.partiallyLocked ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-md border border-[var(--ec-exemption)]/45 bg-[var(--ec-exemption)]/12 px-1.5 py-0.5 text-[10px] font-mono font-semibold text-[var(--ec-exemption)]">
                            Partial
                          </span>
                        ) : (
                          <span className="inline-flex w-fit rounded-md border border-[var(--ec-border)] bg-[var(--ec-surface)]/70 px-1.5 py-0.5 text-[10px] font-mono text-[var(--ec-muted)]">
                            Simulate
                          </span>
                        )}
                        <span className="text-[11px] font-mono text-[var(--ec-muted)]">
                          {dayPeriods.length} periods
                        </span>
                      </div>
                    </>
                  ) : null}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Attendance Date Popover */}
      <AnimatedDialog
        open={Boolean(selectedKey && selectedAvailability)}
        onClose={() => setSelectedKey(null)}
        ariaLabel={selectedKey ? `Day details for ${selectedKey}` : "Day details"}
        desktopVariant="popover"
        mobileSheet
        anchorRect={selectedAnchorRect}
        panelSizeHint={{ width: 512, height: 520 }}
        backdropClassName="bg-black/70"
        panelClassName="w-full sm:max-w-lg max-h-[88vh] overflow-y-auto custom-scrollbar rounded-t-3xl sm:rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] shadow-2xl"
      >
        {selectedKey && selectedAvailability && (
          <>
            <div
              data-sheet-drag-zone="true"
              className="sticky top-0 z-20 flex items-center justify-between gap-3 px-5 py-4 border-b border-[var(--ec-border)] bg-[var(--ec-surface)]/95 backdrop-blur-md"
            >
              <div>
                <h4 className="ec-text-20 font-bold text-[var(--ec-text)]">
                  {formatLongDate(selectedKey)}
                </h4>
                <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                  {formatPortalDateDDMMYYYY(selectedKey)} · {selectedAvailability.label}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedKey(null)}
                aria-label="Close"
                className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-2 text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="p-5 space-y-4 pb-[calc(env(safe-area-inset-bottom,0px)+20px)]">
              {selectedHoliday && <FestivalBanner entry={selectedHoliday} compact />}

              {/* Explicit non-working / locked notice */}
              {(!selectedAvailability.canSimulate || selectedAvailability.partiallyLocked) && (
                <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3.5 flex items-start gap-3">
                  {selectedAvailability.isLocked || selectedAvailability.partiallyLocked ? (
                    <Lock className="h-5 w-5 text-[var(--ec-muted)] shrink-0 mt-0.5" />
                  ) : (
                    <CalendarOff className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5" />
                  )}
                  <div className="ec-text-14 space-y-1">
                    <p className="font-bold text-[var(--ec-text)]">{selectedAvailability.label}</p>
                    <p className="text-[var(--ec-muted)]">
                      {selectedAvailability.isLocked
                        ? "All subjects scheduled on this day are locked through their portal \"To\" date (and anything earlier). Entries start the day after each subject's \"To\" date."
                        : selectedAvailability.partiallyLocked
                          ? "Some subjects on this day are still locked through their portal \"To\" date. Only unlocked subjects can be marked."
                          : selectedAvailability.reasonType === "no_snapshot"
                            ? "Attendance is Yet to be Published. Predictor is disabled."
                            : selectedAvailability.reasonType === "after_last_working_day"
                              ? `Regular classes end on ${formatPortalDateDDMMYYYY(effectiveLastWorkingDay)}.`
                              : "No attendance entry applies on this day."}
                    </p>
                  </div>
                </div>
              )}

              {/* Exams on this date */}
              {selectedExams.length > 0 && (
                <div className="space-y-2">
                  <h5 className="ec-text-12 font-mono font-bold uppercase tracking-widest text-[var(--ec-muted)]">
                    Scheduled Examinations
                  </h5>
                  {selectedExams.map((exam) => (
                    <div
                      key={exam.id}
                      className="rounded-2xl border border-[var(--ec-primary)]/40 bg-[var(--ec-primary)]/10 px-3.5 py-2.5 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <CourseBadge code={exam.courseCode} size="xs" />
                          <span className="ec-text-12 font-bold text-[var(--ec-primary)]">
                            {exam.category === "ca2" ? exam.testLabel || "CA Test" : "Semester Exam"}
                          </span>
                        </div>
                        <p className="ec-text-14 font-semibold text-[var(--ec-text)] truncate mt-1">
                          {exam.courseName}
                        </p>
                      </div>
                      <span className="font-mono ec-text-12 text-[var(--ec-text)] shrink-0">
                        {exam.displayTime}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {/* Whole-day controls — acts ONLY on unlocked trackable periods */}
              {selectedAvailability.canSimulate && selectedUnlockedTrackable.length > 0 && (
                <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="ec-text-14 font-semibold text-[var(--ec-text)]">
                      {selectedAvailability.partiallyLocked
                        ? `Mark open periods (${selectedUnlockedTrackable.length} of ${selectedTrackable.length})`
                        : `Mark whole day (${selectedUnlockedTrackable.length} periods)`}
                    </span>
                    {selectedDayHasSimMarks && (
                      <button
                        type="button"
                        onClick={() => clearDayMarks(selectedKey)}
                        className="inline-flex items-center gap-1 ec-text-12 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
                      >
                        <Eraser className="h-3.5 w-3.5" />
                        Clear day
                      </button>
                    )}
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {(["present", "exemption", "absent"] as AttendanceStatus[]).map((st) => (
                      <button
                        key={st}
                        type="button"
                        onClick={() =>
                          setMultipleMarks(
                            selectedKey,
                            selectedUnlockedTrackable.map((p) => ({
                              period: p.period,
                              courseCode: p.courseCode,
                            })),
                            st
                          )
                        }
                        className="flex items-center justify-center gap-1.5 rounded-xl border py-2 ec-text-14 font-semibold cursor-pointer transition hover:brightness-110"
                        style={{
                          borderColor: `color-mix(in srgb, ${STATUS_META[st].colorVar} 45%, transparent)`,
                          backgroundColor: `color-mix(in srgb, ${STATUS_META[st].colorVar} 14%, transparent)`,
                          color: STATUS_META[st].colorVar,
                        }}
                      >
                        {st === "present" ? (
                          <Check className="h-4 w-4" />
                        ) : st === "exemption" ? (
                          <Clock className="h-4 w-4" />
                        ) : (
                          <X className="h-4 w-4" />
                        )}
                        {STATUS_META[st].label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Period Blocks with Per-Subject Lock */}
              {selectedBlocks.length > 0 && (
                <div className="space-y-2.5">
                  <h5 className="ec-text-12 font-mono font-bold uppercase tracking-widest text-[var(--ec-muted)]">
                    Scheduled Periods ({selectedAllPeriods.length})
                  </h5>
                  {selectedBlocks.map((block) => {
                    const code = block.courseCode!;
                    const normCode = code.trim().toUpperCase();
                    const course = timetableData.courses[code];
                    const color = getCourseColor(code);
                    const blockPeriods = Array.from(
                      { length: block.span },
                      (_, i) => block.startPeriod + i
                    );
                    const isTrackable = course?.tracksAttendance ?? true;
                    const lockInfo = selectedCourseLocks?.byCourseCode[normCode];
                    const isBlockLocked = Boolean(lockInfo?.isLocked);
                    const statuses = blockPeriods.map((p) => markMap.get(`${selectedKey}|${p}`));
                    const uniformStatus = statuses.every(
                      (s) => s !== undefined && s === statuses[0]
                    )
                      ? statuses[0]
                      : undefined;

                    return (
                      <div
                        key={`${block.startPeriod}-${code}`}
                        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3.5 space-y-2.5"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex items-start gap-2.5 min-w-0">
                            <span
                              className="w-1 self-stretch rounded-full shrink-0"
                              style={{ backgroundColor: color.hex }}
                            />
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <CourseBadge code={code} size="xs" showDot={false} />
                                <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                                  {block.span > 1
                                    ? `P${block.startPeriod}–P${block.endPeriod} (${block.span}p)`
                                    : `P${block.startPeriod}`}
                                </span>
                              </div>
                              <p className="ec-text-14 font-semibold text-[var(--ec-text)] mt-1">
                                {course?.name ?? code}
                              </p>
                              <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                                {block.startTime} – {block.endTime}
                              </p>
                            </div>
                          </div>

                          {isBlockLocked ? (
                            <div className="text-right shrink-0 space-y-0.5">
                              <span className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2 py-1 ec-text-12 font-mono text-[var(--ec-muted)]">
                                <Lock className="h-3 w-3" />
                                Locked
                              </span>
                              {lockInfo?.entriesStartDate && (
                                <div className="text-[10px] font-mono text-[var(--ec-muted)]">
                                  Opens {formatPortalDateDDMMYYYY(lockInfo.entriesStartDate)}
                                </div>
                              )}
                            </div>
                          ) : (
                            selectedAvailability.canSimulate &&
                            isTrackable && (
                              <div className="flex items-center gap-1 shrink-0">
                                {(["present", "exemption", "absent"] as AttendanceStatus[]).map(
                                  (st) => {
                                    const active = uniformStatus === st;
                                    return (
                                      <button
                                        key={st}
                                        type="button"
                                        onClick={() => {
                                          if (block.span === 1) {
                                            setPeriodMark(selectedKey, block.startPeriod, code, st);
                                          } else if (active) {
                                            clearMultipleMarks(selectedKey, blockPeriods);
                                          } else {
                                            setMultipleMarks(
                                              selectedKey,
                                              blockPeriods.map((p) => ({
                                                period: p,
                                                courseCode: code,
                                              })),
                                              st
                                            );
                                          }
                                        }}
                                        aria-label={`Mark ${code} ${STATUS_META[st].label}`}
                                        aria-pressed={active}
                                        className="h-8 w-8 rounded-lg border font-mono ec-text-12 font-bold cursor-pointer transition"
                                        style={
                                          active
                                            ? {
                                                borderColor: STATUS_META[st].colorVar,
                                                backgroundColor: `color-mix(in srgb, ${STATUS_META[st].colorVar} 18%, transparent)`,
                                                color: STATUS_META[st].colorVar,
                                              }
                                            : {
                                                borderColor: "var(--ec-border)",
                                                backgroundColor: "var(--ec-surface)",
                                                color: "var(--ec-muted)",
                                              }
                                        }
                                      >
                                        {STATUS_META[st].short}
                                      </button>
                                    );
                                  }
                                )}
                                {statuses.some(Boolean) && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      block.span === 1
                                        ? clearPeriodMark(selectedKey, block.startPeriod)
                                        : clearMultipleMarks(selectedKey, blockPeriods)
                                    }
                                    aria-label={`Clear ${code}`}
                                    className="p-1.5 rounded-lg border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
                                  >
                                    <Eraser className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </div>
                            )
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Per-Subject Impact Footer (no total/overall %) */}
              {selectedAvailability.canSimulate && selectedDayCoursesSummary.length > 0 && (
                <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-bg)]/60 px-4 py-3 flex flex-wrap items-center justify-between gap-3 ec-text-12">
                  <div className="flex flex-wrap items-center gap-2">
                    {selectedDayCoursesSummary.map((c) => (
                      <span
                        key={c.courseCode}
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2 py-1 font-mono"
                      >
                        <span className="text-[var(--ec-muted)]">{c.courseCode}:</span>
                        <strong
                          style={{
                            color: c.meetsMinimum ? "var(--ec-present)" : "var(--ec-absent)",
                          }}
                        >
                          {formatPortalPercent(c.percentage)}
                        </strong>
                      </span>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedKey(null)}
                    className="rounded-xl bg-[var(--ec-primary)] px-4 py-1.5 ec-text-14 font-bold text-white cursor-pointer"
                  >
                    Done
                  </button>
                </div>
              )}
            </div>
          </>
        )}
      </AnimatedDialog>
    </div>
  );
}

function LegendDot({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: color }} />
      <span>{label}</span>
    </span>
  );
}
