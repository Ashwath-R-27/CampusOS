"use client";

import { useMemo, useState } from "react";
import { ChevronRight, Database, FileText, Lock, Search, X } from "lucide-react";
import { getCourseColor } from "~/config/academic";
import { getCourses } from "~/services";
import type { EnrolledCourse } from "~/types";
import SpotlightCard from "@/components/reactbits/SpotlightCard";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

/**
 * Local question paper registry — PSG Tech's Question Bank is intranet-only.
 * Add local PDF links per course code here whenever you place papers under /public/papers/.
 */
interface PaperEntry {
  year: number;
  url: string;
  label?: string;
}

const LOCAL_QUESTION_PAPERS: Record<string, PaperEntry[]> = {};

export default function QuestionBank() {
  const { dataVersion } = useAuth();
  const coursesReq = useAsyncData(() => getCourses(), [dataVersion]);

  const [search, setSearch] = useState("");
  const [activeCourse, setActiveCourse] = useState<EnrolledCourse | null>(null);

  const courses = useMemo(
    () => (coursesReq.data?.courses ?? []).filter((c) => c.kind === "theory"),
    [coursesReq.data]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return courses.filter(
      (c) => !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase().includes(q)
    );
  }, [courses, search]);

  const activePapers = activeCourse ? LOCAL_QUESTION_PAPERS[activeCourse.code] ?? [] : [];

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      <header className="space-y-1.5">
        <div className="flex items-center gap-2 ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)]">
          <Database className="h-3.5 w-3.5 text-[var(--ec-primary)]" aria-hidden="true" />
          Study
        </div>
        <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)]">Question Bank</h1>
      </header>

      <div className="relative">
        <Search className="h-4 w-4 absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--ec-muted)]" />
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search enrolled subject name or code..."
          className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] pl-10 pr-4 py-3 ec-text-14 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none"
        />
      </div>

      {coursesReq.loading ? (
        <LoadingState label="Loading enrolled subjects..." rows={4} />
      ) : coursesReq.error ? (
        <ErrorState
          title="Courses unavailable"
          message={coursesReq.error}
          onRetry={coursesReq.retry}
        />
      ) : courses.length === 0 ? (
        <NotPublishedState
          title="No enrolled theory subjects found"
          description="Sync your courses from the portal to see your subjects here."
        />
      ) : filtered.length === 0 ? (
        <div className="text-center py-14 text-[var(--ec-muted)] ec-text-14">
          No subjects match your search.
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((course) => {
            const color = getCourseColor(course.code);
            const paperCount = (LOCAL_QUESTION_PAPERS[course.code] ?? []).length;
            return (
              <SpotlightCard
                key={course.code}
                spotlightColor={`rgba(${color.rgb}, 0.2)` as `rgba(${number}, ${number}, ${number}, ${number})`}
                className="ec-card ec-card-hover !p-5 rounded-2xl"
              >
                <button
                  type="button"
                  onClick={() => setActiveCourse(course)}
                  className="w-full text-left flex flex-col gap-3 cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <CourseBadge code={course.code} size="sm" />
                    <ChevronRight className="h-4 w-4 text-[var(--ec-muted)]" />
                  </div>
                  <div className="ec-text-16 font-bold text-[var(--ec-text)] leading-snug">
                    {course.name}
                  </div>
                  <div className="ec-text-12 font-mono text-[var(--ec-muted)] flex items-center gap-1.5">
                    {paperCount > 0 ? (
                      <>
                        <FileText className="h-3.5 w-3.5 text-[var(--ec-accent)]" />
                        {paperCount} paper{paperCount === 1 ? "" : "s"} available
                      </>
                    ) : (
                      <>
                        <Lock className="h-3.5 w-3.5 text-[var(--ec-exemption)]" />
                        Intranet only · Not yet published
                      </>
                    )}
                  </div>
                </button>
              </SpotlightCard>
            );
          })}
        </div>
      )}

      {/* Papers Modal / Mobile Bottom Sheet */}
      <AnimatedDialog
        open={activeCourse !== null}
        onClose={() => setActiveCourse(null)}
        ariaLabel={activeCourse ? `${activeCourse.name} Question Papers` : "Question Papers"}
        desktopVariant="modal"
        mobileSheet
        backdropClassName="bg-black/75"
        panelClassName="w-full max-w-md rounded-t-3xl sm:rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-2xl"
      >
        {activeCourse && (
          <>
            <div
              data-sheet-drag-zone="true"
              className="flex items-center justify-between px-5 py-4 border-b border-[var(--ec-border)]"
            >
              <div className="min-w-0 space-y-1">
                <CourseBadge code={activeCourse.code} size="xs" />
                <div className="ec-text-16 font-bold text-[var(--ec-text)] truncate">
                  {activeCourse.name}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setActiveCourse(null)}
                aria-label="Close"
                className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="p-5 pb-[calc(env(safe-area-inset-bottom,0px)+20px)] sm:pb-5">
              {activePapers.length === 0 ? (
                <NotPublishedState
                  title="Papers not yet published"
                  description="PSG Tech previous question papers are only accessible on the college intranet."
                />
              ) : (
                <div className="space-y-2.5">
                  {activePapers.map((p, idx) => (
                    <a
                      key={idx}
                      href={p.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-center justify-between rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3 ec-text-14 hover:border-[var(--ec-primary)]"
                    >
                      <span className="font-semibold text-[var(--ec-text)]">
                        {p.label || `Question Paper (${p.year})`}
                      </span>
                      <span className="font-mono ec-text-12 text-[var(--ec-muted)]">{p.year}</span>
                    </a>
                  ))}
                </div>
              )}
            </div>
          </>
        )}
      </AnimatedDialog>
    </div>
  );
}
