"use client";

import { useMemo, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  ExternalLink,
  FileText,
  FlaskConical,
  GraduationCap,
  Landmark,
  Layers,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { getCourseColor } from "~/config/academic";
import { ApiError, checkCoursePlanPdf, getCoursePlanPdfUrl, getCourses } from "~/services";
import type { CourseKind, CoursePlanStatus, EnrolledCourse } from "~/types";
import SpotlightCard from "@/components/reactbits/SpotlightCard";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";
import { ReauthModal } from "@/components/ui/ReauthModal";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

type FilterKind = "All" | "Theory" | "Practicals" | "Mandatory / CA-Only";

function kindLabel(kind: CourseKind): Exclude<FilterKind, "All"> {
  if (kind === "lab") return "Practicals";
  if (kind === "ca_only") return "Mandatory / CA-Only";
  return "Theory";
}

const KIND_ICON: Record<Exclude<FilterKind, "All">, React.ElementType> = {
  Theory: BookOpen,
  Practicals: FlaskConical,
  "Mandatory / CA-Only": Landmark,
};

export default function Course() {
  const { session, dataVersion } = useAuth();
  const coursesReq = useAsyncData(() => getCourses(), [dataVersion]);

  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<FilterKind>("All");
  const [selectedCourse, setSelectedCourse] = useState<EnrolledCourse | null>(null);
  const [planOverrides, setPlanOverrides] = useState<{
    version: number;
    map: Record<string, CoursePlanStatus>;
  }>({ version: dataVersion, map: {} });
  const [retryingCode, setRetryingCode] = useState<string | null>(null);
  const [reauthCourseCode, setReauthCourseCode] = useState<string | null>(null);

  const activeOverrides = planOverrides.version === dataVersion ? planOverrides.map : {};

  const setCoursePlanOverride = (courseCode: string, status: CoursePlanStatus) => {
    setPlanOverrides((prev) => ({
      version: dataVersion,
      map: {
        ...(prev.version === dataVersion ? prev.map : {}),
        [courseCode]: status,
      },
    }));
  };

  const resolvePlanStatus = (course: EnrolledCourse): CoursePlanStatus =>
    activeOverrides[course.code] ??
    course.coursePlanStatus ??
    (course.hasCoursePlanPdf ? "available" : "missing");

  const handleRetryCoursePlan = async (courseCode: string) => {
    setRetryingCode(courseCode);
    try {
      const res = await checkCoursePlanPdf(courseCode);
      setCoursePlanOverride(courseCode, res.coursePlanStatus);
      setSelectedCourse((curr) =>
        curr && curr.code === courseCode
          ? {
              ...curr,
              coursePlanStatus: res.coursePlanStatus,
              hasCoursePlanPdf: res.hasCoursePlanPdf,
            }
          : curr
      );
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 401 &&
        (err.code === "reauth_required" || err.code === "password_changed")
      ) {
        setReauthCourseCode(courseCode);
      } else {
        setCoursePlanOverride(courseCode, "check_failed");
      }
    } finally {
      setRetryingCode(null);
    }
  };

  const courses = useMemo(() => coursesReq.data?.courses ?? [], [coursesReq.data]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return courses.filter((c) => {
      const matchesFilter = filter === "All" || kindLabel(c.kind) === filter;
      const matchesSearch =
        !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase().includes(q);
      return matchesFilter && matchesSearch;
    });
  }, [courses, search, filter]);

  const totalCredits = coursesReq.data?.totalCredits ?? 0;

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-[var(--ec-muted)] ec-text-12 font-mono uppercase tracking-widest mb-1">
            <Layers className="h-3.5 w-3.5 text-[var(--ec-primary)]" aria-hidden="true" />
            Study · Current Enrollment
          </div>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)]">Courses</h1>
        </div>
        <div className="flex items-center gap-2.5 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2.5 self-start">
          <GraduationCap className="h-5 w-5 text-[var(--ec-present)]" aria-hidden="true" />
          <div className="ec-text-14">
            <span className="font-mono font-bold text-[var(--ec-text)]">{totalCredits}</span>
            <span className="text-[var(--ec-muted)]">
              {" "}
              total credits · {courses.length} courses
            </span>
          </div>
        </div>
      </header>

      {/* Search & Filter */}
      <div className="space-y-3">
        <div className="relative">
          <Search className="h-4 w-4 absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--ec-muted)]" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search course name or code..."
            className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] pl-10 pr-4 py-3 ec-text-14 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none transition"
          />
        </div>

        <div className="flex gap-2 overflow-x-auto no-scrollbar">
          {(["All", "Theory", "Practicals", "Mandatory / CA-Only"] as FilterKind[]).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`whitespace-nowrap px-4 py-1.5 rounded-full ec-text-12 font-semibold border transition shrink-0 cursor-pointer ${
                filter === f
                  ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white"
                  : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
              }`}
            >
              {f}
            </button>
          ))}
        </div>
      </div>

      {coursesReq.loading ? (
        <LoadingState label="Loading enrolled courses..." rows={4} />
      ) : coursesReq.error ? (
        <ErrorState
          title="Courses unavailable"
          message={coursesReq.error}
          onRetry={coursesReq.retry}
        />
      ) : courses.length === 0 ? (
        <NotPublishedState
          title="Courses not yet published"
          description="No currently enrolled courses were returned by the portal."
        />
      ) : filtered.length === 0 ? (
        <div className="text-center py-14 text-[var(--ec-muted)] ec-text-14">
          No courses match your search filter.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {filtered.map((c) => {
            const color = getCourseColor(c.code);
            const label = kindLabel(c.kind);
            const Icon = KIND_ICON[label];
            return (
              <SpotlightCard
                key={c.code}
                spotlightColor={`rgba(${color.rgb}, 0.18)` as `rgba(${number}, ${number}, ${number}, ${number})`}
                className="ec-card ec-card-hover !p-5 rounded-2xl cursor-pointer text-left"
              >
                <button
                  type="button"
                  onClick={() => setSelectedCourse(c)}
                  className="w-full text-left flex flex-col gap-3 cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <CourseBadge code={c.code} size="sm" />
                    <div
                      className="h-9 w-9 rounded-xl flex items-center justify-center shrink-0"
                      style={{ backgroundColor: color.badgeBg, color: color.hex }}
                    >
                      <Icon className="h-4 w-4" aria-hidden="true" />
                    </div>
                  </div>

                  <h2 className="ec-text-20 font-bold text-[var(--ec-text)] leading-snug">
                    {c.name}
                  </h2>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <span className="px-2.5 py-1 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] ec-text-12 font-semibold text-[var(--ec-muted)]">
                      {label}
                    </span>
                    {c.categoryCode && (
                      <span className="px-2.5 py-1 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] font-mono ec-text-12 text-[var(--ec-muted)]">
                        {c.categoryCode}
                      </span>
                    )}
                    <span className="font-mono ec-text-14 font-bold text-[var(--ec-present)] ml-auto">
                      {c.credits} cr
                    </span>
                  </div>
                </button>
              </SpotlightCard>
            );
          })}
        </div>
      )}

      {/* Course Detail Modal */}
      <AnimatedDialog
        open={selectedCourse !== null}
        onClose={() => setSelectedCourse(null)}
        ariaLabel={selectedCourse?.name ?? "Course details"}
        desktopVariant="modal"
        backdropClassName="bg-black/70"
        panelClassName="w-full max-w-lg rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-2xl"
      >
        {selectedCourse && (
          <>
            <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--ec-border)]">
              <div className="min-w-0 space-y-1">
                <CourseBadge code={selectedCourse.code} size="sm" />
                <h3 className="ec-text-20 font-bold text-[var(--ec-text)] truncate">
                  {selectedCourse.name}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSelectedCourse(null)}
                aria-label="Close"
                className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="p-5 space-y-4">
              <dl className="grid grid-cols-2 gap-3 ec-text-14">
                <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3">
                  <dt className="ec-text-12 text-[var(--ec-muted)]">Credits</dt>
                  <dd className="font-mono font-bold text-[var(--ec-text)] mt-0.5">
                    {selectedCourse.credits}
                  </dd>
                </div>
                <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3">
                  <dt className="ec-text-12 text-[var(--ec-muted)]">Category</dt>
                  <dd className="font-mono font-bold text-[var(--ec-text)] mt-0.5">
                    {selectedCourse.categoryCode || kindLabel(selectedCourse.kind)}
                  </dd>
                </div>
                <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3">
                  <dt className="ec-text-12 text-[var(--ec-muted)]">Course Option</dt>
                  <dd className="font-semibold text-[var(--ec-text)] mt-0.5">
                    {selectedCourse.courseOption || "Regular"}
                  </dd>
                </div>
                <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3">
                  <dt className="ec-text-12 text-[var(--ec-muted)]">Semester</dt>
                  <dd className="font-mono font-bold text-[var(--ec-text)] mt-0.5">
                    {selectedCourse.semester ?? "Current"}
                  </dd>
                </div>
              </dl>

              {(() => {
                const planStatus = resolvePlanStatus(selectedCourse);
                const isRetrying = retryingCode === selectedCourse.code;
                if (planStatus === "available") {
                  return (
                    <a
                      href={getCoursePlanPdfUrl(selectedCourse.code)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="w-full inline-flex items-center justify-center gap-2 rounded-2xl bg-[var(--ec-primary)] px-5 py-3 ec-text-14 font-bold text-white hover:brightness-110 transition"
                    >
                      <FileText className="h-4 w-4" aria-hidden="true" />
                      Open Official Course Plan PDF
                      <ExternalLink className="h-4 w-4" aria-hidden="true" />
                    </a>
                  );
                }
                if (planStatus === "check_failed") {
                  return (
                    <div
                      role="status"
                      className="rounded-2xl border px-4 py-3 flex items-center justify-between gap-3"
                      style={{
                        borderColor: "color-mix(in srgb, var(--ec-exemption) 40%, transparent)",
                        backgroundColor: "color-mix(in srgb, var(--ec-exemption) 10%, transparent)",
                      }}
                    >
                      <span className="inline-flex items-center gap-2 ec-text-14 font-medium text-[var(--ec-text)]">
                        <AlertTriangle
                          className="h-4 w-4 text-[var(--ec-exemption)] shrink-0"
                          aria-hidden="true"
                        />
                        Couldn&apos;t check.
                      </span>
                      <button
                        type="button"
                        disabled={isRetrying}
                        onClick={() => void handleRetryCoursePlan(selectedCourse.code)}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-1.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] hover:text-[var(--ec-primary)] disabled:opacity-60 transition cursor-pointer shrink-0"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${isRetrying ? "animate-spin" : ""}`}
                          aria-hidden="true"
                        />
                        {isRetrying ? "Checking…" : "Retry"}
                      </button>
                    </div>
                  );
                }
                return (
                  <p className="ec-text-14 text-[var(--ec-muted)] text-center py-2">
                    Course plan not yet uploaded
                  </p>
                );
              })()}
            </div>
          </>
        )}
      </AnimatedDialog>

      <ReauthModal
        open={reauthCourseCode !== null}
        rollNumber={session?.rollNumber ?? ""}
        onClose={() => setReauthCourseCode(null)}
        onSuccess={() => {
          const code = reauthCourseCode;
          setReauthCourseCode(null);
          if (code) {
            void handleRetryCoursePlan(code);
          }
        }}
      />
    </div>
  );
}
