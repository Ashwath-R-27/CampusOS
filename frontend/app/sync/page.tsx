"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock3,
  Database,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { getSyncContent, getSyncStreamUrl, retrySyncStep } from "~/services";
import type { SyncCompletePayload, SyncContentResponse, SyncStepInfo } from "~/types";
import { AmbientBackground } from "@/components/ui/AmbientBackground";
import GradientText from "@/components/reactbits/GradientText";
import { SyncWaitZone } from "@/components/sync/SyncWaitZone";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";

const INITIAL_STEPS: SyncStepInfo[] = [
  { key: "profile", label: "Profile & Photo", state: "pending" },
  { key: "grades", label: "Semester Grades & CGPA", state: "pending" },
  { key: "courses", label: "Courses & Credits", state: "pending" },
  { key: "timetable", label: "Weekly Timetable", state: "pending" },
  { key: "internal_marks", label: "Internal / CA Marks", state: "pending" },
  { key: "ca_timetable", label: "CA Test Timetable", state: "pending" },
  { key: "exam_timetable", label: "Semester Exam Timetable", state: "pending" },
  { key: "seating", label: "Exam Hall Seating", state: "pending" },
  { key: "attendance", label: "Attendance Standing", state: "pending" },
  { key: "holidays", label: "Academic Schedule & Holidays", state: "pending" },
];

