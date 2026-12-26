"use client";

import { useMemo, useState, useSyncExternalStore } from "react";
import {
  Award,
  BookOpenCheck,
  Calculator,
  GraduationCap,
  Plus,
  RotateCcw,
  Target,
  Trash2,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { GRADE_POINTS } from "~/config/academic";
import {
  buildSimulatedGpaProgression,
  calculateCgpa,
  calculateSgpa,
  calculateTargetCgpa,
  calculateTotalCredits,
} from "~/lib/results";
import { getCourses, getResults } from "~/services";
import type { EnrolledSemesterCourse, GradeLetter, HypotheticalSemester } from "~/types";
import CountUp from "@/components/reactbits/CountUp";
import { EmptyState, ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { AnimatedSelect } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";

const SELECTABLE_GRADES: GradeLetter[] = ["S", "A+", "A", "B+", "B", "C+", "C", "U"];

const GRADE_COLORS: Record<GradeLetter, string> = {
  S: "var(--ec-present)",
  "A+": "var(--ec-accent)",
  A: "var(--ec-primary)",
  "B+": "#A78BFA",
  B: "var(--ec-exemption)",
  "C+": "#FB923C",
  C: "var(--ec-muted)",
  U: "var(--ec-absent)",
  SA: "var(--ec-absent)",
  WC: "var(--ec-absent)",
};

const emptySubscribe = () => () => {};

export default function CgpaResultsView() {
  const { session, dataVersion } = useAuth();
  const { tokens, effectiveAnimation } = usePreferences();

  const resultsReq = useAsyncData(() => getResults(), [dataVersion]);
  const coursesReq = useAsyncData(() => getCourses(), [dataVersion]);
  const chartMounted = useSyncExternalStore(emptySubscribe, () => true, () => false);

  // Simulator state
  const [expectedGrades, setExpectedGrades] = useState<Record<string, GradeLetter>>({});
  const [futureSemesters, setFutureSemesters] = useState<HypotheticalSemester[]>([]);
  const [targetCgpaInput, setTargetCgpaInput] = useState<string>("9.20");
  const [remainingCreditsInput, setRemainingCreditsInput] = useState<string>("");

  const semesters = useMemo(() => resultsReq.data?.semesters ?? [], [resultsReq.data]);

  const currentUnpublishedSem = useMemo(
    () => semesters.find((s) => s.status === "not_published") ?? null,
    [semesters]
  );

  // Current credit-bearing courses (from grades endpoint enrolledCourses or courses endpoint)
  const currentEnrolledCourses = useMemo<EnrolledSemesterCourse[]>(() => {
    if (currentUnpublishedSem?.enrolledCourses && currentUnpublishedSem.enrolledCourses.length > 0) {
      return currentUnpublishedSem.enrolledCourses;
    }
    return (coursesReq.data?.courses ?? []).map((c) => ({
      courseCode: c.code,
      title: c.name,
      credits: c.credits,
      category: c.categoryCode,
      courseOption: c.courseOption,
    }));
  }, [currentUnpublishedSem, coursesReq.data]);

  const creditBearingCurrent = useMemo(
    () => currentEnrolledCourses.filter((c) => c.credits > 0),
    [currentEnrolledCourses]
  );

  const officialCgpa = useMemo(() => calculateCgpa(semesters), [semesters]);
  const officialCredits = useMemo(() => calculateTotalCredits(semesters), [semesters]);

  const sim = useMemo(
    () =>
      buildSimulatedGpaProgression(
        semesters,
        currentUnpublishedSem?.semesterNumber ?? null,
        currentEnrolledCourses,
        expectedGrades,
        futureSemesters
      ),
    [semesters, currentUnpublishedSem, currentEnrolledCourses, expectedGrades, futureSemesters]
  );

  const publishedPoints = useMemo(
    () => sim.points.filter((p) => !p.isSimulated),
    [sim.points]
  );

  const latestDelta = useMemo(() => {
    if (publishedPoints.length < 2) return null;
    const prev = publishedPoints[publishedPoints.length - 2].sgpa;
    const curr = publishedPoints[publishedPoints.length - 1].sgpa;
    return Math.round((curr - prev) * 100) / 100;
  }, [publishedPoints]);

  const defaultRemainingCredits = useMemo(() => {
    const currCr = creditBearingCurrent.reduce((a, c) => a + c.credits, 0);
    const futCr = futureSemesters.reduce((a, s) => a + (s.credits || 0), 0);
    return Math.max(1, currCr + futCr || 22);
  }, [creditBearingCurrent, futureSemesters]);

  const effectiveRemainingCredits =
    remainingCreditsInput.trim() !== ""
      ? Number(remainingCreditsInput) || 0
      : defaultRemainingCredits;

  const targetResult = useMemo(
    () =>
      calculateTargetCgpa(
        semesters,
        Math.min(10, Math.max(0, Number(targetCgpaInput) || 0)),
        effectiveRemainingCredits
      ),
    [semesters, targetCgpaInput, effectiveRemainingCredits]
  );

  const addFutureSemester = () => {
    const nextNum =
      (sim.points.length > 0 ? sim.points[sim.points.length - 1].semesterNumber : 0) + 1;
    setFutureSemesters((prev) => [
      ...prev,
      { id: `fut-${Date.now()}`, label: `Sem ${nextNum}`, credits: 22, sgpa: 9.0 },
    ]);
  };

  const resetSimulator = () => {
    setExpectedGrades({});
    setFutureSemesters([]);
  };

  const displayCgpa = sim.hasSimulation ? sim.projectedCgpa : officialCgpa;

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Page Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Assessments · {resultsReq.data?.studentName || session?.name || "Student"} (
            {resultsReq.data?.rollNumber || session?.rollNumber || ""})
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <GraduationCap className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            CGPA and End Semester Marks
          </h1>
        </div>
      </header>

      {resultsReq.loading ? (
        <LoadingState label="Loading semester results & GPA analytics..." rows={5} />
      ) : resultsReq.error ? (
        <ErrorState
          title="Results unavailable"
          message={resultsReq.error}
          onRetry={resultsReq.retry}
        />
      ) : semesters.length === 0 ? (
        <NotPublishedState
          title="Yet to be Published"
          description=""
        />
      ) : (
        <>
          {/* Summary KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
            <div
              className="ec-card ec-card-hover rounded-3xl p-5 flex flex-col justify-between gap-3"
              style={{
                borderColor: "rgba(var(--ec-primary-rgb), 0.48)",
                background:
                  "linear-gradient(135deg, rgba(var(--ec-primary-rgb), 0.16), var(--ec-surface) 60%, rgba(var(--ec-accent-rgb), 0.12))",
              }}
            >
              <div className="flex items-center justify-between">
                <span className="ec-text-12 font-mono uppercase tracking-wider text-[var(--ec-primary)] font-bold">
                  {sim.hasSimulation ? "Projected CGPA" : "Cumulative CGPA"}
                </span>
                <Award className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
              </div>
              <div className="flex items-baseline gap-2">
                <span className="font-mono ec-text-36 font-extrabold text-[var(--ec-text)]">
                  {displayCgpa !== null ? (
                    effectiveAnimation !== "off" ? (
                      <CountUp to={displayCgpa} decimals={2} duration={0.8} />
                    ) : (
                      displayCgpa.toFixed(2)
                    )
                  ) : (
                    "—"
                  )}
                </span>
                <span className="ec-text-12 font-mono text-[var(--ec-muted)]">/ 10.00</span>
              </div>
              <p className="ec-text-12 text-[var(--ec-muted)]">
                {sim.hasSimulation && officialCgpa !== null
                  ? `Official: ${officialCgpa.toFixed(2)} (${
                      displayCgpa !== null && displayCgpa - officialCgpa >= 0 ? "+" : ""
                    }${displayCgpa !== null ? (displayCgpa - officialCgpa).toFixed(2) : "0.00"})`
                  : `Across ${publishedPoints.length} published semester${publishedPoints.length === 1 ? "" : "s"}`}
              </p>
            </div>

            <div className="ec-card ec-card-hover rounded-3xl p-5 flex flex-col justify-between gap-3">
              <div className="flex items-center justify-between">
                <span className="ec-text-12 font-mono uppercase tracking-wider text-[var(--ec-muted)]">
                  {sim.hasSimulation ? "Projected Credits" : "Earned Credits"}
                </span>
                <BookOpenCheck className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
              </div>
              <div className="flex items-baseline gap-2">
                <span className="font-mono ec-text-36 font-extrabold text-[var(--ec-text)]">
                  {effectiveAnimation !== "off" ? (
                    <CountUp
                      to={sim.hasSimulation ? sim.projectedTotalCredits : officialCredits}
                      duration={0.8}
                    />
                  ) : sim.hasSimulation ? (
                    sim.projectedTotalCredits
                  ) : (
                    officialCredits
                  )}
                </span>
                <span className="ec-text-12 font-mono text-[var(--ec-muted)]">GPA credits</span>
              </div>
              <p className="ec-text-12 text-[var(--ec-muted)]">
                {publishedPoints.map((p) => `${p.label}: ${p.credits}cr`).join(" · ")}
              </p>
            </div>

            {publishedPoints.slice(-2).map((point, idx, arr) => (
              <div
                key={point.semesterNumber}
                className="ec-card ec-card-hover rounded-3xl p-5 flex flex-col justify-between gap-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="ec-text-12 font-mono uppercase tracking-wider text-[var(--ec-muted)]">
                    {point.label} SGPA
                  </span>
                  <span className="rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-0.5 ec-text-12 font-mono text-[var(--ec-muted)]">
                    {point.examSession}
                  </span>
                </div>
                <div className="flex items-baseline gap-2">
                  <span className="font-mono ec-text-36 font-extrabold text-[var(--ec-text)]">
                    {point.sgpa.toFixed(2)}
                  </span>
                  {idx === arr.length - 1 && latestDelta !== null && (
                    <span
                      className="inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 ec-text-12 font-mono font-bold"
                      style={{
                        color: latestDelta >= 0 ? "var(--ec-present)" : "var(--ec-absent)",
                        backgroundColor:
                          latestDelta >= 0
                            ? "color-mix(in srgb, var(--ec-present) 14%, transparent)"
                            : "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
                      }}
                    >
                      <TrendingUp className="h-3 w-3" aria-hidden="true" />
                      {latestDelta >= 0 ? `+${latestDelta.toFixed(2)}` : latestDelta.toFixed(2)}
                    </span>
                  )}
                </div>
                <p className="ec-text-12 text-[var(--ec-muted)]">
                  {point.credits} GPA credits · Running CGPA {point.cgpa.toFixed(2)}
                </p>
              </div>
            ))}
          </div>

          {/* Live SGPA vs CGPA Comparison Graph (Solid = Official, Dashed = Simulated) */}
          <section
            aria-labelledby="gpa-chart-heading"
            className="ec-card rounded-3xl p-5 sm:p-6 space-y-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 id="gpa-chart-heading" className="ec-text-20 font-bold text-[var(--ec-text)]">
                SGPA vs CGPA Progression
              </h2>
              {sim.hasSimulation && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/12 px-3 py-1 ec-text-12 font-bold text-[var(--ec-accent)]">
                  Simulated
                </span>
              )}
            </div>

            <div className="h-[280px] sm:h-[320px] w-full">
              {chartMounted && sim.points.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart
                    data={sim.points}
                    margin={{ top: 12, right: 20, left: -12, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke={tokens.border} vertical={false} />
                    <XAxis
                      dataKey="label"
                      stroke={tokens.muted}
                      tick={{ fill: tokens.text, fontSize: 12 }}
                      axisLine={{ stroke: tokens.border }}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[5, 10]}
                      ticks={[5, 6, 7, 8, 9, 10]}
                      stroke={tokens.muted}
                      tick={{ fill: tokens.muted, fontSize: 12 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      isAnimationActive={effectiveAnimation !== "off"}
                      animationDuration={effectiveAnimation === "reduced" ? 100 : 180}
                      cursor={{ fill: "rgba(var(--ec-primary-rgb), 0.08)" }}
                      contentStyle={{
                        backgroundColor: tokens.surface,
                        border: `1px solid ${tokens.border}`,
                        borderRadius: "14px",
                        color: tokens.text,
                        fontSize: "13px",
                      }}
                      formatter={(value, name) => [
                        typeof value === "number" ? value.toFixed(2) : String(value ?? ""),
                        String(name),
                      ]}
                    />
                    <Legend wrapperStyle={{ fontSize: "12px", paddingTop: "8px" }} />
                    <Bar
                      dataKey="actualSgpa"
                      name="Official SGPA"
                      fill={tokens.primary}
                      radius={[10, 10, 0, 0]}
                      maxBarSize={56}
                    />
                    <Bar
                      dataKey="simulatedSgpa"
                      name="Simulated SGPA"
                      fill={tokens.accent}
                      fillOpacity={0.35}
                      stroke={tokens.accent}
                      strokeWidth={2}
                      strokeDasharray="5 4"
                      radius={[10, 10, 0, 0]}
                      maxBarSize={56}
                    />
                    <Line
                      type="monotone"
                      dataKey="actualCgpa"
                      name="Official CGPA"
                      stroke={tokens.accent}
                      strokeWidth={3}
                      dot={{ r: 5, fill: tokens.accent, stroke: tokens.bg, strokeWidth: 2 }}
                      activeDot={{ r: 7 }}
                    />
                    <Line
                      type="monotone"
                      dataKey="simulatedCgpa"
                      name="Simulated CGPA"
                      stroke={tokens.accent}
                      strokeWidth={3}
                      strokeDasharray="6 5"
                      dot={{ r: 5, fill: tokens.surface, stroke: tokens.accent, strokeWidth: 2.5 }}
                      activeDot={{ r: 7 }}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-full rounded-2xl bg-[var(--ec-surface-elevated)] animate-pulse" />
              )}
            </div>
          </section>

          {/* Interactive CGPA Simulator + Target CGPA Calculator */}
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
            {/* Simulator Panel */}
            <section
              aria-labelledby="cgpa-sim-heading"
              className="xl:col-span-8 ec-card rounded-3xl p-5 sm:p-6 space-y-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2
                  id="cgpa-sim-heading"
                  className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                >
                  <Calculator className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
                  CGPA &amp; Future Semester Simulator
                </h2>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={addFutureSemester}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-14 font-semibold text-white hover:brightness-110 cursor-pointer"
                  >
                    <Plus className="h-4 w-4" />
                    Add Future Sem
                  </button>
                  {sim.hasSimulation && (
                    <button
                      type="button"
                      onClick={resetSimulator}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
                    >
                      <RotateCcw className="h-4 w-4" />
                      Reset
                    </button>
                  )}
                </div>
              </div>

              {/* Current Semester Expected Grade Pickers */}
              {creditBearingCurrent.length > 0 && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between ec-text-14">
                    <span className="font-bold text-[var(--ec-text)]">
                      {currentUnpublishedSem?.label || "Current Semester"} Expected Grades
                    </span>
                    {sim.projectedCurrentSgpa !== null && (
                      <span className="font-mono font-bold text-[var(--ec-accent)]">
                        Simulated SGPA: {sim.projectedCurrentSgpa.toFixed(2)}
                      </span>
                    )}
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {creditBearingCurrent.map((course) => {
                      const picked = expectedGrades[course.courseCode] ?? "";
                      return (
                        <div
                          key={course.courseCode}
                          className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-3 flex items-center justify-between gap-3"
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-2 font-mono ec-text-12">
                              <span className="font-bold text-[var(--ec-primary)]">
                                {course.courseCode}
                              </span>
                              <span className="text-[var(--ec-muted)]">{course.credits} cr</span>
                            </div>
                            <p className="ec-text-14 font-medium text-[var(--ec-text)] truncate">
                              {course.title}
                            </p>
                          </div>

                          <AnimatedSelect
                            ariaLabel={`Expected grade for ${course.title}`}
                            value={picked}
                            onChange={(val) => {
                              const v = val as GradeLetter | "";
                              setExpectedGrades((prev) => {
                                const next = { ...prev };
                                if (!v) delete next[course.courseCode];
                                else next[course.courseCode] = v;
                                return next;
                              });
                            }}
                            options={[
                              { value: "", label: "Grade…" },
                              ...SELECTABLE_GRADES.map((g) => ({ value: g, label: g })),
                            ]}
                            menuMinWidth={120}
                            className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 font-mono ec-text-14 font-bold text-[var(--ec-text)] focus:border-[var(--ec-primary)] focus:outline-none min-w-[104px] shrink-0"
                          />
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Hypothetical Future Semesters */}
              {futureSemesters.length > 0 && (
                <div className="space-y-2.5 pt-2 border-t border-[var(--ec-border)]">
                  <h3 className="ec-text-14 font-bold text-[var(--ec-text)]">
                    Hypothetical Future Semesters
                  </h3>
                  <div className="space-y-2">
                    {futureSemesters.map((fut) => (
                      <div
                        key={fut.id}
                        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3 flex flex-wrap items-center gap-3"
                      >
                        <input
                          type="text"
                          value={fut.label}
                          onChange={(e) =>
                            setFutureSemesters((prev) =>
                              prev.map((x) => (x.id === fut.id ? { ...x, label: e.target.value } : x))
                            )
                          }
                          aria-label="Semester label"
                          className="w-28 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-14 font-semibold text-[var(--ec-text)]"
                        />
                        <label className="inline-flex items-center gap-1.5 ec-text-14 text-[var(--ec-muted)]">
                          <span>Credits:</span>
                          <input
                            type="number"
                            min={1}
                            max={40}
                            value={fut.credits}
                            onChange={(e) =>
                              setFutureSemesters((prev) =>
                                prev.map((x) =>
                                  x.id === fut.id
                                    ? { ...x, credits: Math.max(1, Number(e.target.value) || 0) }
                                    : x
                                )
                              )
                            }
                            className="w-20 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1.5 font-mono ec-text-14 text-[var(--ec-text)]"
                          />
                        </label>
                        <label className="inline-flex items-center gap-1.5 ec-text-14 text-[var(--ec-muted)]">
                          <span>SGPA:</span>
                          <input
                            type="number"
                            min={0}
                            max={10}
                            step={0.05}
                            value={fut.sgpa}
                            onChange={(e) =>
                              setFutureSemesters((prev) =>
                                prev.map((x) =>
                                  x.id === fut.id
                                    ? {
                                        ...x,
                                        sgpa: Math.min(10, Math.max(0, Number(e.target.value) || 0)),
                                      }
                                    : x
                                )
                              )
                            }
                            className="w-24 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1.5 font-mono ec-text-14 text-[var(--ec-text)]"
                          />
                        </label>
                        <button
                          type="button"
                          onClick={() =>
                            setFutureSemesters((prev) => prev.filter((x) => x.id !== fut.id))
                          }
                          aria-label={`Remove ${fut.label}`}
                          className="ml-auto p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-absent)] hover:bg-[var(--ec-absent)]/12 cursor-pointer"
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {/* Target CGPA Calculator */}
            <section
              aria-labelledby="target-cgpa-heading"
              className="xl:col-span-4 ec-card rounded-3xl p-5 sm:p-6 flex flex-col justify-between gap-5"
            >
              <div className="space-y-4">
                <h2
                  id="target-cgpa-heading"
                  className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                >
                  <Target className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
                  Target CGPA Calculator
                </h2>

                <div className="space-y-3">
                  <label className="block space-y-1 ec-text-14">
                    <span className="font-semibold text-[var(--ec-text)]">Desired Target CGPA</span>
                    <input
                      type="number"
                      min={5}
                      max={10}
                      step={0.05}
                      value={targetCgpaInput}
                      onChange={(e) => setTargetCgpaInput(e.target.value)}
                      className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-16 font-bold text-[var(--ec-text)]"
                    />
                  </label>

                  <label className="block space-y-1 ec-text-14">
                    <span className="font-semibold text-[var(--ec-text)]">
                      Remaining GPA Credits
                    </span>
                    <input
                      type="number"
                      min={1}
                      max={200}
                      placeholder={String(defaultRemainingCredits)}
                      value={remainingCreditsInput}
                      onChange={(e) => setRemainingCreditsInput(e.target.value)}
                      className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-16 text-[var(--ec-text)]"
                    />
                  </label>
                </div>
              </div>

              <div
                className="rounded-2xl border p-4 space-y-2"
                style={{
                  borderColor: targetResult.achievable
                    ? "color-mix(in srgb, var(--ec-present) 45%, transparent)"
                    : "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
                  backgroundColor: targetResult.achievable
                    ? "color-mix(in srgb, var(--ec-present) 10%, var(--ec-surface-elevated))"
                    : "color-mix(in srgb, var(--ec-absent) 10%, var(--ec-surface-elevated))",
                }}
              >
                <div className="ec-text-12 font-mono uppercase tracking-wider text-[var(--ec-muted)]">
                  Required Average SGPA
                </div>
                <div
                  className="font-mono ec-text-36 font-extrabold"
                  style={{
                    color: targetResult.achievable ? "var(--ec-present)" : "var(--ec-absent)",
                  }}
                >
                  {targetResult.requiredSgpa !== null
                    ? targetResult.requiredSgpa.toFixed(2)
                    : "—"}
                  <span className="ec-text-14 font-normal text-[var(--ec-muted)]"> / 10</span>
                </div>
                <p className="ec-text-12 text-[var(--ec-muted)]">
                  {targetResult.alreadyAchieved
                    ? "Already achieved! Maintaining passing grades keeps you above target."
                    : targetResult.achievable
                      ? `Achievable across ${effectiveRemainingCredits} credits (max possible CGPA: ${targetResult.maxPossibleCgpa?.toFixed(2)}).`
                      : `Exceeds 10.00. Maximum possible CGPA with ${effectiveRemainingCredits} credits is ${targetResult.maxPossibleCgpa?.toFixed(2)}.`}
                </p>
              </div>
            </section>
          </div>

          {/* Semester-Wise Grade Sheets (all portal semesters) */}
          <div className="space-y-6">
            {semesters
              .slice()
              .sort((a, b) => b.semesterNumber - a.semesterNumber)
              .map((sem) => {
                const semSgpa = calculateSgpa(sem.courses);
                const semCredits = sem.courses.reduce(
                  (acc, c) => acc + (c.credits > 0 ? c.credits : 0),
                  0
                );

                return (
                  <section
                    key={sem.semesterNumber}
                    aria-labelledby={`sem-${sem.semesterNumber}-heading`}
                    className="ec-card rounded-3xl p-5 sm:p-6 space-y-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <h2
                        id={`sem-${sem.semesterNumber}-heading`}
                        className="ec-text-20 font-bold text-[var(--ec-text)]"
                      >
                        {sem.label}{" "}
                        <span className="ec-text-14 font-mono font-normal text-[var(--ec-muted)]">
                          ({sem.examSession})
                        </span>
                      </h2>

                      {sem.status === "published" && semSgpa !== null && (
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-1 font-mono ec-text-12 text-[var(--ec-muted)]">
                            {semCredits} GPA credits
                          </span>
                          <span
                            className="rounded-xl border px-3 py-1 font-mono ec-text-14 font-bold text-[var(--ec-accent)]"
                            style={{
                              borderColor: "rgba(var(--ec-accent-rgb), 0.45)",
                              backgroundColor: "rgba(var(--ec-accent-rgb), 0.12)",
                            }}
                          >
                            SGPA {semSgpa.toFixed(2)}
                          </span>
                        </div>
                      )}
                    </div>

                    {sem.status === "not_published" ? (
                      <NotPublishedState
                        title="Yet to be Published"
                        description=""
                      />
                    ) : sem.courses.length === 0 ? (
                      <EmptyState
                        title="No course grades listed"
                        description="No graded courses were returned for this semester."
                      />
                    ) : (
                      <div className="rounded-2xl border border-[var(--ec-border)] overflow-hidden">
                        <div className="overflow-x-auto custom-scrollbar">
                          <table className="w-full border-collapse min-w-[600px] ec-text-14">
                            <thead className="bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)]">
                              <tr className="font-mono ec-text-14 text-[var(--ec-muted)]">
                                <th className="sticky left-0 z-10 bg-[var(--ec-surface-elevated)] py-3 px-4 text-left">
                                  Code
                                </th>
                                <th className="py-3 px-4 text-left">Course Title</th>
                                <th className="py-3 px-4 text-center">Credits</th>
                                <th className="py-3 px-4 text-center">Grade</th>
                                <th className="py-3 px-4 text-right">Grade Point</th>
                              </tr>
                            </thead>
                            <tbody>
                              {sem.courses.map((course) => {
                                const gColor = GRADE_COLORS[course.grade] ?? "var(--ec-muted)";
                                const pts = GRADE_POINTS[course.grade] ?? course.gradePoint;
                                return (
                                  <tr
                                    key={course.courseCode}
                                    className="ec-row-hover border-b last:border-b-0 border-[var(--ec-border)]/75"
                                  >
                                    <td className="sticky left-0 z-10 bg-[var(--ec-surface)] py-3 px-4 font-mono font-bold text-[var(--ec-primary)]">
                                      {course.courseCode}
                                    </td>
                                    <td className="py-3 px-4 font-medium text-[var(--ec-text)]">
                                      <span>{course.title}</span>
                                      {course.credits === 0 && (
                                        <span className="ml-2 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2 py-0.5 ec-text-12 font-mono text-[var(--ec-muted)]">
                                          Non-GPA
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-3 px-4 text-center font-mono text-[var(--ec-muted)]">
                                      {course.credits}
                                    </td>
                                    <td className="py-3 px-4 text-center">
                                      <span
                                        className="inline-flex items-center justify-center min-w-[2.5rem] rounded-lg border px-2 py-0.5 font-mono ec-text-14 font-bold"
                                        style={{
                                          color: gColor,
                                          borderColor: `color-mix(in srgb, ${gColor} 45%, transparent)`,
                                          backgroundColor: `color-mix(in srgb, ${gColor} 14%, transparent)`,
                                        }}
                                      >
                                        {course.grade}
                                      </span>
                                    </td>
                                    <td className="py-3 px-4 text-right font-mono font-bold text-[var(--ec-text)]">
                                      {pts}
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </section>
                );
              })}
          </div>
        </>
      )}
    </div>
  );
}
