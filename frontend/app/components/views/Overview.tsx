"use client";

import { useEffect, useMemo, useState } from "react";
import { motion } from "motion/react";
import {
  ArrowRight,
  Building2,
  Calendar,
  CalendarCheck2,
  CalendarClock,
  CalendarDays,
  CheckCircle2,
  Clock,
  ExternalLink,
  Layers,
  MapPin,
  PartyPopper,
  Ticket,
} from "lucide-react";
import { getCourseColor } from "~/config/academic";
import {
  calculateProjectedAttendance,
  formatPortalPercent,
  getOfficialAttendanceSummary,
} from "~/lib/attendance";
import { computeBunkCalculator, formatBunkAllowanceLabel } from "~/lib/bunk";
import {
  diffDays,
  formatDateKey,
  formatFriendlyDate,
  formatMinutesCountdown,
  formatPortalDateDDMMYYYY,
  getNow,
} from "~/lib/date";
import { getOverviewUpcomingExams } from "~/lib/exams";
import { formatAttendanceUpToLabel } from "~/lib/sync-status";
import { getUpcomingClasses } from "~/lib/timetable";
import {
  getAcademicSchedule,
  getAttendance,
  getExams,
  getProfile,
  getSeating,
  getStudentEvents,
  getTimetable,
} from "~/services";
import type { TabType } from "~/types";
import CountUp from "@/components/reactbits/CountUp";
import GradientText from "@/components/reactbits/GradientText";
import SpotlightCard from "@/components/reactbits/SpotlightCard";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { EmptyState, ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { FestivalArtwork, getFestivalStyle } from "@/components/ui/FestivalEffects";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useAttendanceSimulation } from "@/hooks/useAttendanceSimulation";

interface OverviewProps {
  onNavigate: (tab: TabType) => void;
}

