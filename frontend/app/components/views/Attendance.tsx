"use client";

import { useMemo, useState } from "react";
import {
  AlertTriangle,
  CalendarCheck,
  CheckCircle2,
  Clock3,
  Lock,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import {
  calculateCourseWhatIf,
  calculateProjectedAttendance,
  formatPortalPercent,
} from "~/lib/attendance";
import { computeBunkCalculator, formatBunkAllowanceLabel } from "~/lib/bunk";
import { formatPortalDateDDMMYYYY } from "~/lib/date";
import { formatAttendanceUpToLabel } from "~/lib/sync-status";
import {
  getAcademicSchedule,
  getAttendance,
  getExams,
  getTimetable,
} from "~/services";
import CountUp from "@/components/reactbits/CountUp";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useAttendanceSimulation } from "@/hooks/useAttendanceSimulation";

export default function AttendanceView() {
  const { dataVersion } = useAuth();
  const { prefs, effectiveAnimation, updatePrefs } = usePreferences();

  const attendanceReq = useAsyncData(() => getAttendance(), [dataVersion]);
  const timetableReq = useAsyncData(() => getTimetable(), [dataVersion]);
  const scheduleReq = useAsyncData(() => getAcademicSchedule(), [dataVersion]);
  const examsReq = useAsyncData(() => getExams(), [dataVersion]);
  const { marks } = useAttendanceSimulation();

  // Per-course What-If slider offsets (-8 = skip next 8, +12 = attend next 12)
  const [whatIfOffsets, setWhatIfOffsets] = useState<Record<string, number>>({});

  const minTarget = prefs.minAttendancePercent;
  const includeExemptions = prefs.includeExemptions;

  const hasAttendanceSnapshot = Boolean(
    attendanceReq.status === "ready" &&
      attendanceReq.data &&
      attendanceReq.data.courses.some((c) => c.total > 0)
  );

  const summary = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceSnapshot) return null;
    return calculateProjectedAttendance(attendanceReq.data, marks, {
      minPercent: minTarget,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [attendanceReq.data, hasAttendanceSnapshot, marks, minTarget, includeExemptions]);

  const bunkCalc = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceSnapshot) return null;
    return computeBunkCalculator({
      attendance: attendanceReq.data,
      timetable: timetableReq.data,
      holidays: scheduleReq.data?.holidays ?? [],
      exams: examsReq.data ?? [],
      portalLastWorkingDay: scheduleReq.data?.portalLastWorkingDay ?? null,
      adminLastWorkingDay:
        scheduleReq.data?.adminLastWorkingDay ?? (prefs.lastWorkingDayOverride || null),
      targetPercent: 75,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [
    attendanceReq.data,
    hasAttendanceSnapshot,
    timetableReq.data,
    scheduleReq.data,
    examsReq.data,
    prefs.lastWorkingDayOverride,
    includeExemptions,
  ]);

  const subjectCounts = useMemo(() => {
    if (!summary) {
      return { total: 0, onTrack: 0, belowTarget: 0, unrecoverable: 0 };
    }
    let onTrack = 0;
    let belowTarget = 0;
    let unrecoverable = 0;
    for (const c of summary.courses) {
      const bunk = bunkCalc?.byCourseCode[c.courseCode.trim().toUpperCase()];
      if (bunk?.status === "cannot_reach") {
        unrecoverable++;
        belowTarget++;
      } else if (!c.meetsMinimum) {
        belowTarget++;
      } else {
        onTrack++;
      }
    }
    return {
      total: summary.courses.length,
      onTrack,
      belowTarget,
      unrecoverable,
    };
  }, [summary, bunkCalc]);

  const atRiskCourses = useMemo(
    () => (summary ? summary.courses.filter((c) => !c.meetsMinimum) : []),
    [summary]
  );

  const hasAnyWhatIf = Object.values(whatIfOffsets).some((v) => v !== 0);

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2 ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            <span>
              Study · Per-Subject Target ≥ {minTarget}%
              {hasAttendanceSnapshot && attendanceReq.data?.lastSyncedDate
                ? ` · ${formatAttendanceUpToLabel(attendanceReq.data.lastSyncedDate)}`
                : ""}
            </span>
            {hasAttendanceSnapshot && bunkCalc && (
              <span className="normal-case tracking-normal rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--ec-muted)]">
                Last Working Day:{" "}
                <strong className="text-[var(--ec-text)]">
                  {bunkCalc.lastWorkingDay
                    ? `${formatPortalDateDDMMYYYY(bunkCalc.lastWorkingDay)} (${bunkCalc.lastWorkingDaySource === "portal" ? "Portal" : "Admin"})`
                    : "Yet to be Published"}
                </strong>
              </span>
            )}
          </div>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <CalendarCheck className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Attendance
          </h1>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 self-start sm:self-auto">
          {/* Exemption Toggle */}
          <button
            type="button"
            role="switch"
            aria-checked={includeExemptions}
            onClick={() => updatePrefs({ includeExemptions: !includeExemptions })}
            className={`inline-flex items-center gap-2.5 rounded-2xl border px-3.5 py-2 ec-text-12 font-semibold transition cursor-pointer ${
              includeExemptions
                ? "border-[var(--ec-exemption)]/60 bg-[var(--ec-exemption)]/12 text-[var(--ec-text)]"
                : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
            }`}
          >
            <span
              className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors ${
                includeExemptions ? "bg-[var(--ec-exemption)]" : "bg-[var(--ec-border)]"
              }`}
              aria-hidden="true"
            >
              <span
                className={`inline-block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                  includeExemptions ? "translate-x-4.5" : "translate-x-1"
                }`}
              />
            </span>
            <span>Include Exemptions</span>
          </button>

          {hasAnyWhatIf && (
            <button
              type="button"
              onClick={() => setWhatIfOffsets({})}
              className="inline-flex items-center gap-1.5 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] cursor-pointer"
            >
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
              Reset What-If
            </button>
          )}
        </div>
      </header>

      {attendanceReq.loading ? (
        <LoadingState label="Loading per-subject attendance..." rows={5} />
      ) : attendanceReq.error ? (
        <ErrorState
          title="Attendance unavailable"
          message={attendanceReq.error}
          onRetry={attendanceReq.retry}
        />
      ) : !hasAttendanceSnapshot || !summary ? (
        <NotPublishedState
          title="Yet to be Published"
          description="Predictor is disabled until attendance is published."
        />
      ) : (
        <>
          {attendanceReq.data?.portalUpdating && (
            <div
              role="status"
              data-testid="attendance-stale-notice"
              className="rounded-2xl border px-4 py-3 flex items-start gap-2.5 ec-text-14"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
              }}
            >
              <Clock3
                className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5"
                aria-hidden="true"
              />
              <div className="space-y-0.5">
                <p className="font-semibold text-[var(--ec-text)]">
                  {formatAttendanceUpToLabel(attendanceReq.data.lastSyncedDate)}
                </p>
                <p className="ec-text-12 text-[var(--ec-muted)]">
                  Showing your saved attendance data because the latest sync could not refresh
                  attendance from the portal.
                </p>
              </div>
            </div>
          )}

          {/* Per-Subject Standing Overview (no total/overall percentage) + Shortage Monitor */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            <div className="lg:col-span-6 ec-card rounded-3xl p-5 sm:p-6 flex flex-col justify-between gap-4">
              <div className="space-y-1">
                <h2 className="ec-text-20 font-bold text-[var(--ec-text)]">
                  Subject Standing
                </h2>
                <p className="ec-text-12 text-[var(--ec-muted)]">
                  Attendance is tracked individually per subject. Portal percentages are shown as
                  given; bunks are computed from raw hours{" "}
                  {includeExemptions
                    ? "(Present + Exemp hr)."
                    : "(regular Present hr only)."}
                </p>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <StatBox
                  label="Subjects"
                  value={subjectCounts.total}
                  animate={effectiveAnimation !== "off"}
                />
                <StatBox
                  label={`On Track (≥${minTarget}%)`}
                  value={subjectCounts.onTrack}
                  color="var(--ec-present)"
                  animate={effectiveAnimation !== "off"}
                />
                <StatBox
                  label={`Below ${minTarget}%`}
                  value={subjectCounts.belowTarget}
                  color={subjectCounts.belowTarget > 0 ? "var(--ec-exemption)" : "var(--ec-muted)"}
                  animate={effectiveAnimation !== "off"}
                />
                <StatBox
                  label="No Recovery"
                  value={subjectCounts.unrecoverable}
                  color={subjectCounts.unrecoverable > 0 ? "var(--ec-absent)" : "var(--ec-muted)"}
                  animate={effectiveAnimation !== "off"}
                />
              </div>

              {summary.appliedSimulatedMarksCount > 0 && (
                <div className="ec-text-12 font-mono text-[var(--ec-accent)]">
                  Showing projection with {summary.appliedSimulatedMarksCount} simulated calendar
                  mark{summary.appliedSimulatedMarksCount === 1 ? "" : "s"} (entries strictly after
                  each subject&apos;s &ldquo;To&rdquo; date).
                </div>
              )}
            </div>

            {/* Warnings Card */}
            <div className="lg:col-span-6 ec-card rounded-3xl p-5 sm:p-6 flex flex-col justify-between gap-3">
              <div className="flex items-center justify-between">
                <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
                  <ShieldAlert
                    className="h-5 w-5"
                    style={{
                      color: atRiskCourses.length > 0 ? "var(--ec-absent)" : "var(--ec-present)",
                    }}
                    aria-hidden="true"
                  />
                  Shortage Monitor (&lt;{minTarget}%)
                </h2>
                <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                  {atRiskCourses.length} subject{atRiskCourses.length === 1 ? "" : "s"}
                </span>
              </div>

              {atRiskCourses.length === 0 ? (
                <div
                  className="rounded-2xl border p-4 ec-text-14 text-[var(--ec-present)] flex items-center gap-2.5"
                  style={{
                    borderColor: "color-mix(in srgb, var(--ec-present) 40%, transparent)",
                    backgroundColor: "color-mix(in srgb, var(--ec-present) 10%, transparent)",
                  }}
                >
                  <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" />
                  Every subject is at or above your {minTarget}% target.
                </div>
              ) : (
                <ul className="space-y-2 max-h-48 overflow-y-auto custom-scrollbar pr-1">
                  {atRiskCourses.map((c) => {
                    const bunk = bunkCalc?.byCourseCode[c.courseCode.trim().toUpperCase()];
                    const noRecovery = bunk?.status === "cannot_reach";
                    return (
                      <li
                        key={c.courseCode}
                        className="rounded-2xl border px-3.5 py-2.5 flex items-center justify-between gap-3"
                        style={{
                          borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
                          backgroundColor: "color-mix(in srgb, var(--ec-absent) 10%, transparent)",
                        }}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <CourseBadge code={c.courseCode} size="xs" />
                            <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                              {c.attended}/{c.total} hr
                            </span>
                          </div>
                          <p className="ec-text-14 font-semibold text-[var(--ec-text)] truncate mt-0.5">
                            {c.courseName}
                          </p>
                        </div>
                        <div className="text-right shrink-0 font-mono">
                          <div className="ec-text-14 font-bold text-[var(--ec-absent)]">
                            {formatPortalPercent(c.percentage)}
                          </div>
                          {noRecovery ? (
                            <div className="ec-text-12 font-semibold text-[var(--ec-absent)]">
                              No recovery (max {formatPortalPercent(bunk?.bestPossiblePercentage)})
                            </div>
                          ) : (
                            <div className="ec-text-12 text-[var(--ec-muted)]">
                              Attend next {c.classesNeeded}
                            </div>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </div>

          {/* Course Attendance Table — All 10 Portal Columns + Bunk Calculator + What-If */}
          <section aria-labelledby="attendance-table-heading" className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 id="attendance-table-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
                Subject-Wise Attendance &amp; Bunk Calculator ({summary.courses.length})
              </h2>
              <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                75% target · raw hours · excludes weekends, holidays &amp; exam days
              </span>
            </div>

            <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-lg">
              <div className="overflow-x-auto max-h-[72vh] custom-scrollbar">
                <table className="w-full border-collapse min-w-[1440px] ec-text-14">
                  <thead className="sticky top-0 z-20 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                    <tr className="font-mono ec-text-12 text-[var(--ec-muted)]">
                      <th className="sticky left-0 z-30 bg-[var(--ec-surface-elevated)] py-3.5 px-4 text-left font-bold text-[var(--ec-text)] border-r border-[var(--ec-border)] min-w-[205px]">
                        Course
                      </th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">Total hr</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">Exemp hr</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">Absent</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">Present</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">% Attendance</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">% Exemp</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">% Exemp - MED</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">From</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">To (Locked)</th>
                      <th className="py-3.5 px-2.5 text-center whitespace-nowrap">Classes Left</th>
                      <th className="py-3.5 px-3 text-left whitespace-nowrap min-w-[215px]">
                        Bunks Possible (75%)
                      </th>
                      <th className="py-3.5 px-4 text-left min-w-[195px]">What-If Predictor</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.courses.map((course) => {
                      const delta = whatIfOffsets[course.courseCode] ?? 0;
                      const whatIf =
                        delta !== 0 ? calculateCourseWhatIf(course, delta, minTarget) : null;
                      const bunk = bunkCalc?.byCourseCode[course.courseCode.trim().toUpperCase()];
                      const hasSim = course.simulatedDelta.total > 0;

                      const shownActivePct = whatIf ? whatIf.percentage : course.percentage;
                      const shownMeets = whatIf ? whatIf.meetsMinimum : course.meetsMinimum;

                      return (
                        <tr
                          key={course.courseCode}
                          className="ec-row-hover border-b last:border-b-0 border-[var(--ec-border)]/80"
                        >
                          <td className="sticky left-0 z-10 bg-[var(--ec-surface)] py-3.5 px-4 border-r border-[var(--ec-border)]/80">
                            <div className="flex flex-col gap-1">
                              <div className="flex items-center gap-1.5">
                                <CourseBadge code={course.courseCode} size="xs" />
                                {hasSim && (
                                  <span className="rounded-full border border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/12 px-1.5 py-0.2 text-[10px] font-mono font-bold text-[var(--ec-accent)]">
                                    Sim
                                  </span>
                                )}
                              </div>
                              <span className="ec-text-14 font-semibold text-[var(--ec-text)] leading-snug">
                                {course.courseName}
                              </span>
                            </div>
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono text-[var(--ec-text)]">
                            {whatIf ? whatIf.total : course.total}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono text-[var(--ec-exemption)]">
                            {course.exempted}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono text-[var(--ec-absent)]">
                            {course.absent}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono font-semibold text-[var(--ec-present)]">
                            {course.present}
                          </td>
                          <td
                            className="py-3.5 px-2.5 text-center font-mono font-bold"
                            style={{
                              color:
                                !includeExemptions && !shownMeets
                                  ? "var(--ec-absent)"
                                  : course.present * 100 < minTarget * course.total
                                    ? "var(--ec-absent)"
                                    : "var(--ec-text)",
                            }}
                          >
                            {whatIf && !includeExemptions ? (
                              <>
                                {formatPortalPercent(whatIf.percentage)}
                                <span className="block text-[10px] text-[var(--ec-accent)]">
                                  (what-if)
                                </span>
                              </>
                            ) : (
                              formatPortalPercent(course.regularPercentage)
                            )}
                          </td>
                          <td
                            className="py-3.5 px-2.5 text-center font-mono font-bold"
                            style={{
                              color:
                                includeExemptions && !shownMeets
                                  ? "var(--ec-absent)"
                                  : includeExemptions && shownActivePct < minTarget + 10
                                    ? "var(--ec-exemption)"
                                    : "var(--ec-present)",
                            }}
                          >
                            {whatIf && includeExemptions ? (
                              <>
                                {formatPortalPercent(whatIf.percentage)}
                                <span className="block text-[10px] text-[var(--ec-accent)]">
                                  (what-if)
                                </span>
                              </>
                            ) : (
                              formatPortalPercent(course.exemptionPercentage)
                            )}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono font-semibold text-[var(--ec-muted)]">
                            {formatPortalPercent(course.medicalExemptionPercentage)}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono ec-text-12 text-[var(--ec-muted)] whitespace-nowrap">
                            {formatPortalDateDDMMYYYY(course.attendanceFrom)}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono ec-text-12 whitespace-nowrap">
                            <div className="inline-flex items-center gap-1 text-[var(--ec-text)]">
                              <Lock className="h-3 w-3 text-[var(--ec-muted)]" aria-hidden="true" />
                              <span>{formatPortalDateDDMMYYYY(course.attendanceTo)}</span>
                            </div>
                            {course.entriesStartDate && (
                              <div className="text-[10px] text-[var(--ec-muted)]">
                                Opens {formatPortalDateDDMMYYYY(course.entriesStartDate)}
                              </div>
                            )}
                          </td>
                          <td className="py-3.5 px-2.5 text-center font-mono whitespace-nowrap">
                            {bunk && bunk.classesLeft !== null ? (
                              <span className="font-bold text-[var(--ec-text)]">
                                {bunk.classesLeft}
                              </span>
                            ) : (
                              <span className="ec-text-12 text-[var(--ec-muted)]">
                                Yet to be Published
                              </span>
                            )}
                          </td>
                          <td className="py-3.5 px-3 whitespace-nowrap">
                            {!bunk || bunk.status === "yet_to_be_published" ? (
                              <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
                                Yet to be Published
                              </span>
                            ) : bunk.status === "cannot_reach" ? (
                              <div className="space-y-0.5">
                                <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--ec-absent)]">
                                  <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                                  {bunk.message || "Below 75% — no recovery possible"}
                                </span>
                                <div className="ec-text-12 font-mono text-[var(--ec-muted)]">
                                  Max possible: {formatPortalPercent(bunk.bestPossiblePercentage)}
                                </div>
                              </div>
                            ) : (
                              <div className="space-y-0.5">
                                <span
                                  className="inline-flex items-center gap-1.5 font-semibold"
                                  style={{
                                    color:
                                      bunk.belowTarget
                                        ? "var(--ec-exemption)"
                                        : "var(--ec-present)",
                                  }}
                                >
                                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                                  <strong className="font-mono">
                                    {formatBunkAllowanceLabel(bunk, includeExemptions)}
                                  </strong>
                                </span>
                                {bunk.belowTarget && bunk.classesNeeded !== null && bunk.classesNeeded > 0 && (
                                  <div className="text-[11px] font-mono text-[var(--ec-muted)]">
                                    Currently &lt;75% · attend next {bunk.classesNeeded}
                                  </div>
                                )}
                              </div>
                            )}
                          </td>
                          <td className="py-3.5 px-4">
                            <div className="space-y-1">
                              <div className="flex items-center justify-between ec-text-12 font-mono">
                                <span
                                  className={
                                    delta > 0
                                      ? "text-[var(--ec-present)] font-bold"
                                      : delta < 0
                                        ? "text-[var(--ec-absent)] font-bold"
                                        : "text-[var(--ec-muted)]"
                                  }
                                >
                                  {delta > 0
                                    ? `+${delta} attend`
                                    : delta < 0
                                      ? `${delta} miss`
                                      : "After To date"}
                                </span>
                                {delta !== 0 && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setWhatIfOffsets((prev) => ({
                                        ...prev,
                                        [course.courseCode]: 0,
                                      }))
                                    }
                                    className="text-[var(--ec-primary)] hover:underline cursor-pointer"
                                  >
                                    reset
                                  </button>
                                )}
                              </div>
                              <input
                                type="range"
                                min={-8}
                                max={12}
                                step={1}
                                value={delta}
                                aria-label={`What-if classes slider for ${course.courseName}`}
                                onChange={(e) =>
                                  setWhatIfOffsets((prev) => ({
                                    ...prev,
                                    [course.courseCode]: Number(e.target.value),
                                  }))
                                }
                                className="w-full accent-[var(--ec-primary)] cursor-pointer"
                              />
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function StatBox({
  label,
  value,
  color,
  animate,
}: {
  label: string;
  value: number;
  color?: string;
  animate: boolean;
}) {
  return (
    <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5">
      <div className="text-[11px] text-[var(--ec-muted)]">{label}</div>
      <div className="font-mono ec-text-20 font-bold" style={{ color: color ?? "var(--ec-text)" }}>
        {animate ? <CountUp to={value} duration={0.7} /> : value}
      </div>
    </div>
  );
}
