"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Building2,
  CalendarClock,
  CheckCircle2,
  Clock,
  Layers,
  MapPin,
  Ticket,
} from "lucide-react";
import { getCourseColor } from "~/config/academic";
import { formatFriendlyDate, getIstDateParts, getNow } from "~/lib/date";
import { enrichExamsWithStatus, joinExamsWithSeating } from "~/lib/exams";
import { getExams, getSeating } from "~/services";
import type { ExamCategory, ExamStatus, ExamWithSeating } from "~/types";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

const STATUS_META: Record<
  ExamStatus,
  { label: string; colorVar: string; Icon: React.ElementType }
> = {
  upcoming: { label: "Upcoming", colorVar: "var(--ec-primary)", Icon: Clock },
  today: { label: "Exam Today", colorVar: "var(--ec-accent)", Icon: Clock },
  in_progress: { label: "In Progress", colorVar: "var(--ec-accent)", Icon: Clock },
  completed: { label: "Completed", colorVar: "var(--ec-present)", Icon: CheckCircle2 },
};

export default function ExamTimetableView() {
  const { dataVersion } = useAuth();
  const examsReq = useAsyncData(() => getExams(), [dataVersion]);
  const seatingReq = useAsyncData(() => getSeating(), [dataVersion]);
  const [now, setNow] = useState<Date>(() => getNow());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(getNow()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const todayKey = useMemo(() => getIstDateParts(now).dateKey, [now]);

  const [activeTab, setActiveTab] = useState<ExamCategory>("semester");

  const ca2Exams = useMemo(() => {
    if (!examsReq.data) return [];
    const enriched = enrichExamsWithStatus(examsReq.data, now, "ca2");
    return joinExamsWithSeating(enriched, seatingReq.data ?? []);
  }, [examsReq.data, seatingReq.data, now]);

  const semesterExams = useMemo(() => {
    if (!examsReq.data) return [];
    const enriched = enrichExamsWithStatus(examsReq.data, now, "semester");
    return joinExamsWithSeating(enriched, seatingReq.data ?? []);
  }, [examsReq.data, seatingReq.data, now]);

  const displayedExams: ExamWithSeating[] = activeTab === "ca2" ? ca2Exams : semesterExams;

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Assessments · Status as of {formatFriendlyDate(todayKey)}
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <CalendarClock className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Exam Timetable
          </h1>
        </div>

        <div
          role="tablist"
          aria-label="Exam categories"
          className="inline-flex rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-1 self-start sm:self-auto"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "ca2"}
            onClick={() => setActiveTab("ca2")}
            className={`px-4 py-2 rounded-xl ec-text-14 font-semibold transition flex items-center gap-2 cursor-pointer ${
              activeTab === "ca2"
                ? "bg-[var(--ec-primary)] text-white"
                : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
            }`}
          >
            <span>CA Tests</span>
            <span className="font-mono ec-text-12 opacity-80">({ca2Exams.length})</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "semester"}
            onClick={() => setActiveTab("semester")}
            className={`px-4 py-2 rounded-xl ec-text-14 font-semibold transition flex items-center gap-2 cursor-pointer ${
              activeTab === "semester"
                ? "bg-[var(--ec-primary)] text-white"
                : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
            }`}
          >
            <span>Semester Exams</span>
            <span className="font-mono ec-text-12 opacity-80">({semesterExams.length})</span>
          </button>
        </div>
      </header>

      {examsReq.loading || seatingReq.loading ? (
        <LoadingState label="Loading exam timetable..." rows={5} />
      ) : examsReq.error ? (
        <ErrorState
          title="Unable to load exam timetable"
          message={examsReq.error}
          onRetry={() => {
            examsReq.retry();
            seatingReq.retry();
          }}
        />
      ) : displayedExams.length === 0 ? (
        <NotPublishedState
          title="Yet to be Published"
          description=""
        />
      ) : (
        <div className="space-y-3">
          {displayedExams.map((exam) => {
            const color = getCourseColor(exam.courseCode);
            const meta = STATUS_META[exam.status];
            const StatusIcon = meta.Icon;
            const seating = "seating" in exam ? exam.seating : undefined;

            return (
              <article
                key={exam.id}
                className="ec-card ec-card-hover rounded-2xl p-4 sm:p-5"
              >
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                  <div className="flex items-start gap-3.5 min-w-0">
                    <span
                      className="w-1.5 self-stretch rounded-full shrink-0"
                      style={{ backgroundColor: color.hex }}
                    />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <CourseBadge code={exam.courseCode} size="sm" />
                        <span className="rounded-md border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2 py-0.5 ec-text-12 font-mono font-semibold text-[var(--ec-text)]">
                          {exam.slot}
                        </span>
                        <span
                          className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 ec-text-12 font-semibold"
                          style={{
                            color: meta.colorVar,
                            borderColor: `color-mix(in srgb, ${meta.colorVar} 45%, transparent)`,
                            backgroundColor: `color-mix(in srgb, ${meta.colorVar} 14%, transparent)`,
                          }}
                        >
                          <StatusIcon className="h-3.5 w-3.5" aria-hidden="true" />
                          {exam.status === "upcoming"
                            ? exam.daysUntil === 1
                              ? "Upcoming · Tomorrow"
                              : `Upcoming · In ${exam.daysUntil}d`
                            : meta.label}
                        </span>
                      </div>
                      <h2 className="ec-text-16 font-bold text-[var(--ec-text)] mt-1.5">
                        {exam.courseName}
                      </h2>
                      <p className="ec-text-14 font-mono text-[var(--ec-muted)] mt-0.5">
                        {formatFriendlyDate(exam.date)} · {exam.displayTime}
                      </p>
                    </div>
                  </div>

                  {seating ? (
                    <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5 ec-text-12 lg:shrink-0">
                      <span className="inline-flex items-center gap-1.5 text-[var(--ec-text)]">
                        <MapPin className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
                        Hall <strong className="font-mono">{seating.hall}</strong>
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-[var(--ec-muted)]">
                        <Building2 className="h-3.5 w-3.5" />
                        {seating.block}
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-[var(--ec-muted)]">
                        <Layers className="h-3.5 w-3.5" />
                        {seating.floor}
                      </span>
                      <span className="inline-flex items-center gap-1.5 text-[var(--ec-accent)]">
                        <Ticket className="h-3.5 w-3.5" />
                        Seat <strong className="font-mono">{seating.seatNumber}</strong>
                      </span>
                    </div>
                  ) : activeTab === "semester" ? (
                    <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2 ec-text-12 font-mono text-[var(--ec-muted)] lg:shrink-0">
                      Seating: Yet to be Published
                    </div>
                  ) : (
                    <div className="text-left lg:text-right shrink-0 pl-5 lg:pl-0">
                      <div className="ec-text-14 font-semibold text-[var(--ec-text)]">
                        {exam.sessionLabel}
                      </div>
                      <div className="ec-text-12 font-mono text-[var(--ec-muted)]">
                        {exam.displayTime}
                      </div>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