export default function OverviewView({ onNavigate }: OverviewProps) {
  const { session, dataVersion } = useAuth();
  const { prefs, tokens, effectiveAnimation, updatePrefs } = usePreferences();

  const profileReq = useAsyncData(() => getProfile(), [dataVersion]);
  const attendanceReq = useAsyncData(() => getAttendance(), [dataVersion]);
  const timetableReq = useAsyncData(() => getTimetable(), [dataVersion]);
  const scheduleReq = useAsyncData(() => getAcademicSchedule(), [dataVersion]);
  const examsReq = useAsyncData(() => getExams(), [dataVersion]);
  const seatingReq = useAsyncData(() => getSeating(), [dataVersion]);
  const eventsReq = useAsyncData(() => getStudentEvents(), [dataVersion]);

  const holidays = useMemo(() => scheduleReq.data?.holidays ?? [], [scheduleReq.data]);

  const { marks: simMarks } = useAttendanceSimulation();

  const [now, setNow] = useState<Date>(() => getNow());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(getNow()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const todayKey = useMemo(() => formatDateKey(now), [now]);
  const minTarget = prefs.minAttendancePercent;
  const includeExemptions = prefs.includeExemptions;

  const hasAttendanceCourses = Boolean(
    attendanceReq.status === "ready" &&
      attendanceReq.data &&
      attendanceReq.data.courses.some((c) => c.total > 0)
  );
  const officialSummary = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceCourses) return null;
    return getOfficialAttendanceSummary(attendanceReq.data, {
      minPercent: minTarget,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [attendanceReq.data, hasAttendanceCourses, minTarget, includeExemptions]);

  const projectedSummary = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceCourses) return null;
    return calculateProjectedAttendance(attendanceReq.data, simMarks, {
      minPercent: minTarget,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [attendanceReq.data, hasAttendanceCourses, simMarks, minTarget, includeExemptions]);

  const activeSummary = projectedSummary ?? officialSummary;
  const hasActiveSim = (projectedSummary?.appliedSimulatedMarksCount ?? 0) > 0;

  const bunkCalc = useMemo(() => {
    if (!attendanceReq.data || !hasAttendanceCourses) return null;
    return computeBunkCalculator({
      attendance: attendanceReq.data,
      timetable: timetableReq.data,
      holidays,
      exams: examsReq.data ?? [],
      portalLastWorkingDay: scheduleReq.data?.portalLastWorkingDay ?? null,
      adminLastWorkingDay:
        scheduleReq.data?.adminLastWorkingDay ?? (prefs.lastWorkingDayOverride || null),
      targetPercent: 75,
      exemptionCountsAsAttended: includeExemptions,
    });
  }, [
    attendanceReq.data,
    hasAttendanceCourses,
    timetableReq.data,
    holidays,
    examsReq.data,
    scheduleReq.data,
    prefs.lastWorkingDayOverride,
    includeExemptions,
  ]);

  const upcomingClasses = useMemo(() => {
    if (!timetableReq.data || timetableReq.data.schedule.length === 0) return null;
    return getUpcomingClasses(timetableReq.data, holidays, now);
  }, [timetableReq.data, holidays, now]);

  const upcomingHolidays = useMemo(() => {
    return holidays
      .filter((h) => h.date >= todayKey)
      .slice()
      .sort((a, b) => a.date.localeCompare(b.date))
      .slice(0, 5);
  }, [holidays, todayKey]);

  const upcomingEvents = useMemo(() => {
    if (!eventsReq.data) return [];
    return eventsReq.data
      .filter((ev) => ev.eventDate >= todayKey)
      .slice()
      .sort((a, b) => a.eventDate.localeCompare(b.eventDate) || a.eventTime.localeCompare(b.eventTime))
      .slice(0, 4);
  }, [eventsReq.data, todayKey]);

  const overviewExams = useMemo(
    () => getOverviewUpcomingExams(examsReq.data ?? [], seatingReq.data ?? [], now),
    [examsReq.data, seatingReq.data, now]
  );

  const coursesAtRisk = useMemo(
    () => (activeSummary ? activeSummary.courses.filter((c) => !c.meetsMinimum).length : 0),
    [activeSummary]
  );
  const coursesUnrecoverable = useMemo(
    () =>
      activeSummary
        ? activeSummary.courses.filter(
            (c) => bunkCalc?.byCourseCode[c.courseCode.trim().toUpperCase()]?.status === "cannot_reach"
          ).length
        : 0,
    [activeSummary, bunkCalc]
  );

  const studentName = profileReq.data?.name || session?.name || "Student";
  const rollNumber = profileReq.data?.rollNumber || session?.rollNumber || "";
  const programme = profileReq.data?.programme || session?.programme || "";
  const semesterLabel = profileReq.data?.semesterLabel || "Current Semester";

  const animCard = (delay: number) =>
    effectiveAnimation === "off"
      ? {}
      : {
          initial: { opacity: 0, y: 12 },
          animate: { opacity: 1, y: 0 },
          transition: { duration: effectiveAnimation === "reduced" ? 0.14 : 0.3, delay },
        };

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Page Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2 ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            <span>{semesterLabel}</span>
            <span aria-hidden="true">·</span>
            <span>{formatFriendlyDate(todayKey)}</span>
            {profileReq.data?.batch && (
              <>
                <span aria-hidden="true">·</span>
                <span>Batch {profileReq.data.batch}</span>
              </>
            )}
          </div>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)]">
            Welcome back,{" "}
            <GradientText colors={[tokens.primary, tokens.accent, tokens.primary]} animationSpeed={7}>
              {studentName}
            </GradientText>
          </h1>
          <p className="ec-text-14 text-[var(--ec-muted)] mt-1">
            Roll No. <span className="font-mono text-[var(--ec-text)]">{rollNumber}</span>
            {programme ? (
              <>
                <span className="mx-2 text-[var(--ec-border)]" aria-hidden="true">|</span>
                {programme}
              </>
            ) : null}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onNavigate("timetable-calendar")}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] hover:text-[var(--ec-primary)] transition cursor-pointer"
          >
            <Calendar className="h-4 w-4 text-[var(--ec-primary)]" aria-hidden="true" />
            Attendance Simulator
          </button>
          <button
            type="button"
            onClick={() => onNavigate("internal-marks")}
            className="inline-flex items-center gap-1.5 rounded-xl border px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-primary)] transition cursor-pointer hover:brightness-110"
            style={{
              borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
              backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)",
            }}
          >
            Internal Marks
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </header>

      {/* Top Row: Attendance Standing + Upcoming Classes / Holidays */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
        {/* Attendance Summary */}
        <motion.section
          {...animCard(0.03)}
          aria-labelledby="overview-attendance-heading"
          className="xl:col-span-7 ec-card rounded-3xl p-5 sm:p-6 flex flex-col gap-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2
                id="overview-attendance-heading"
                className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
              >
                <CalendarCheck2 className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
                Attendance by Subject
              </h2>
              {hasAttendanceCourses &&
                (attendanceReq.data?.lastSyncedDate || attendanceReq.data?.portalUpdating) && (
                  <div className="flex flex-wrap items-center gap-2 mt-0.5">
                    {attendanceReq.data?.lastSyncedDate && (
                      <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                        {formatAttendanceUpToLabel(attendanceReq.data.lastSyncedDate)}
                        {bunkCalc && (
                          <>
                            {" · "}Last working day:{" "}
                            {bunkCalc.lastWorkingDay
                              ? formatPortalDateDDMMYYYY(bunkCalc.lastWorkingDay)
                              : "Yet to be Published"}
                          </>
                        )}
                      </p>
                    )}
                    {attendanceReq.data?.portalUpdating && (
                      <span
                        data-testid="overview-attendance-stale-badge"
                        className="rounded-full border px-2.5 py-0.5 text-[11px] font-semibold text-[var(--ec-exemption)]"
                        style={{
                          borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                          backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
                        }}
                      >
                        {formatAttendanceUpToLabel(attendanceReq.data.lastSyncedDate)} · Saved data
                      </span>
                    )}
                  </div>
                )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {hasAttendanceCourses && (
                <button
                  type="button"
                  role="switch"
                  aria-checked={includeExemptions}
                  onClick={() => updatePrefs({ includeExemptions: !includeExemptions })}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ec-text-12 font-semibold transition cursor-pointer ${
                    includeExemptions
                      ? "border-[var(--ec-exemption)]/55 bg-[var(--ec-exemption)]/12 text-[var(--ec-text)]"
                      : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)]"
                  }`}
                >
                  <span
                    className={`h-2 w-2 rounded-full ${
                      includeExemptions ? "bg-[var(--ec-exemption)]" : "bg-[var(--ec-muted)]"
                    }`}
                  />
                  {includeExemptions ? "Incl. Exemp" : "Regular Only"}
                </button>
              )}
              {hasActiveSim && (
                <span
                  className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-accent)]"
                  style={{
                    borderColor: "rgba(var(--ec-accent-rgb), 0.45)",
                    backgroundColor: "rgba(var(--ec-accent-rgb), 0.12)",
                  }}
                >
                  Simulated
                </span>
              )}
            </div>
          </div>

          {attendanceReq.loading ? (
            <LoadingState label="Loading attendance summary..." rows={4} />
          ) : attendanceReq.error ? (
            <ErrorState
              title="Attendance unavailable"
              message={attendanceReq.error}
              onRetry={attendanceReq.retry}
            />
          ) : !activeSummary || attendanceReq.status === "not_published" ? (
            <NotPublishedState
              title="Yet to be Published"
              description=""
            />
          ) : (
            <>
              <div
                className="rounded-2xl border border-[var(--ec-border)] p-4 flex flex-wrap items-center justify-between gap-3"
                style={{
                  background:
                    "linear-gradient(135deg, var(--ec-surface-elevated), rgba(var(--ec-primary-rgb), 0.08))",
                }}
              >
                <div className="grid grid-cols-3 gap-2.5 flex-1 min-w-[220px]">
                  {[
                    {
                      label: `On Track (≥${minTarget}%)`,
                      val: activeSummary.courses.length - coursesAtRisk,
                      color: "var(--ec-present)",
                    },
                    {
                      label: `Below ${minTarget}%`,
                      val: coursesAtRisk,
                      color: coursesAtRisk > 0 ? "var(--ec-exemption)" : "var(--ec-muted)",
                    },
                    {
                      label: "No Recovery",
                      val: coursesUnrecoverable,
                      color: coursesUnrecoverable > 0 ? "var(--ec-absent)" : "var(--ec-muted)",
                    },
                  ].map((st) => (
                    <div
                      key={st.label}
                      className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-2"
                    >
                      <div className="text-[11px] text-[var(--ec-muted)] truncate">{st.label}</div>
                      <div
                        className="font-mono ec-text-20 font-bold"
                        style={{ color: st.color }}
                      >
                        {effectiveAnimation !== "off" ? (
                          <CountUp to={st.val} duration={0.65} />
                        ) : (
                          st.val
                        )}
                      </div>
                    </div>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => onNavigate("attendance")}
                  className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline inline-flex items-center gap-1 cursor-pointer shrink-0"
                >
                  Full Table <ArrowRight className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {activeSummary.courses.map((course) => {
                  const color = getCourseColor(course.courseCode);
                  const pct = course.percentage;
                  const pctColor = !course.meetsMinimum
                    ? "var(--ec-absent)"
                    : pct < minTarget + 10
                      ? "var(--ec-exemption)"
                      : "var(--ec-present)";
                  const bunk = bunkCalc?.byCourseCode[course.courseCode.trim().toUpperCase()];
                  return (
                    <div
                      key={course.courseCode}
                      className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3.5 hover:border-[var(--ec-primary)]/50 transition"
                    >
                      <div className="flex items-start justify-between gap-2 mb-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <CourseBadge code={course.courseCode} size="xs" />
                            <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                              {includeExemptions && course.exempted > 0
                                ? `${course.present}+${course.exempted}/${course.total}`
                                : `${course.present}/${course.total}`}
                            </span>
                          </div>
                          <p className="ec-text-14 font-semibold text-[var(--ec-text)] truncate mt-1">
                            {course.courseName}
                          </p>
                        </div>
                        <span className="font-mono ec-text-14 font-bold shrink-0" style={{ color: pctColor }}>
                          {formatPortalPercent(pct)}
                        </span>
                      </div>

                      <div className="h-1.5 w-full rounded-full bg-[var(--ec-border)] overflow-hidden mb-2">
                        <div
                          className="h-full rounded-full transition-all duration-500"
                          style={{ width: `${Math.min(100, pct)}%`, backgroundColor: color.hex }}
                        />
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 ec-text-12">
                        <span className="font-mono text-[var(--ec-muted)]">
                          Left:{" "}
                          <strong className="text-[var(--ec-text)]">
                            {bunk && bunk.classesLeft !== null
                              ? bunk.classesLeft
                              : "Yet to be Published"}
                          </strong>
                        </span>
                        {!bunk || bunk.status === "yet_to_be_published" ? (
                          <span className="font-mono text-[var(--ec-muted)]">
                            Yet to be Published
                          </span>
                        ) : bunk.status === "cannot_reach" ? (
                          <span className="text-[var(--ec-absent)] font-semibold">
                            Below 75% — no recovery (max {formatPortalPercent(bunk.bestPossiblePercentage)})
                          </span>
                        ) : (
                          <span
                            className="font-semibold"
                            style={{
                              color: bunk.belowTarget ? "var(--ec-exemption)" : "var(--ec-present)",
                            }}
                          >
                            <strong className="font-mono">
                              {formatBunkAllowanceLabel(bunk, includeExemptions)}
                            </strong>
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </motion.section>

        {/* Right Column: Upcoming Classes + Holidays */}
        <div className="xl:col-span-5 flex flex-col gap-5">
          <motion.section
            {...animCard(0.08)}
            aria-labelledby="overview-classes-heading"
            className="ec-card rounded-3xl p-5 sm:p-6 flex flex-col gap-4"
          >
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2
                  id="overview-classes-heading"
                  className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                >
                  <Clock className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
                  Upcoming Classes
                </h2>
                {upcomingClasses && (
                  <p className="ec-text-12 text-[var(--ec-muted)] mt-0.5">
                    {upcomingClasses.isToday
                      ? `Today · ${upcomingClasses.dayName} (${formatFriendlyDate(upcomingClasses.dateKey)})`
                      : `Next working day · ${formatFriendlyDate(upcomingClasses.dateKey)}`}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => onNavigate("timetable-calendar")}
                className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline inline-flex items-center gap-1 cursor-pointer shrink-0"
              >
                Full Calendar <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>

            {timetableReq.loading ? (
              <LoadingState label="Loading class schedule..." rows={3} />
            ) : timetableReq.error ? (
              <ErrorState
                title="Schedule unavailable"
                message={timetableReq.error}
                onRetry={timetableReq.retry}
              />
            ) : !upcomingClasses || upcomingClasses.items.length === 0 ? (
              <NotPublishedState
                title="Yet to be Published"
                description=""
              />
            ) : (
              <div className="space-y-2.5">
                {upcomingClasses.reason && (
                  <div
                    className="rounded-xl border px-3 py-2 ec-text-12 text-[var(--ec-primary)]"
                    style={{
                      borderColor: "rgba(var(--ec-primary-rgb), 0.35)",
                      backgroundColor: "rgba(var(--ec-primary-rgb), 0.1)",
                    }}
                  >
                    {upcomingClasses.reason}
                  </div>
                )}
                {upcomingClasses.items
                  .filter((item) => item.state !== "completed")
                  .slice(0, 4)
                  .map((item) => {
                    const color = getCourseColor(item.courseCode);
                    return (
                      <div
                        key={item.id}
                        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3.5 flex items-center gap-3"
                      >
                        <span
                          className="w-1 self-stretch rounded-full shrink-0"
                          style={{ backgroundColor: color.hex }}
                        />
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <CourseBadge code={item.courseCode} size="xs" showDot={false} />
                            {item.state === "now" && (
                              <span className="rounded-full bg-[var(--ec-accent)]/20 px-2 py-0.5 text-[11px] font-bold text-[var(--ec-accent)]">
                                Now · {formatMinutesCountdown(item.minutesRemaining ?? 0)} left
                              </span>
                            )}
                            {item.state === "next" && (
                              <span className="rounded-full bg-[var(--ec-primary)]/20 px-2 py-0.5 text-[11px] font-bold text-[var(--ec-primary)]">
                                Next
                                {item.minutesUntilStart !== null
                                  ? ` · in ${formatMinutesCountdown(item.minutesUntilStart)}`
                                  : ""}
                              </span>
                            )}
                          </div>
                          <p className="ec-text-14 font-semibold text-[var(--ec-text)] truncate mt-1">
                            {item.courseName}
                          </p>
                          <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                            {item.displayRange}
                          </p>
                        </div>
                      </div>
                    );
                  })}
              </div>
            )}
          </motion.section>

          <motion.section
            {...animCard(0.13)}
            aria-labelledby="overview-holidays-heading"
            className="ec-card rounded-3xl p-5 sm:p-6 flex flex-col gap-4"
          >
            <div className="flex items-center justify-between gap-2">
              <h2
                id="overview-holidays-heading"
                className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
              >
                <PartyPopper className="h-5 w-5 text-[var(--ec-exemption)]" aria-hidden="true" />
                Upcoming Holidays
              </h2>
              <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
                {upcomingHolidays.length} listed
              </span>
            </div>

            {scheduleReq.loading ? (
              <LoadingState label="Loading academic schedule..." rows={3} />
            ) : upcomingHolidays.length === 0 ? (
              <EmptyState
                title="No upcoming holidays"
                description="No remaining institutional holidays were found in the current academic schedule."
              />
            ) : (
              <div className="space-y-2.5">
                {upcomingHolidays.map((h) => {
                  const days = diffDays(todayKey, h.date);
                  const style = getFestivalStyle(h.festivalTheme);
                  return (
                    <div
                      key={`${h.date}-${h.name}`}
                      className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3 flex items-center justify-between gap-3"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        {h.festivalTheme && h.festivalTheme !== "none" && h.hasDecoration && (
                          <div
                            className="h-10 w-10 rounded-xl border flex items-center justify-center shrink-0 overflow-hidden"
                            style={{
                              background: style?.cellGradient,
                              borderColor: style?.borderColor,
                            }}
                          >
                            <FestivalArtwork theme={h.festivalTheme} variant="cell" />
                          </div>
                        )}
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className="ec-text-14 font-semibold text-[var(--ec-text)] truncate">
                              {h.name}
                            </span>
                            {h.isTentative && (
                              <span className="rounded-full border border-[var(--ec-exemption)]/40 bg-[var(--ec-exemption)]/12 px-1.5 py-0.2 text-[10px] font-mono font-semibold text-[var(--ec-exemption)] shrink-0">
                                Tentative
                              </span>
                            )}
                          </div>
                          <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                            {formatFriendlyDate(h.date)}
                          </p>
                        </div>
                      </div>
                      <span className="font-mono ec-text-12 font-bold text-[var(--ec-primary)] shrink-0">
                        {days === 0 ? "Today" : days === 1 ? "Tomorrow" : `In ${days}d`}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </motion.section>
        </div>
      </div>

      {/* Upcoming Campus Events */}
      <motion.section
        {...animCard(0.16)}
        aria-labelledby="overview-events-heading"
        className="ec-card rounded-3xl p-5 sm:p-6 space-y-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2
            id="overview-events-heading"
            className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
          >
            <CalendarDays className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
            Upcoming Events
          </h2>
          <button
            type="button"
            onClick={() => onNavigate("events")}
            className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline inline-flex items-center gap-1 cursor-pointer"
          >
            View All Events <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        {eventsReq.loading ? (
          <LoadingState label="Loading upcoming events..." rows={2} />
        ) : eventsReq.error ? (
          <ErrorState
            title="Events unavailable"
            message={eventsReq.error}
            onRetry={eventsReq.retry}
          />
        ) : upcomingEvents.length === 0 ? (
          <EmptyState
            title="No upcoming events"
            description="Upcoming events for your department and year will appear here."
            icon={CalendarDays}
          />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {upcomingEvents.map((ev) => {
              const days = diffDays(todayKey, ev.eventDate);
              return (
                <div
                  key={ev.id}
                  className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] overflow-hidden flex flex-col sm:flex-row"
                >
                  {ev.hasPoster && ev.posterUrl && (
                    <div className="sm:w-32 h-32 sm:h-auto shrink-0 bg-[var(--ec-bg)]">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={ev.posterUrl}
                        alt={ev.title}
                        className="h-full w-full object-cover"
                      />
                    </div>
                  )}
                  <div className="p-4 flex-1 min-w-0 flex flex-col justify-between gap-2">
                    <div>
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
                          {formatFriendlyDate(ev.eventDate)} · {ev.eventTime}
                        </span>
                        <span className="rounded-full bg-[var(--ec-accent)]/14 px-2 py-0.5 text-[11px] font-mono font-bold text-[var(--ec-accent)] shrink-0">
                          {days === 0 ? "Today" : days === 1 ? "Tomorrow" : `In ${days}d`}
                        </span>
                      </div>
                      <h3 className="ec-text-16 font-bold text-[var(--ec-text)] truncate">
                        {ev.title}
                      </h3>
                      {ev.venue && (
                        <p className="ec-text-12 text-[var(--ec-muted)] flex items-center gap-1 mt-0.5 truncate">
                          <MapPin className="h-3.5 w-3.5 shrink-0 text-[var(--ec-primary)]" />
                          {ev.venue}
                        </p>
                      )}
                    </div>
                    <div className="flex items-center gap-3 pt-1">
                      <button
                        type="button"
                        onClick={() => onNavigate("events")}
                        className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline cursor-pointer"
                      >
                        Details
                      </button>
                      {ev.registrationUrl && ev.registrationUrl.startsWith("https://") && (
                        <a
                          href={ev.registrationUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 ec-text-12 font-semibold text-[var(--ec-accent)] hover:underline"
                        >
                          Register <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </motion.section>

      {/* Bottom Row: Upcoming Exams & Hall Seating */}
      <motion.section
        {...animCard(0.18)}
        aria-labelledby="overview-exams-heading"
        className="ec-card rounded-3xl p-5 sm:p-6 space-y-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2
              id="overview-exams-heading"
              className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
            >
              <CalendarClock className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
              Upcoming Exams
            </h2>
            {overviewExams.state === "ca" && (
              <span
                className="rounded-full border px-2.5 py-0.5 ec-text-12 font-semibold text-[var(--ec-accent)]"
                style={{
                  borderColor: "rgba(var(--ec-accent-rgb), 0.45)",
                  backgroundColor: "rgba(var(--ec-accent-rgb), 0.12)",
                }}
              >
                {overviewExams.label}
              </span>
            )}
            {overviewExams.state === "semester" && (
              <span
                className="rounded-full border px-2.5 py-0.5 ec-text-12 font-semibold text-[var(--ec-primary)]"
                style={{
                  borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
                  backgroundColor: "rgba(var(--ec-primary-rgb), 0.12)",
                }}
              >
                Semester Exams
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => onNavigate("exam-timetable")}
            className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline inline-flex items-center gap-1 cursor-pointer"
          >
            View Exam Timetable <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        {examsReq.loading || seatingReq.loading ? (
          <LoadingState label="Loading upcoming exams and hall seating..." rows={3} />
        ) : examsReq.error ? (
          <ErrorState
            title="Exam schedule unavailable"
            message={examsReq.error}
            onRetry={examsReq.retry}
          />
        ) : overviewExams.state === "not_published" ? (
          <NotPublishedState title="Yet to be Published" description="" />
        ) : overviewExams.state === "completed" ? (
          <div
            className="rounded-2xl border p-6 sm:p-8 text-center flex flex-col items-center gap-3"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-present) 35%, transparent)",
              background:
                "linear-gradient(135deg, color-mix(in srgb, var(--ec-present) 10%, var(--ec-surface)), var(--ec-surface))",
            }}
          >
            <CheckCircle2 className="h-10 w-10 text-[var(--ec-present)]" aria-hidden="true" />
            <h3 className="ec-text-20 font-bold text-[var(--ec-text)]">All exams completed</h3>
            <div className="flex flex-wrap justify-center gap-2.5 pt-1">
              <button
                type="button"
                onClick={() => onNavigate("exam-timetable")}
                className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-2 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] cursor-pointer"
              >
                Review Exam Schedule
              </button>
              <button
                type="button"
                onClick={() => onNavigate("cgpa")}
                className="rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-semibold text-white cursor-pointer"
              >
                View CGPA &amp; Grades
              </button>
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {overviewExams.exams.map((exam) => {
              const color = getCourseColor(exam.courseCode);
              const isInProgress = exam.status === "in_progress";
              return (
                <SpotlightCard
                  key={exam.id}
                  spotlightColor={`rgba(${color.rgb}, 0.22)` as `rgba(${number}, ${number}, ${number}, ${number})`}
                  className="ec-card ec-card-hover !p-5 rounded-2xl flex flex-col justify-between gap-4"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2 mb-2.5">
                      <CourseBadge code={exam.courseCode} size="sm" />
                      <span
                        className={`rounded-full border px-2.5 py-0.5 ec-text-12 font-semibold ${
                          isInProgress
                            ? "border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/14 text-[var(--ec-accent)]"
                            : "border-[var(--ec-primary)]/45 bg-[var(--ec-primary)]/14 text-[var(--ec-primary)]"
                        }`}
                      >
                        {isInProgress
                          ? "In Progress"
                          : exam.status === "today"
                            ? "Exam Today"
                            : exam.daysUntil === 1
                              ? "Tomorrow"
                              : `In ${exam.daysUntil}d`}
                      </span>
                    </div>
                    <h3 className="ec-text-16 font-bold text-[var(--ec-text)]">{exam.courseName}</h3>
                    <p className="ec-text-12 font-mono text-[var(--ec-muted)] mt-1">
                      {formatFriendlyDate(exam.date)} · {exam.displayTime}
                    </p>
                  </div>

                  {exam.seating ? (
                    <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3 grid grid-cols-2 gap-2 ec-text-12">
                      <span className="flex items-center gap-1.5 text-[var(--ec-text)]">
                        <MapPin className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
                        Hall <strong className="font-mono">{exam.seating.hall}</strong>
                      </span>
                      <span className="flex items-center gap-1.5 text-[var(--ec-text)]">
                        <Ticket className="h-3.5 w-3.5 text-[var(--ec-accent)]" />
                        Seat <strong className="font-mono">{exam.seating.seatNumber}</strong>
                      </span>
                      <span className="flex items-center gap-1.5 text-[var(--ec-muted)]">
                        <Building2 className="h-3.5 w-3.5" />
                        {exam.seating.block}
                      </span>
                      <span className="flex items-center gap-1.5 text-[var(--ec-muted)]">
                        <Layers className="h-3.5 w-3.5" />
                        {exam.seating.floor}
                      </span>
                    </div>
                  ) : (
                    <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-12 text-[var(--ec-muted)]">
                      Seating: Yet to be Published
                    </div>
                  )}
                </SpotlightCard>
              );
            })}
          </div>
        )}
      </motion.section>
    </div>
  );
}
