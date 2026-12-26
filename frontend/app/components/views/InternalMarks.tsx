"use client";

import { useCallback, useMemo, useState } from "react";
import {
  Ban,
  BookOpen,
  CheckCircle2,
  Dices,
  FileCheck,
  FlaskConical,
  RotateCcw,
  SlidersHorizontal,
  Target,
} from "lucide-react";
import { getCourseColor } from "~/config/academic";
import {
  calculateCourseInternal,
  generatePlausiblePendingMarks,
  getEsePredictionEligibleCourses,
  isComponentAbsent,
  isComponentPending,
  isComponentSimulatable,
} from "~/lib/marks";
import { getInternalMarks } from "~/services";
import type { ComputedInternalSummary, InternalMarkCourseRecord, MarkComponent } from "~/types";
import { CourseBadge } from "@/components/ui/CourseBadge";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";

function fmtMark(val: number | null | undefined): string {
  if (val === null || val === undefined) return "*";
  return Number.isInteger(val) ? String(val) : String(Number(val.toFixed(2)));
}

function displayComponentLabel(comp: MarkComponent): string {
  if (comp.key === "T1") return "CA1";
  if (comp.key === "T2") return "CA2";
  if (comp.key === "T3") return "CA3";
  return comp.label;
}

export default function InternalMarksView() {
  const { dataVersion } = useAuth();
  const { prefs } = usePreferences();

  const [simulatedMarks, setSimulatedMarks] = useState<Record<string, Record<string, number>>>({});
  const [whatIfOpen, setWhatIfOpen] = useState(false);
  const [selectedPredictorCode, setSelectedPredictorCode] = useState<string>("");

  const marksReq = useAsyncData(async () => {
    const res = await getInternalMarks();
    const list = res.data?.courses ?? [];
    const pendingExists = list.some((c) =>
      c.components.some((comp) => isComponentPending(comp))
    );
    setSimulatedMarks(pendingExists ? generatePlausiblePendingMarks(list) : {});
    return res;
  }, [dataVersion]);

  const courses = useMemo(() => marksReq.data?.courses ?? [], [marksReq.data]);

  const isThreeCa = useMemo(
    () =>
      marksReq.data?.caPattern === "3ca" ||
      courses.some((c) => c.components.some((comp) => comp.key === "T3")),
    [marksReq.data?.caPattern, courses]
  );

  const hasAnyPending = useMemo(
    () =>
      courses.some((c) => c.components.some((comp) => isComponentPending(comp))),
    [courses]
  );

  const handleReroll = useCallback(() => {
    if (courses.length === 0) return;
    setSimulatedMarks(generatePlausiblePendingMarks(courses));
  }, [courses]);

  const updateSimValue = useCallback((courseCode: string, compKey: string, value: number) => {
    setSimulatedMarks((prev) => ({
      ...prev,
      [courseCode]: {
        ...(prev[courseCode] ?? {}),
        [compKey]: value,
      },
    }));
  }, []);

  const summaries = useMemo(() => {
    const map = new Map<string, ReturnType<typeof calculateCourseInternal>>();
    for (const course of courses) {
      map.set(
        course.courseCode,
        calculateCourseInternal(course, simulatedMarks[course.courseCode], {
          minEsePassMark: prefs.minEsePassMark,
        })
      );
    }
    return map;
  }, [courses, simulatedMarks, prefs.minEsePassMark]);

  const theoryCourses = useMemo(
    () => courses.filter((c) => c.category === "theory_at" || c.category === "theory_ap"),
    [courses]
  );
  const theoryRawMax = theoryCourses[0]?.rawMax ?? 50;
  const theoryConvertedMax = theoryCourses[0]?.convertedMax ?? 40;
  const labCourses = useMemo(() => courses.filter((c) => c.category === "lab"), [courses]);
  const caOnlyCourses = useMemo(
    () => courses.filter((c) => c.category === "ca_env" || c.category === "ca_eh"),
    [courses]
  );

  const predictorEligibleCourses = useMemo(
    () => getEsePredictionEligibleCourses(courses),
    [courses]
  );

  // Dynamic column list for Lab & CA-only tables
  const labColKeys = useMemo(() => {
    const seen = new Map<string, { key: string; label: string; max: number }>();
    for (const c of labCourses) {
      for (const comp of c.components) {
        if (!seen.has(comp.key)) {
          seen.set(comp.key, { key: comp.key, label: comp.label, max: comp.max });
        }
      }
    }
    return Array.from(seen.values());
  }, [labCourses]);

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Header */}
      <header className="flex flex-col lg:flex-row lg:items-end justify-between gap-4">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Assessments · {marksReq.data?.semesterLabel || "Current Semester"}
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <FileCheck className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Internal Marks
          </h1>
        </div>

        {!hasAnyPending && courses.length > 0 && (
          <button
            type="button"
            onClick={() => setWhatIfOpen((v) => !v)}
            className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer self-start lg:self-auto"
          >
            <SlidersHorizontal className="h-4 w-4 text-[var(--ec-accent)]" aria-hidden="true" />
            {whatIfOpen ? "Hide Simulator" : "Open What-If Simulator"}
          </button>
        )}
      </header>

      {marksReq.loading ? (
        <LoadingState label="Loading internal marks from synced portal snapshot..." rows={5} />
      ) : marksReq.error ? (
        <ErrorState
          title="Internal marks unavailable"
          message={marksReq.error}
          onRetry={marksReq.retry}
        />
      ) : marksReq.status === "not_published" || courses.length === 0 ? (
        <NotPublishedState
          title="Yet to be Published"
          description=""
        />
      ) : (
        <>
          {/* Pending / What-If Simulator */}
          {(hasAnyPending || whatIfOpen) && (
            <MarksSimulatorSection
              courses={courses}
              summaries={summaries}
              simulatedMarks={simulatedMarks}
              hasAnyPending={hasAnyPending}
              onReroll={handleReroll}
              onReset={() => setSimulatedMarks({})}
              onUpdateSimValue={updateSimValue}
            />
          )}

          {/* Section 1: Theory Courses — TABLE ONLY (Desktop AND Mobile, Sticky Course + Header) */}
          {theoryCourses.length > 0 && (
            <section aria-labelledby="theory-marks-heading" className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2
                  id="theory-marks-heading"
                  className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                >
                  <BookOpen className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
                  Theory Courses
                </h2>
              </div>

              <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-lg">
                <div className="overflow-x-auto max-h-[70vh] custom-scrollbar">
                  <table className={`w-full border-collapse ${isThreeCa ? "min-w-[900px]" : "min-w-[820px]"} ec-text-14`}>
                    <thead className="sticky top-0 z-20 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                      <tr className="font-mono ec-text-14 text-[var(--ec-muted)]">
                        <th className="sticky left-0 z-30 bg-[var(--ec-surface-elevated)] py-3 px-3 text-left font-bold text-[var(--ec-text)] border-r border-[var(--ec-border)] min-w-[155px] sm:min-w-[180px] max-w-[205px]">
                          Course
                        </th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">CA1</th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">CA2</th>
                        {isThreeCa && (
                          <th className="py-3 px-2 text-center whitespace-nowrap">CA3</th>
                        )}
                        <th className="py-3 px-2 text-center whitespace-nowrap text-[var(--ec-primary)]">
                          Total (CA)
                        </th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">AT1</th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">AT2</th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">MQ1</th>
                        <th className="py-3 px-2 text-center whitespace-nowrap">MQ2</th>
                        <th className="py-3 px-2 text-center whitespace-nowrap text-[var(--ec-primary)]">
                          Total (MQ)
                        </th>
                        <th className="py-3 px-2 text-center whitespace-nowrap text-[var(--ec-text)]">
                          Total (/{theoryRawMax})
                        </th>
                        <th className="py-3 px-3 text-right whitespace-nowrap text-[var(--ec-accent)]">
                          Total (/{theoryConvertedMax})
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {theoryCourses.map((course) => {
                        const sum = summaries.get(course.courseCode);
                        const sim = simulatedMarks[course.courseCode] ?? {};
                        const byKey: Record<string, MarkComponent> = Object.fromEntries(
                          course.components.map((c) => [c.key, c])
                        );
                        const isApCourse = course.category === "theory_ap" || Boolean(byKey.AP);

                        return (
                          <tr
                            key={course.courseCode}
                            className="ec-row-hover border-b last:border-b-0 border-[var(--ec-border)]/80"
                          >
                            {/* Sticky Course column */}
                            <td className="sticky left-0 z-10 bg-[var(--ec-surface)] py-3 px-3 border-r border-[var(--ec-border)]/80 max-w-[205px]">
                              <div className="flex flex-col gap-1">
                                <CourseBadge code={course.courseCode} size="xs" />
                                <span className="ec-text-14 font-semibold text-[var(--ec-text)] leading-snug">
                                  {course.courseName}
                                </span>
                              </div>
                            </td>

                            <TheoryCell
                              comp={byKey.T1}
                              simVal={sim.T1}
                              muted={isThreeCa && sum?.droppedTestKey === "T1"}
                            />
                            <TheoryCell
                              comp={byKey.T2}
                              simVal={sim.T2}
                              muted={isThreeCa && sum?.droppedTestKey === "T2"}
                            />
                            {isThreeCa && (
                              <TheoryCell
                                comp={byKey.T3}
                                simVal={sim.T3}
                                muted={sum?.droppedTestKey === "T3"}
                              />
                            )}

                            {/* Total (CA) */}
                            <td className="py-3 px-2 text-center font-mono font-semibold text-[var(--ec-primary)] whitespace-nowrap">
                              <div className="inline-flex items-center gap-1">
                                <span>{fmtMark(sum?.testTotal)}</span>
                                {sum?.usedRetest && (
                                  <span
                                    title="Best-two includes retest score"
                                    className="rounded px-1 py-0.5 text-[10px] font-bold bg-[var(--ec-accent)]/15 text-[var(--ec-accent)]"
                                  >
                                    RT
                                  </span>
                                )}
                              </div>
                            </td>

                            {/* AT1 & AT2 OR merged AP (/10) for 3-credit AP courses */}
                            {isApCourse ? (
                              <td
                                colSpan={2}
                                className="py-3 px-2 text-center font-mono whitespace-nowrap"
                              >
                                <div className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl border border-[var(--ec-primary)]/35 bg-[var(--ec-primary)]/10 px-2.5 py-1">
                                  <span className="ec-text-12 font-bold text-[var(--ec-primary)]">
                                    AP (/10):
                                  </span>
                                  <span className="font-bold text-[var(--ec-text)]">
                                    {byKey.AP && isComponentAbsent(byKey.AP) ? (
                                      <span className="text-[var(--ec-absent)]">Absent</span>
                                    ) : byKey.AP?.value !== null && byKey.AP?.value !== undefined ? (
                                      fmtMark(byKey.AP.value)
                                    ) : sim.AP !== undefined ? (
                                      `${fmtMark(sim.AP)}*`
                                    ) : (
                                      "*"
                                    )}
                                  </span>
                                </div>
                              </td>
                            ) : (
                              <>
                                <TheoryCell comp={byKey.AT1} simVal={sim.AT1} />
                                <TheoryCell comp={byKey.AT2} simVal={sim.AT2} />
                              </>
                            )}

                            <TheoryCell comp={byKey.MQ1} simVal={sim.MQ1} />
                            <TheoryCell comp={byKey.MQ2} simVal={sim.MQ2} />

                            {/* Total (MQ) */}
                            <td className="py-3 px-2 text-center font-mono font-semibold text-[var(--ec-primary)] whitespace-nowrap">
                              {fmtMark(sum?.mcqTotal)}
                            </td>

                            {/* Total (/50) */}
                            <td className="py-3 px-2 text-center font-mono font-bold text-[var(--ec-text)] whitespace-nowrap">
                              {sum?.rawTotal !== null && sum?.rawTotal !== undefined
                                ? sum.rawTotal.toFixed(2).replace(/\.00$/, "")
                                : "*"}
                            </td>

                            {/* Total (/40) */}
                            <td className="py-3 px-3 text-right font-mono whitespace-nowrap">
                              <div className="inline-flex items-center gap-1">
                                {sum?.usesSimulation && (
                                  <span className="rounded-full border border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/12 px-1.5 py-0.5 text-[10px] font-bold uppercase text-[var(--ec-accent)]">
                                    Sim
                                  </span>
                                )}
                                <span className="ec-text-16 font-extrabold text-[var(--ec-accent)]">
                                  {fmtMark(sum?.convertedTotal)}
                                </span>
                                <span className="ec-text-12 text-[var(--ec-muted)]">
                                  /{course.convertedMax}
                                </span>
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
          )}

          {/* Section 2: Practical Labs Table (Desktop & Mobile) */}
          {labCourses.length > 0 && (
            <section aria-labelledby="lab-marks-heading" className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2
                  id="lab-marks-heading"
                  className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                >
                  <FlaskConical className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
                  Practical Labs
                </h2>
              </div>

              <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-lg">
                <div className="overflow-x-auto custom-scrollbar">
                  <table className="w-full border-collapse min-w-[680px] ec-text-14">
                    <thead className="sticky top-0 z-20 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                      <tr className="font-mono ec-text-14 text-[var(--ec-muted)]">
                        <th className="sticky left-0 z-30 bg-[var(--ec-surface-elevated)] py-3.5 px-4 text-left font-bold text-[var(--ec-text)] border-r border-[var(--ec-border)] min-w-[210px]">
                          Course
                        </th>
                        {labColKeys.map((col) => (
                          <th key={col.key} className="py-3.5 px-3 text-center whitespace-nowrap">
                            {col.label} <span className="ec-text-12">/{col.max}</span>
                          </th>
                        ))}
                        <th className="py-3.5 px-3 text-center whitespace-nowrap text-[var(--ec-text)]">
                          Total (/50)
                        </th>
                        <th className="py-3.5 px-4 text-right whitespace-nowrap text-[var(--ec-accent)]">
                          Total (/60)
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {labCourses.map((course) => {
                        const sum = summaries.get(course.courseCode);
                        const byKey = Object.fromEntries(course.components.map((c) => [c.key, c]));
                        const sim = simulatedMarks[course.courseCode] ?? {};
                        return (
                          <tr
                            key={course.courseCode}
                            className="ec-row-hover border-b last:border-b-0 border-[var(--ec-border)]/80"
                          >
                            <td className="sticky left-0 z-10 bg-[var(--ec-surface)] py-3.5 px-4 border-r border-[var(--ec-border)]/80">
                              <div className="flex flex-col gap-1">
                                <CourseBadge code={course.courseCode} size="xs" />
                                <span className="ec-text-14 font-semibold text-[var(--ec-text)]">
                                  {course.courseName}
                                </span>
                              </div>
                            </td>
                            {labColKeys.map((col) => (
                              <TheoryCell
                                key={col.key}
                                comp={byKey[col.key]}
                                simVal={sim[col.key]}
                              />
                            ))}
                            <td className="py-3.5 px-3 text-center font-mono font-bold text-[var(--ec-text)]">
                              {fmtMark(sum?.rawTotal)}
                            </td>
                            <td className="py-3.5 px-4 text-right font-mono">
                              <span className="ec-text-16 font-extrabold text-[var(--ec-accent)]">
                                {fmtMark(sum?.convertedTotal)}
                              </span>
                              <span className="ec-text-12 text-[var(--ec-muted)]">/60</span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          )}

          {/* Section 3: CA-Only Courses Table (Desktop & Mobile) */}
          {caOnlyCourses.length > 0 && (
            <section aria-labelledby="ca-only-heading" className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 id="ca-only-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
                  CA-Only Courses
                </h2>
              </div>

              <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden shadow-lg">
                <div className="overflow-x-auto custom-scrollbar">
                  <table className="w-full border-collapse min-w-[600px] ec-text-14">
                    <thead className="sticky top-0 z-20 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                      <tr className="font-mono ec-text-14 text-[var(--ec-muted)]">
                        <th className="sticky left-0 z-30 bg-[var(--ec-surface-elevated)] py-3.5 px-4 text-left font-bold text-[var(--ec-text)] border-r border-[var(--ec-border)] min-w-[210px]">
                          Course
                        </th>
                        <th className="py-3.5 px-4 text-left">Components</th>
                        <th className="py-3.5 px-3 text-center whitespace-nowrap text-[var(--ec-text)]">
                          Total
                        </th>
                        <th className="py-3.5 px-4 text-right whitespace-nowrap text-[var(--ec-primary)]">
                          Converted
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {caOnlyCourses.map((course) => {
                        const sum = summaries.get(course.courseCode);
                        return (
                          <tr
                            key={course.courseCode}
                            className="ec-row-hover border-b last:border-b-0 border-[var(--ec-border)]/80"
                          >
                            <td className="sticky left-0 z-10 bg-[var(--ec-surface)] py-3.5 px-4 border-r border-[var(--ec-border)]/80">
                              <div className="flex flex-col gap-1">
                                <CourseBadge code={course.courseCode} size="xs" />
                                <span className="ec-text-14 font-semibold text-[var(--ec-text)]">
                                  {course.courseName}
                                </span>
                              </div>
                            </td>
                            <td className="py-3.5 px-4 font-mono">
                              <div className="flex flex-wrap gap-2">
                                {course.components.map((comp) => (
                                  <span
                                    key={comp.key}
                                    className="rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-14"
                                  >
                                    <span className="text-[var(--ec-muted)]">{comp.label}: </span>
                                    {isComponentAbsent(comp) ? (
                                      <strong className="text-[var(--ec-absent)]">Absent</strong>
                                    ) : (
                                      <>
                                        <strong className="text-[var(--ec-text)]">
                                          {fmtMark(comp.value)}
                                        </strong>
                                        <span className="text-[var(--ec-muted)]">/{comp.max}</span>
                                      </>
                                    )}
                                  </span>
                                ))}
                              </div>
                            </td>
                            <td className="py-3.5 px-3 text-center font-mono font-bold text-[var(--ec-text)]">
                              {fmtMark(sum?.rawTotal)}
                              <span className="ec-text-12 text-[var(--ec-muted)]">
                                /{course.rawMax}
                              </span>
                            </td>
                            <td className="py-3.5 px-4 text-right font-mono">
                              <span className="ec-text-16 font-extrabold text-[var(--ec-primary)]">
                                {fmtMark(sum?.convertedTotal)}
                              </span>
                              <span className="ec-text-12 text-[var(--ec-muted)]">
                                /{course.convertedMax}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          )}

          {/* Section 4: End-Semester Grade Target Calculator (Theory courses only) */}
          <RequiredEndSemesterMarksSection
            courses={predictorEligibleCourses}
            summaries={summaries}
            selectedCourseCode={selectedPredictorCode}
            onSelectCourse={setSelectedPredictorCode}
          />
        </>
      )}
    </div>
  );
}

export function RequiredEndSemesterMarksSection({
  courses,
  summaries,
  selectedCourseCode,
  onSelectCourse,
}: {
  courses: InternalMarkCourseRecord[];
  summaries: Map<string, ComputedInternalSummary>;
  selectedCourseCode: string;
  onSelectCourse: (code: string) => void;
}) {
  const eligibleCourses = getEsePredictionEligibleCourses(courses);
  if (eligibleCourses.length === 0) {
    return null;
  }

  const selectedCourse =
    eligibleCourses.find((c) => c.courseCode === selectedCourseCode) ?? eligibleCourses[0];
  const selectedSummary = selectedCourse ? summaries.get(selectedCourse.courseCode) : undefined;

  return (
    <section
      aria-labelledby="ese-predictor-heading"
      className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-5 sm:p-6 space-y-5"
    >
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <h2
          id="ese-predictor-heading"
          className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
        >
          <Target className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
          Required End-Semester Marks
        </h2>
      </div>

      {/* Course Selector Pills (Theory courses only) */}
      <div className="flex gap-2 overflow-x-auto no-scrollbar pb-1">
        {eligibleCourses.map((course) => {
          const active = selectedCourse?.courseCode === course.courseCode;
          const color = getCourseColor(course.courseCode);
          const sum = summaries.get(course.courseCode);
          return (
            <button
              key={course.courseCode}
              type="button"
              onClick={() => onSelectCourse(course.courseCode)}
              aria-pressed={active}
              className={`whitespace-nowrap px-3.5 py-2 rounded-xl border ec-text-14 font-semibold transition flex items-center gap-2 cursor-pointer shrink-0 ${
                active
                  ? "bg-[var(--ec-surface-elevated)] text-[var(--ec-text)]"
                  : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
              }`}
              style={
                active
                  ? {
                      borderColor: color.hex,
                      boxShadow: `0 0 18px -6px rgba(${color.rgb}, 0.65)`,
                    }
                  : undefined
              }
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: color.hex }}
                aria-hidden="true"
              />
              <span className="font-mono">{course.courseCode}</span>
              <span className="text-[var(--ec-muted)] font-mono">
                ({fmtMark(sum?.convertedTotal)}/{course.convertedMax})
              </span>
            </button>
          );
        })}
      </div>

      {/* Selected Course Requirements Grid (7 passing grades: S, A+, A, B+, B, C+, C) */}
      {selectedCourse && selectedSummary && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <CourseBadge code={selectedCourse.courseCode} size="sm" />
              <span className="ec-text-16 font-bold text-[var(--ec-text)]">
                {selectedCourse.courseName}
              </span>
              {selectedSummary.usesSimulation && (
                <span className="rounded-full border border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/12 px-2 py-0.5 ec-text-12 font-bold text-[var(--ec-accent)]">
                  Simulated
                </span>
              )}
            </div>
            <div className="font-mono ec-text-14 text-[var(--ec-muted)]">
              Internal:{" "}
              <strong className="text-[var(--ec-text)]">
                {fmtMark(selectedSummary.convertedTotal)}/{selectedCourse.convertedMax}
              </strong>
            </div>
          </div>

          {selectedSummary.gradeRequirements.length === 0 ? (
            <NotPublishedState
              title="Waiting for internal total"
              description="Fill pending (*) marks in the simulator above."
            />
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
              {selectedSummary.gradeRequirements.map((req) => (
                <div
                  key={req.grade}
                  className="ec-card ec-card-hover rounded-2xl p-4 flex flex-col justify-between gap-2.5"
                  style={
                    !req.achievable
                      ? {
                          borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
                          backgroundColor:
                            "color-mix(in srgb, var(--ec-absent) 8%, var(--ec-surface-elevated))",
                        }
                      : req.requiredEse !== null && req.requiredEse >= 85
                        ? {
                            borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                            backgroundColor:
                              "color-mix(in srgb, var(--ec-exemption) 8%, var(--ec-surface-elevated))",
                          }
                        : { backgroundColor: "var(--ec-surface-elevated)" }
                  }
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="ec-text-20 font-extrabold text-[var(--ec-text)]">
                      {req.grade}
                    </span>
                  </div>

                  {req.achievable && req.requiredEse !== null ? (
                    <div>
                      <div className="font-mono ec-text-28 font-extrabold text-[var(--ec-present)] leading-none">
                        {req.requiredEse}
                        <span className="ec-text-12 font-normal text-[var(--ec-muted)]">
                          /100
                        </span>
                      </div>
                      <div className="ec-text-12 text-[var(--ec-muted)] mt-1.5 flex items-center gap-1">
                        <CheckCircle2
                          className="h-3.5 w-3.5 text-[var(--ec-present)] shrink-0"
                          aria-hidden="true"
                        />
                        Achievable
                      </div>
                    </div>
                  ) : (
                    <div className="inline-flex items-center gap-1 ec-text-12 font-bold text-[var(--ec-absent)]">
                      <Ban className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      Not achievable
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export function MarksSimulatorSection({
  courses,
  summaries,
  simulatedMarks,
  hasAnyPending,
  onReroll,
  onReset,
  onUpdateSimValue,
}: {
  courses: InternalMarkCourseRecord[];
  summaries: Map<string, ComputedInternalSummary>;
  simulatedMarks: Record<string, Record<string, number>>;
  hasAnyPending: boolean;
  onReroll: () => void;
  onReset: () => void;
  onUpdateSimValue: (courseCode: string, compKey: string, value: number) => void;
}) {
  const cards = courses
    .filter((c) => (hasAnyPending ? c.components.some((comp) => isComponentPending(comp)) : c.hasEndSemesterExam))
    .map((course) => ({
      course,
      editableComps: course.components.filter((comp) =>
        isComponentSimulatable(comp, hasAnyPending)
      ),
    }))
    .filter((item) => item.editableComps.length > 0);

  if (cards.length === 0) return null;

  return (
    <section
      aria-labelledby="marks-sim-heading"
      className="rounded-3xl border p-5 space-y-4"
      style={{
        borderColor: "rgba(var(--ec-accent-rgb), 0.45)",
        background:
          "linear-gradient(135deg, rgba(var(--ec-accent-rgb), 0.12), var(--ec-surface) 55%, rgba(var(--ec-primary-rgb), 0.1))",
      }}
    >
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <span
            className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 ec-text-12 font-bold text-[var(--ec-accent)]"
            style={{
              borderColor: "rgba(var(--ec-accent-rgb), 0.5)",
              backgroundColor: "rgba(var(--ec-accent-rgb), 0.14)",
            }}
          >
            Simulated
          </span>
          <h2 id="marks-sim-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
            {hasAnyPending ? "Pending Marks Simulator" : "What-If Simulator"}
          </h2>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {hasAnyPending && (
            <button
              type="button"
              onClick={onReroll}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-accent)]/50 bg-[var(--ec-accent)]/15 px-3.5 py-2 ec-text-14 font-semibold text-[var(--ec-accent)] hover:bg-[var(--ec-accent)]/25 cursor-pointer"
            >
              <Dices className="h-4 w-4" aria-hidden="true" />
              Re-roll
            </button>
          )}
          {Object.keys(simulatedMarks).length > 0 && (
            <button
              type="button"
              onClick={onReset}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
            >
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
              Reset
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
        {cards.map(({ course, editableComps }) => {
          const sum = summaries.get(course.courseCode);
          return (
            <div
              key={course.courseCode}
              className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 space-y-3"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <CourseBadge code={course.courseCode} size="xs" />
                  <span className="ec-text-14 font-semibold text-[var(--ec-text)] truncate">
                    {course.courseName}
                  </span>
                </div>
                <span className="font-mono ec-text-14 font-bold text-[var(--ec-accent)] shrink-0">
                  {sum?.convertedTotal ?? "*"}/{course.convertedMax}
                </span>
              </div>

              <div className="space-y-2.5">
                {editableComps.map((comp) => {
                  const maxVal = comp.max > 0 ? comp.max : 30;
                  const val =
                    simulatedMarks[course.courseCode]?.[comp.key] ?? comp.value ?? 0;
                  return (
                    <label key={comp.key} className="block space-y-1 ec-text-12">
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[var(--ec-muted)]">
                          {displayComponentLabel(comp)}
                        </span>
                        <span className="font-mono font-bold text-[var(--ec-text)]">
                          {val} <span className="text-[var(--ec-muted)]">/{maxVal}</span>
                        </span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={maxVal}
                        step={0.5}
                        value={val}
                        onChange={(e) =>
                          onUpdateSimValue(
                            course.courseCode,
                            comp.key,
                            Number(e.target.value)
                          )
                        }
                        className="w-full accent-[var(--ec-accent)] cursor-pointer"
                      />
                    </label>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

export function TheoryCell({
  comp,
  simVal,
  muted = false,
}: {
  comp?: MarkComponent;
  simVal?: number;
  muted?: boolean;
}) {
  if (!comp) {
    return (
      <td className="py-3 px-2 text-center font-mono text-[var(--ec-muted)] whitespace-nowrap">—</td>
    );
  }

  if (isComponentAbsent(comp)) {
    return (
      <td className="py-3 px-2 text-center font-mono whitespace-nowrap">
        <span
          className="inline-flex items-center rounded-lg border px-2 py-0.5 ec-text-12 font-bold text-[var(--ec-absent)]"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
          }}
          title="Absent in assessment"
        >
          Absent
        </span>
      </td>
    );
  }

  const isPending = isComponentPending(comp);
  const isSimulated = simVal !== undefined && (isPending || simVal !== comp.value);

  if (isPending || isSimulated) {
    return (
      <td className="py-3 px-2 text-center font-mono whitespace-nowrap">
        {isSimulated ? (
          <span className="inline-flex flex-col items-center">
            <span className={`font-bold ${muted ? "text-[var(--ec-muted)]" : "text-[var(--ec-accent)]"}`}>
              {fmtMark(simVal)}
            </span>
            <span className="text-[10px] font-bold text-[var(--ec-exemption)]">Sim</span>
          </span>
        ) : (
          <span className="font-bold text-[var(--ec-exemption)]" title="Pending mark entry">
            *
          </span>
        )}
      </td>
    );
  }

  if (comp.value === null) {
    return (
      <td className="py-3 px-2 text-center font-mono text-[var(--ec-muted)] whitespace-nowrap">—</td>
    );
  }

  return (
    <td
      className={`py-3 px-2 text-center font-mono font-medium whitespace-nowrap ${
        muted ? "text-[var(--ec-muted)] line-through decoration-[var(--ec-muted)]/60" : "text-[var(--ec-text)]"
      }`}
    >
      {fmtMark(comp.value)}
    </td>
  );
}
