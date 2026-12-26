"use client";

import { useMemo, useState } from "react";
import { CalendarDays, Clock, FlaskConical } from "lucide-react";
import { getCourseColor } from "~/config/academic";
import {
  formatFriendlyDate,
  formatMinutesCountdown,
  getNow,
  getTodayDateKey,
  getWeekday,
} from "~/lib/date";
import { getCurrentPeriodNumber, getMergedDayBlocks, getUpcomingClasses } from "~/lib/timetable";
import { getHolidays, getTimetable } from "~/services";
import type { TimetableData, WeekdayNumber } from "~/types";
import SmartCalendar from "@/components/SmartCalendar";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

export default function TimetableCalendarView() {
  const { dataVersion } = useAuth();
  const timetableReq = useAsyncData(() => getTimetable(), [dataVersion]);
  const holidaysReq = useAsyncData(() => getHolidays(), [dataVersion]);

  const now = useMemo(() => getNow(), []);
  const todayKey = useMemo(() => getTodayDateKey(), []);
  const todayWeekday = useMemo(() => getWeekday(todayKey), [todayKey]);
  const initialMobileDay: WeekdayNumber =
    todayWeekday >= 1 && todayWeekday <= 5 ? (todayWeekday as WeekdayNumber) : 1;
  const [selectedMobileDay, setSelectedMobileDay] = useState<WeekdayNumber>(initialMobileDay);

  const upcoming = useMemo(() => {
    if (!timetableReq.data || timetableReq.data.schedule.length === 0) return null;
    return getUpcomingClasses(timetableReq.data, holidaysReq.data ?? [], now);
  }, [timetableReq.data, holidaysReq.data, now]);

  const currentPeriod = useMemo(() => {
    if (!timetableReq.data || todayWeekday < 1 || todayWeekday > 5) return null;
    return getCurrentPeriodNumber(timetableReq.data.periods, now);
  }, [timetableReq.data, todayWeekday, now]);

  return (
    <div className="max-w-[1440px] mx-auto space-y-8 text-[var(--ec-text)]">
      <header>
        <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
          {formatFriendlyDate(todayKey)}
        </p>
        <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)]">Timetable Calendar</h1>
      </header>

      {/* Section 1: Upcoming Classes */}
      <section aria-labelledby="upcoming-classes-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2
            id="upcoming-classes-heading"
            className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
          >
            <Clock className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
            Upcoming Classes
          </h2>
          {upcoming && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1 ec-text-12 font-mono text-[var(--ec-muted)]">
              <CalendarDays className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
              {upcoming.isToday
                ? `Today · ${formatFriendlyDate(upcoming.dateKey)}`
                : `Next Working Day · ${formatFriendlyDate(upcoming.dateKey)}`}
            </span>
          )}
        </div>

        <div className="ec-card rounded-3xl p-4 sm:p-6">
          {timetableReq.loading ? (
            <LoadingState label="Building daily class timeline..." rows={3} />
          ) : timetableReq.error ? (
            <ErrorState
              title="Unable to load upcoming classes"
              message={timetableReq.error}
              onRetry={timetableReq.retry}
            />
          ) : !upcoming || upcoming.items.length === 0 ? (
            <NotPublishedState
              title="Yet to be Published"
              description=""
            />
          ) : (
            <div className="space-y-4">
              {upcoming.reason && (
                <div
                  className="rounded-2xl border px-4 py-2.5 ec-text-14 text-[var(--ec-primary)] flex items-center gap-2"
                  style={{
                    borderColor: "rgba(var(--ec-primary-rgb), 0.35)",
                    backgroundColor: "rgba(var(--ec-primary-rgb), 0.1)",
                  }}
                >
                  <CalendarDays className="h-4 w-4 shrink-0" />
                  <span>{upcoming.reason}</span>
                </div>
              )}

              <ol className="relative space-y-3 before:absolute before:left-[15px] before:top-3 before:bottom-3 before:w-px before:bg-[var(--ec-border)]">
                {upcoming.items.map((item) => {
                  const color = getCourseColor(item.courseCode);
                  const isNow = item.state === "now";
                  const isNext = item.state === "next";
                  const isDone = item.state === "completed";

                  return (
                    <li key={item.id} className="relative pl-10">
                      <span
                        aria-hidden="true"
                        className="absolute left-[9px] top-5 h-3.5 w-3.5 rounded-full border-2"
                        style={{
                          borderColor: isNow
                            ? "var(--ec-accent)"
                            : isNext
                              ? "var(--ec-primary)"
                              : "var(--ec-border)",
                          backgroundColor: isNow
                            ? "var(--ec-accent)"
                            : isNext
                              ? "var(--ec-primary)"
                              : "var(--ec-surface)",
                        }}
                      />

                      <div
                        className={`rounded-2xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 transition ${
                          isDone
                            ? "border-[var(--ec-border)]/70 bg-[var(--ec-surface-elevated)]/40 opacity-65"
                            : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]"
                        }`}
                      >
                        <div className="flex items-start gap-3 min-w-0">
                          <span
                            className="w-1 self-stretch rounded-full shrink-0"
                            style={{ backgroundColor: color.hex }}
                          />
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <CourseBadge code={item.courseCode} size="sm" />
                              <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                                {item.periodCount > 1
                                  ? `P${item.startPeriod}–P${item.endPeriod} (${item.periodCount} periods)`
                                  : `Period ${item.startPeriod}`}
                              </span>
                              {item.kind === "lab" && (
                                <span className="inline-flex items-center gap-1 rounded-md border border-[var(--ec-accent)]/40 bg-[var(--ec-accent)]/12 px-1.5 py-0.5 text-[11px] font-semibold text-[var(--ec-accent)]">
                                  <FlaskConical className="h-3 w-3" /> Lab
                                </span>
                              )}
                            </div>
                            <h3 className="ec-text-16 font-bold text-[var(--ec-text)] mt-1">
                              {item.courseName}
                            </h3>
                          </div>
                        </div>

                        <div className="flex sm:flex-col items-center sm:items-end justify-between gap-1.5 shrink-0 pl-4 sm:pl-0">
                          <span className="font-mono ec-text-14 font-semibold text-[var(--ec-text)]">
                            {item.displayRange}
                          </span>
                          {isNow && (
                            <span className="rounded-full bg-[var(--ec-accent)]/18 px-2.5 py-0.5 ec-text-12 font-bold text-[var(--ec-accent)]">
                              Now · {formatMinutesCountdown(item.minutesRemaining ?? 0)} left
                            </span>
                          )}
                          {isNext && (
                            <span className="rounded-full bg-[var(--ec-primary)]/18 px-2.5 py-0.5 ec-text-12 font-bold text-[var(--ec-primary)]">
                              Next
                              {item.minutesUntilStart !== null
                                ? ` · in ${formatMinutesCountdown(item.minutesUntilStart)}`
                                : ""}
                            </span>
                          )}
                          {isDone && (
                            <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
                              Completed
                            </span>
                          )}
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          )}
        </div>
      </section>

      {/* Section 2: Smart Calendar */}
      <section aria-labelledby="smart-calendar-heading" className="space-y-4">
        <h2 id="smart-calendar-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
          Smart Calendar
        </h2>
        <SmartCalendar />
      </section>

      {/* Section 3: Weekly Time Table */}
      <section aria-labelledby="weekly-timetable-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="weekly-timetable-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
            Weekly Timetable
          </h2>
        </div>

        {timetableReq.loading ? (
          <LoadingState label="Loading weekly timetable..." rows={5} />
        ) : timetableReq.error || !timetableReq.data ? (
          <ErrorState
            title="Timetable unavailable"
            message={timetableReq.error ?? undefined}
            onRetry={timetableReq.retry}
          />
        ) : timetableReq.data.schedule.length === 0 ? (
          <NotPublishedState
            title="Yet to be Published"
            description=""
          />
        ) : (
          <WeeklyTimetableSection
            timetable={timetableReq.data}
            todayWeekday={todayWeekday}
            currentPeriod={currentPeriod}
            selectedMobileDay={selectedMobileDay}
            onSelectMobileDay={setSelectedMobileDay}
          />
        )}
      </section>
    </div>
  );
}

function WeeklyTimetableSection({
  timetable,
  todayWeekday,
  currentPeriod,
  selectedMobileDay,
  onSelectMobileDay,
}: {
  timetable: TimetableData;
  todayWeekday: number;
  currentPeriod: number | null;
  selectedMobileDay: WeekdayNumber;
  onSelectMobileDay: (day: WeekdayNumber) => void;
}) {
  const mobileSchedule =
    timetable.schedule.find((d) => d.day === selectedMobileDay) ?? timetable.schedule[0];
  const mobileBlocks = useMemo(
    () => getMergedDayBlocks(timetable, mobileSchedule).filter((b) => b.courseCode !== null),
    [timetable, mobileSchedule]
  );

  return (
    <>
      <div className="hidden md:block ec-card rounded-3xl overflow-hidden">
        <div className="overflow-x-auto custom-scrollbar w-full">
          <table className="w-full border-collapse min-w-[920px] ec-text-14">
            <thead>
              <tr className="bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                <th className="py-3 px-4 text-left font-mono font-bold uppercase text-[var(--ec-primary)] border-r border-[var(--ec-border)] w-32">
                  Period
                </th>
                {timetable.periods.map((slot) => {
                  const isCurrentCol = currentPeriod === slot.period;
                  return (
                    <th
                      key={slot.period}
                      className={`py-3 px-2 text-center font-mono font-bold border-r last:border-r-0 border-[var(--ec-border)] ${
                        isCurrentCol ? "bg-[var(--ec-accent)]/15 text-[var(--ec-accent)]" : "text-[var(--ec-text)]"
                      }`}
                    >
                      P{slot.period}
                    </th>
                  );
                })}
              </tr>
              <tr className="bg-[var(--ec-surface)] border-b border-[var(--ec-border)]">
                <th className="py-2 px-4 text-left ec-text-12 font-mono text-[var(--ec-muted)] border-r border-[var(--ec-border)]">
                  Time
                </th>
                {timetable.periods.map((slot) => (
                  <th
                    key={slot.period}
                    className="py-2 px-2 text-center ec-text-12 font-mono font-medium border-r last:border-r-0 border-[var(--ec-border)] whitespace-nowrap text-[var(--ec-muted)]"
                  >
                    {slot.displayRange}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {timetable.schedule.map((dayRow) => {
                const isTodayRow = dayRow.day === todayWeekday;
                const blocks = getMergedDayBlocks(timetable, dayRow);
                return (
                  <tr
                    key={dayRow.day}
                    className="border-b last:border-b-0 border-[var(--ec-border)]"
                    style={
                      isTodayRow
                        ? { backgroundColor: "rgba(var(--ec-primary-rgb), 0.06)" }
                        : undefined
                    }
                  >
                    <td className="py-4 px-4 font-bold ec-text-14 border-r border-[var(--ec-border)] whitespace-nowrap bg-[var(--ec-surface-elevated)]/60 text-[var(--ec-text)]">
                      {dayRow.dayName}
                      {isTodayRow && (
                        <span className="ml-2 rounded-full bg-[var(--ec-primary)] px-2 py-0.5 text-[10px] font-bold uppercase text-white">
                          Today
                        </span>
                      )}
                    </td>
                    {blocks.map((block) => {
                      if (!block.courseCode) {
                        return (
                          <td
                            key={`${dayRow.day}-free-${block.startPeriod}`}
                            className="p-2 text-center border-r last:border-r-0 border-[var(--ec-border)] font-mono text-[var(--ec-muted)]"
                          >
                            —
                          </td>
                        );
                      }
                      const color = getCourseColor(block.courseCode);
                      const course = timetable.courses[block.courseCode];
                      return (
                        <td
                          key={`${dayRow.day}-${block.courseCode}-${block.startPeriod}`}
                          colSpan={block.span}
                          className="p-1.5 border-r last:border-r-0 border-[var(--ec-border)] align-middle"
                        >
                          <div
                            className="rounded-xl border px-2.5 py-2.5 h-full flex flex-col justify-center"
                            style={{
                              backgroundColor: color.badgeBg,
                              borderColor: color.badgeBorder,
                            }}
                          >
                            <div className="flex items-center justify-between gap-1">
                              <span
                                className="font-mono ec-text-12 font-bold"
                                style={{ color: color.hex }}
                              >
                                {block.courseCode}
                              </span>
                              {block.span > 1 && (
                                <span className="font-mono text-[11px] text-[var(--ec-muted)]">
                                  {block.isLab ? `Lab · ${block.span}P` : `${block.span}P`}
                                </span>
                              )}
                            </div>
                            <p className="ec-text-12 font-semibold text-[var(--ec-text)] leading-snug mt-1 line-clamp-2">
                              {course?.shortName ?? block.courseCode}
                            </p>
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Mobile day tabs */}
      <div className="md:hidden ec-card rounded-3xl p-4 space-y-4">
        <div role="tablist" aria-label="Select weekday timetable" className="grid grid-cols-5 gap-1.5">
          {timetable.schedule.map((d) => {
            const active = d.day === selectedMobileDay;
            return (
              <button
                key={d.day}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onSelectMobileDay(d.day)}
                className={`py-2 rounded-xl border ec-text-12 font-bold transition cursor-pointer ${
                  active
                    ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white"
                    : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)]"
                }`}
              >
                {d.shortName}
              </button>
            );
          })}
        </div>

        <div role="tabpanel" className="space-y-2.5">
          {mobileBlocks.map((block) => {
            const code = block.courseCode!;
            const course = timetable.courses[code];
            const color = getCourseColor(code);
            return (
              <div
                key={`${mobileSchedule.day}-${code}-${block.startPeriod}`}
                className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3.5 flex items-center justify-between gap-3"
              >
                <div className="flex items-start gap-3 min-w-0">
                  <span className="w-1 self-stretch rounded-full shrink-0" style={{ backgroundColor: color.hex }} />
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <CourseBadge code={code} size="xs" showDot={false} />
                      <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                        {block.span > 1 ? `P${block.startPeriod}–P${block.endPeriod}` : `P${block.startPeriod}`}
                      </span>
                    </div>
                    <p className="ec-text-14 font-semibold text-[var(--ec-text)] mt-1">
                      {course?.name ?? code}
                    </p>
                  </div>
                </div>
                <span className="font-mono ec-text-12 text-[var(--ec-muted)] shrink-0">
                  {block.startTime}–{block.endTime}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </>
  );
}