function formatLastSyncedIst(iso: string | null | undefined): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export default function SyncPage() {
  const router = useRouter();
  const { session, loading: authLoading, refreshSession, bumpDataVersion } = useAuth();
  const { tokens } = usePreferences();

  const [steps, setSteps] = useState<SyncStepInfo[]>(INITIAL_STEPS);
  const [complete, setComplete] = useState<SyncCompletePayload | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [throttleWait, setThrottleWait] = useState<number>(0);
  const [retryingKey, setRetryingKey] = useState<string | null>(null);
  const [syncContent, setSyncContent] = useState<SyncContentResponse | null>(null);
  const [profileDeptName, setProfileDeptName] = useState<string | null>(null);
  const esRef = useRef<EventSource | null>(null);

  const profileStep = useMemo(() => steps.find((s) => s.key === "profile"), [steps]);
  const profileReady =
    profileStep?.state === "done" ||
    profileStep?.state === "not_published" ||
    profileStep?.state === "error" ||
    complete !== null;

  const isThrottled = throttleWait > 0;

  useEffect(() => {
    if (!isThrottled) return;
    const id = window.setInterval(() => {
      setThrottleWait((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [isThrottled]);

  const startStream = useCallback(() => {
    esRef.current?.close();
    setStreamError(null);
    setComplete(null);
    setThrottleWait(0);
    setSyncContent(null);
    setProfileDeptName(null);
    setSteps(INITIAL_STEPS);

    const es = new EventSource(getSyncStreamUrl(), { withCredentials: true });
    esRef.current = es;

    es.addEventListener("sync_init", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          steps: Array<{ key: string; label: string }>;
        };
        if (Array.isArray(data.steps) && data.steps.length > 0) {
          setSteps(data.steps.map((s) => ({ key: s.key, label: s.label, state: "pending" })));
        }
      } catch {
        // Ignore malformed init
      }
    });

    es.addEventListener("step_update", (ev) => {
      try {
        const update = JSON.parse((ev as MessageEvent).data) as SyncStepInfo;
        if (update.key === "profile" && update.departmentName) {
          setProfileDeptName(update.departmentName);
        }
        setSteps((prev) =>
          prev.map((s) =>
            s.key === update.key
              ? {
                  ...s,
                  label: update.label || s.label,
                  state: update.state,
                  status: update.status,
                  message: update.message,
                  departmentCode: update.departmentCode ?? s.departmentCode,
                  departmentName: update.departmentName ?? s.departmentName,
                }
              : s
          )
        );
      } catch {
        // Ignore
      }
    });

    es.addEventListener("sync_complete", (ev) => {
      try {
        const payload = JSON.parse((ev as MessageEvent).data) as SyncCompletePayload;
        setComplete(payload);
        bumpDataVersion();
        void refreshSession();
      } catch {
        // Ignore
      } finally {
        es.close();
      }
    });

    es.addEventListener("sync_error", (ev) => {
      es.close();
      try {
        const err = JSON.parse((ev as MessageEvent).data) as {
          code?: string;
          message?: string;
          retryAfter?: number;
        };
        if (err?.retryAfter && err.retryAfter > 0) {
          setThrottleWait(err.retryAfter);
        }
        setStreamError(
          err?.message ||
            "The college portal is slow or unavailable right now. Your cached data remains available."
        );
      } catch {
        setStreamError(
          "The college portal is slow or unavailable right now. Your cached data remains available."
        );
      }
    });

    es.onerror = () => {
      es.close();
      setComplete((curr) => {
        if (!curr) {
          setStreamError((prev) =>
            prev ||
            "Unable to reach the live portal right now. If you have synced before, you can view your cached dashboard below."
          );
        }
        return curr;
      });
    };
  }, [bumpDataVersion, refreshSession]);

  useEffect(() => {
    if (authLoading) return;
    if (!session?.authenticated) {
      router.replace("/");
      return;
    }
    if (session.isDemo) {
      router.replace("/dashboard");
      return;
    }
    startStream();
    return () => {
      esRef.current?.close();
    };
  }, [authLoading, session?.authenticated, session?.isDemo, router, startStream]);

  // Fetch department-tailored quiz/tips/game content ONLY after profile step completes.
  useEffect(() => {
    if (!profileReady || !session?.authenticated) return;
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const loadContent = (attempt: number) => {
      getSyncContent()
        .then((res) => {
          if (cancelled) return;
          setSyncContent(res);
          if (res.cacheStatus === "generating" && attempt < 2) {
            retryTimer = setTimeout(() => loadContent(attempt + 1), attempt === 0 ? 3500 : 5000);
          }
        })
        .catch(() => {
          // Built-in general fallback renders automatically in SyncWaitZone
        });
    };

    loadContent(0);
    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [profileReady, session?.authenticated]);

  const handleRetryStep = async (key: string) => {
    setRetryingKey(key);
    setSteps((prev) =>
      prev.map((s) => (s.key === key ? { ...s, state: "running", message: null } : s))
    );
    try {
      const updated = await retrySyncStep(key);
      setSteps((prev) =>
        prev.map((s) =>
          s.key === key
            ? {
                ...s,
                state: updated.state,
                status: updated.status,
                message: updated.message,
              }
            : s
        )
      );
      bumpDataVersion();
      await refreshSession();
    } catch (err) {
      setSteps((prev) =>
        prev.map((s) =>
          s.key === key
            ? {
                ...s,
                state: "error",
                message: err instanceof Error ? err.message : "Retry failed.",
              }
            : s
        )
      );
    } finally {
      setRetryingKey(null);
    }
  };

  const completedCount = useMemo(
    () =>
      steps.filter((s) => s.state === "done" || s.state === "not_published" || s.state === "error")
        .length,
    [steps]
  );
  const failedSteps = useMemo(() => steps.filter((s) => s.state === "error"), [steps]);
  const progressPct = Math.round((completedCount / Math.max(1, steps.length)) * 100);
  const isFinished = complete !== null || completedCount === steps.length;
  const cachedTimestamp = formatLastSyncedIst(session?.lastSyncedAt);

  return (
    <div className="relative min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] overflow-x-hidden">
      <AmbientBackground intensity={0.28} />

      <div className="relative z-10 max-w-6xl mx-auto px-4 sm:px-6 py-8 sm:py-12 space-y-6">
        {/* Top Banner */}
        <header className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-2 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1 ec-text-12 font-mono text-[var(--ec-muted)]">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--ec-accent)]" aria-hidden="true" />
              Live Read-Only Portal Sync · {session?.rollNumber ?? "…"}
            </div>
            <h1 className="ec-text-36 font-extrabold">
              <GradientText
                colors={[tokens.primary, tokens.accent, tokens.primary]}
                animationSpeed={6}
              >
                {isFinished
                  ? "Your CampusOS Is Ready"
                  : "Syncing Your Portal Data"}
              </GradientText>
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {session?.hasSyncedData && !isFinished && (
              <button
                type="button"
                onClick={() => router.push("/dashboard")}
                className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-3 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer"
              >
                <Database className="h-4 w-4 text-[var(--ec-accent)]" aria-hidden="true" />
                View Cached Data
              </button>
            )}
            {isFinished && (
              <button
                type="button"
                onClick={() => router.push("/dashboard")}
                className="inline-flex items-center gap-2 rounded-2xl px-6 py-3.5 ec-text-16 font-bold text-white shadow-lg transition hover:brightness-110 active:scale-[0.98] cursor-pointer"
                style={{
                  background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
                }}
              >
                {failedSteps.length > 0 ? "Continue to dashboard" : "Enter dashboard"}
                <ArrowRight className="h-5 w-5" aria-hidden="true" />
              </button>
            )}
          </div>
        </header>

        {/* Genuine Progress Bar */}
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 space-y-2.5">
          <div className="flex items-center justify-between ec-text-14">
            <span className="font-semibold text-[var(--ec-text)]">
              {isFinished
                ? `Completed ${completedCount} of ${steps.length} datasets`
                : `Synced ${completedCount} of ${steps.length} datasets`}
            </span>
            <span className="font-mono font-bold text-[var(--ec-primary)]">{progressPct}%</span>
          </div>
          <div className="h-2.5 w-full rounded-full bg-[var(--ec-surface-elevated)] overflow-hidden">
            <div
              className="h-full rounded-full transition-all duration-300"
              style={{
                width: `${progressPct}%`,
                background: `linear-gradient(90deg, var(--ec-primary), var(--ec-accent))`,
              }}
            />
          </div>
          {complete && complete.prunedSimulationsCount > 0 && (
            <p className="ec-text-12 text-[var(--ec-accent)]">
              Automatically pruned {complete.prunedSimulationsCount} simulated attendance mark(s) now
              covered by official portal dates.
            </p>
          )}
        </div>

        {streamError && (
          <div
            role="alert"
            className="rounded-2xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
            }}
          >
            <div className="flex items-start gap-2.5 ec-text-14">
              <AlertTriangle className="h-5 w-5 text-[var(--ec-absent)] shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-semibold text-[var(--ec-text)]">{streamError}</p>
                {throttleWait > 0 && (
                  <p className="ec-text-12 font-mono text-[var(--ec-exemption)]">
                    Portal cooldown remaining: {throttleWait}s
                  </p>
                )}
                {session?.hasSyncedData && cachedTimestamp && (
                  <p className="ec-text-12 text-[var(--ec-muted)]">
                    Your last synced snapshot from <span className="font-mono">{cachedTimestamp} IST</span> is safe and ready to browse.
                  </p>
                )}
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={throttleWait > 0}
                onClick={startStream}
                className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold hover:border-[var(--ec-primary)] disabled:opacity-50 cursor-pointer"
              >
                {throttleWait > 0 ? `Wait ${throttleWait}s` : "Retry Sync"}
              </button>
              {session?.hasSyncedData && (
                <button
                  type="button"
                  onClick={() => router.push("/dashboard")}
                  className="rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-14 font-semibold text-white cursor-pointer"
                >
                  Open Cached Dashboard
                </button>
              )}
            </div>
          </div>
        )}

        {/* Two-column layout: Live Checklist + Wait-Time Activity Zone */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Step List */}
          <section
            aria-label="Dataset sync checklist"
            className="lg:col-span-5 rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-5 space-y-2.5"
          >
            <div className="flex items-center justify-between mb-1">
              <h2 className="ec-text-20 font-bold text-[var(--ec-text)]">Portal Datasets</h2>
            </div>

            <ul className="space-y-2">
              {steps.map((step) => {
                const isRetrying = retryingKey === step.key;
                return (
                  <li
                    key={step.key}
                    className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-3 flex items-center justify-between gap-3"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      {step.state === "done" ? (
                        <CheckCircle2
                          className="h-5 w-5 text-[var(--ec-present)] shrink-0"
                          aria-label="Synced"
                        />
                      ) : step.state === "not_published" ? (
                        <Clock3
                          className="h-5 w-5 text-[var(--ec-exemption)] shrink-0"
                          aria-label="Not yet published"
                        />
                      ) : step.state === "error" ? (
                        <AlertTriangle
                          className="h-5 w-5 text-[var(--ec-absent)] shrink-0"
                          aria-label="Failed"
                        />
                      ) : step.state === "running" || isRetrying ? (
                        <Loader2
                          className="h-5 w-5 text-[var(--ec-primary)] animate-spin shrink-0"
                          aria-label="Syncing"
                        />
                      ) : (
                        <span
                          className="h-5 w-5 rounded-full border-2 border-[var(--ec-border)] shrink-0"
                          aria-label="Waiting"
                        />
                      )}

                      <div className="min-w-0">
                        <div className="ec-text-14 font-semibold text-[var(--ec-text)] truncate">
                          {step.label}
                        </div>
                        {step.state === "not_published" && (
                          <div className="ec-text-12 text-[var(--ec-exemption)] truncate">
                            Yet to be Published
                          </div>
                        )}
                        {step.state === "error" && (
                          <div className="ec-text-12 text-[var(--ec-absent)] truncate">
                            {step.message || "Unavailable"}
                          </div>
                        )}
                      </div>
                    </div>

                    {step.state === "error" && (
                      <button
                        type="button"
                        onClick={() => void handleRetryStep(step.key)}
                        disabled={isRetrying || throttleWait > 0}
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] disabled:opacity-50 cursor-pointer shrink-0"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${isRetrying ? "animate-spin" : ""}`}
                          aria-hidden="true"
                        />
                        Retry
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>

          {/* Mini-Game / Quiz / Study Tips */}
          <div className="lg:col-span-7">
            <SyncWaitZone
              profileReady={profileReady}
              syncContent={syncContent}
              departmentNameHint={profileDeptName || session?.departmentName || null}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
