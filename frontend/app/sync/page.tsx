"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock3,
  Database,
  Loader2,
  LogIn,
  RefreshCw,
  ShieldCheck,
  WifiOff,
  XCircle,
} from "lucide-react";
import {
  ApiError,
  getSyncContent,
  getSyncStatus,
  getSyncStreamUrl,
  retrySyncStep,
} from "~/services";
import {
  computeSyncProgressPct,
  deriveSyncOutcome,
  formatCooldownCountdown,
  formatDatasetSyncTimeIst,
  formatSyncOutcomeLabel,
  getFailedStepKeys,
  getStepVisualStatus,
  getSyncScreenHeading,
  isSyncStatusNoticeEnabled,
} from "~/lib/sync-status";
import type {
  SyncCompletePayload,
  SyncContentResponse,
  SyncOutcome,
  SyncStatusResponse,
  SyncStepInfo,
} from "~/types";
import { AmbientBackground } from "@/components/ui/AmbientBackground";
import GradientText from "@/components/reactbits/GradientText";
import { ReauthModal } from "@/components/ui/ReauthModal";
import { SyncWaitZone } from "@/components/sync/SyncWaitZone";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useCooldownCountdown } from "@/hooks/useCooldownCountdown";

const ACTIVE_RUN_STORAGE_KEY = "campusos_active_sync_run_id";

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

function saveActiveRunId(runId: string | null | undefined): void {
  if (typeof window === "undefined") return;
  try {
    if (runId) {
      window.sessionStorage.setItem(ACTIVE_RUN_STORAGE_KEY, runId);
    } else {
      window.sessionStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors
  }
}

function readActiveRunId(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(ACTIVE_RUN_STORAGE_KEY);
  } catch {
    return null;
  }
}

function SyncPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { session, loading: authLoading, refreshSession, bumpDataVersion } = useAuth();
  const { tokens } = usePreferences();
  const showSyncStatusNotice = isSyncStatusNoticeEnabled();

  const [steps, setSteps] = useState<SyncStepInfo[]>(INITIAL_STEPS);
  const [complete, setComplete] = useState<SyncCompletePayload | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [reconnecting, setReconnecting] = useState(false);
  const [reauthRequired, setReauthRequired] = useState(false);
  const [passwordChangedRequired, setPasswordChangedRequired] = useState(false);
  const [reauthOpen, setReauthOpen] = useState(false);
  const [throttleWait, setThrottleWait] = useState<number>(0);
  const [manualCooldownSeed, setManualCooldownSeed] = useState<{
    seconds?: number | null;
    until?: string | null;
  }>({});
  const [retryCooldownSeed, setRetryCooldownSeed] = useState<{
    seconds?: number | null;
    until?: string | null;
  }>({});
  const [cooldownBlockedNotice, setCooldownBlockedNotice] = useState<string | null>(null);
  const [retryingKey, setRetryingKey] = useState<string | null>(null);
  const [syncContent, setSyncContent] = useState<SyncContentResponse | null>(null);
  const [profileDeptName, setProfileDeptName] = useState<string | null>(null);

  const manualCooldownSeconds = useCooldownCountdown(
    manualCooldownSeed.seconds ?? session?.manualSyncCooldownSeconds,
    manualCooldownSeed.until ?? session?.manualSyncCooldownUntil
  );
  const failedRetryCooldownSeconds = useCooldownCountdown(
    retryCooldownSeed.seconds ?? session?.failedRetryCooldownSeconds,
    retryCooldownSeed.until ?? session?.failedRetryCooldownUntil
  );

  const esRef = useRef<EventSource | null>(null);
  const activeRunIdRef = useRef<string | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptRef = useRef<number>(0);
  const mountedRef = useRef<boolean>(true);
  const initializedRef = useRef<boolean>(false);

  const profileStep = useMemo(() => steps.find((s) => s.key === "profile"), [steps]);
  const profileReady =
    profileStep?.state === "done" ||
    profileStep?.state === "not_published" ||
    profileStep?.state === "error" ||
    complete !== null;

  const isThrottled = throttleWait > 0;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      esRef.current?.close();
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!isThrottled) return;
    const id = window.setInterval(() => {
      setThrottleWait((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [isThrottled]);

  const applyStatusSnapshot = useCallback(
    (snap: SyncStatusResponse) => {
      if (Array.isArray(snap.datasets) && snap.datasets.length > 0) {
        setSteps(snap.datasets);
      }
      if (snap.portalThrottledForSeconds > 0) {
        setThrottleWait(snap.portalThrottledForSeconds);
      }
      setManualCooldownSeed({
        seconds: snap.manualSyncCooldownSeconds ?? 0,
        until: snap.manualSyncCooldownUntil ?? null,
      });
      setRetryCooldownSeed({
        seconds: snap.failedRetryCooldownSeconds ?? 0,
        until: snap.failedRetryCooldownUntil ?? null,
      });
      setPasswordChangedRequired(Boolean(snap.passwordChangedRequired));
      setReauthRequired(Boolean(snap.reauthRequired || snap.passwordChangedRequired));
      if (!snap.isRunning && snap.overallStatus !== "idle") {
        const outcome: SyncOutcome =
          snap.overallStatus === "success" ||
          snap.overallStatus === "partly_synced" ||
          snap.overallStatus === "failed"
            ? snap.overallStatus
            : deriveSyncOutcome(snap.datasets) === "success"
              ? "success"
              : deriveSyncOutcome(snap.datasets) === "failed"
                ? "failed"
                : "partly_synced";
        setComplete({
          runId: snap.runId,
          mode: snap.mode,
          syncOutcome: outcome,
          lastSyncedAt: snap.lastSyncedAt,
          lastSuccessfulSyncAt: snap.lastSuccessfulSyncAt,
          completedCount: snap.completedCount,
          totalCount: snap.totalCount,
          failedSteps: snap.failedSteps,
          reauthRequired: snap.reauthRequired,
          passwordChangedRequired: snap.passwordChangedRequired,
          errorCode: snap.errorCode,
          errorMessage: snap.errorMessage,
          manualSyncCooldownSeconds: snap.manualSyncCooldownSeconds,
          manualSyncCooldownUntil: snap.manualSyncCooldownUntil,
          failedRetryCooldownSeconds: snap.failedRetryCooldownSeconds,
          failedRetryCooldownUntil: snap.failedRetryCooldownUntil,
          prunedSimulationsCount: snap.prunedSimulationsCount,
          datasets: snap.datasets,
        });
        if (snap.errorMessage && outcome !== "success") {
          setStreamError(snap.errorMessage);
        }
        saveActiveRunId(null);
        bumpDataVersion();
        void refreshSession();
      }
    },
    [bumpDataVersion, refreshSession]
  );

  const startStream = useCallback(
    (options?: {
      mode?: "full" | "retry_failed" | "attach";
      runId?: string | null;
      steps?: string[];
      preserveExistingSteps?: boolean;
    }) => {
      const mode = options?.mode ?? "full";
      esRef.current?.close();
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      reconnectAttemptRef.current = 0;
      setReconnecting(false);
      setStreamError(null);
      setCooldownBlockedNotice(null);
      setReauthRequired(false);
      setPasswordChangedRequired(false);
      setComplete(null);
      if (mode === "full" && !options?.preserveExistingSteps) {
        setSyncContent(null);
        setProfileDeptName(null);
        setSteps((prev) =>
          INITIAL_STEPS.map((base) => {
            const old = prev.find((p) => p.key === base.key);
            return {
              ...base,
              lastSyncedAt: old?.lastSyncedAt ?? null,
              refreshedInRun: false,
            };
          })
        );
      } else if (mode === "retry_failed") {
        const targetSet = new Set(options?.steps ?? []);
        setSteps((prev) =>
          prev.map((s) =>
            targetSet.size === 0
              ? s.state === "error"
                ? { ...s, state: "pending", message: null, errorType: null, refreshedInRun: false }
                : s
              : targetSet.has(s.key)
                ? { ...s, state: "pending", message: null, errorType: null, refreshedInRun: false }
                : s
          )
        );
      }

      const url = getSyncStreamUrl({
        mode,
        runId: options?.runId,
        steps: options?.steps,
      });
      const es = new EventSource(url, { withCredentials: true });
      esRef.current = es;
      let receivedTerminalEvent = false;

      es.addEventListener("sync_init", (ev) => {
        setReconnecting(false);
        reconnectAttemptRef.current = 0;
        try {
          const data = JSON.parse((ev as MessageEvent).data) as {
            runId?: string | null;
            steps: SyncStepInfo[];
          };
          if (data.runId) {
            activeRunIdRef.current = data.runId;
            saveActiveRunId(data.runId);
          }
          if (Array.isArray(data.steps) && data.steps.length > 0) {
            setSteps((prev) =>
              data.steps.map((s) => {
                const old = prev.find((p) => p.key === s.key);
                return {
                  key: s.key,
                  label: s.label,
                  state: s.state || "pending",
                  status: s.status ?? null,
                  message: s.message ?? null,
                  errorType: s.errorType ?? null,
                  lastSyncedAt: s.lastSyncedAt ?? old?.lastSyncedAt ?? null,
                  preservedCached: s.preservedCached,
                  refreshedInRun:
                    mode === "retry_failed" && old?.refreshedInRun
                      ? true
                      : Boolean(s.refreshedInRun),
                };
              })
            );
          }
        } catch {
          // Ignore malformed init
        }
      });

      es.addEventListener("step_update", (ev) => {
        setReconnecting(false);
        try {
          const update = JSON.parse((ev as MessageEvent).data) as SyncStepInfo & {
            runId?: string | null;
          };
          if (update.runId) {
            activeRunIdRef.current = update.runId;
            saveActiveRunId(update.runId);
          }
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
                    errorType: update.errorType ?? null,
                    lastSyncedAt: update.lastSyncedAt ?? s.lastSyncedAt ?? null,
                    preservedCached: update.preservedCached ?? false,
                    refreshedInRun:
                      update.refreshedInRun ??
                      (update.state === "done" && !update.preservedCached),
                    elapsedMs: update.elapsedMs ?? s.elapsedMs,
                    rowsParsed: update.rowsParsed ?? s.rowsParsed,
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
        receivedTerminalEvent = true;
        setReconnecting(false);
        try {
          const payload = JSON.parse((ev as MessageEvent).data) as SyncCompletePayload;
          if (Array.isArray(payload.datasets) && payload.datasets.length > 0) {
            setSteps(payload.datasets);
          }
          setComplete(payload);
          setManualCooldownSeed({
            seconds: payload.manualSyncCooldownSeconds ?? 0,
            until: payload.manualSyncCooldownUntil ?? null,
          });
          setRetryCooldownSeed({
            seconds: payload.failedRetryCooldownSeconds ?? 0,
            until: payload.failedRetryCooldownUntil ?? null,
          });
          if (payload.passwordChangedRequired || payload.errorCode === "password_changed") {
            setPasswordChangedRequired(true);
            setReauthRequired(true);
          } else if (payload.reauthRequired || payload.errorCode === "reauth_required") {
            setReauthRequired(true);
          }
          if (payload.retryAfter && payload.retryAfter > 0) {
            setThrottleWait(payload.retryAfter);
          }
          if (payload.errorMessage && payload.syncOutcome !== "success") {
            setStreamError(payload.errorMessage);
          }
          activeRunIdRef.current = null;
          saveActiveRunId(null);
          bumpDataVersion();
          void refreshSession();
        } catch {
          // Ignore
        } finally {
          es.close();
        }
      });

      es.addEventListener("sync_error", (ev) => {
        receivedTerminalEvent = true;
        setReconnecting(false);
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
          if (err?.code === "password_changed") {
            setPasswordChangedRequired(true);
            setReauthRequired(true);
            setReauthOpen(true);
          } else if (err?.code === "reauth_required") {
            setReauthRequired(true);
            setReauthOpen(true);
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
        activeRunIdRef.current = null;
        saveActiveRunId(null);
      });

      es.onerror = () => {
        es.close();
        if (receivedTerminalEvent || !mountedRef.current) return;

        // The backend sync continues even if the browser/proxy drops SSE.
        // Reconnect by polling /api/sync/status and re-attaching to the active runId.
        const attempt = reconnectAttemptRef.current + 1;
        reconnectAttemptRef.current = attempt;

        if (attempt > 6) {
          setReconnecting(false);
          setStreamError(
            "Connection to sync progress was lost. Your sync may still finish in the background — click Reconnect or Retry below."
          );
          return;
        }

        setReconnecting(true);
        const delayMs = Math.min(6000, attempt * 1000);
        reconnectTimerRef.current = setTimeout(() => {
          if (!mountedRef.current) return;
          getSyncStatus()
            .then((snap) => {
              if (!mountedRef.current) return;
              if (snap.isRunning) {
                if (Array.isArray(snap.datasets) && snap.datasets.length > 0) {
                  setSteps(snap.datasets);
                }
                const targetRunId = snap.runId || activeRunIdRef.current;
                startStream({
                  mode: "attach",
                  runId: targetRunId,
                  preserveExistingSteps: true,
                });
                return;
              }
              setReconnecting(false);
              if (snap.reauthRequired && snap.overallStatus === "idle") {
                setReauthRequired(true);
                setReauthOpen(true);
                setStreamError(
                  "Your portal session expired. Sign in again to refresh live data."
                );
                return;
              }
              if (snap.overallStatus !== "idle") {
                applyStatusSnapshot(snap);
              } else {
                // Stream failed before starting (e.g. 401 reauth_required or 429 throttle)
                if (snap.portalThrottledForSeconds > 0) {
                  setThrottleWait(snap.portalThrottledForSeconds);
                  setStreamError(
                    snap.portalThrottleReason ||
                      `The college portal is busy. Please wait ${snap.portalThrottledForSeconds}s.`
                  );
                } else {
                  setReauthRequired(true);
                  setStreamError(
                    "Your portal session expired or could not be reached. Sign in again or retry below."
                  );
                }
              }
            })
            .catch((err) => {
              if (!mountedRef.current) return;
              if (err instanceof ApiError && err.status === 401) {
                setReconnecting(false);
                setReauthRequired(true);
                setReauthOpen(true);
                return;
              }
              // Keep trying on transient network drop
              es.onerror?.(new Event("error"));
            });
        }, delayMs);
      };
    },
    [applyStatusSnapshot, bumpDataVersion, refreshSession]
  );

  // Initial load: reconnect if a sync is already running, otherwise follow requested mode
  useEffect(() => {
    if (authLoading || initializedRef.current) return;
    if (!session?.authenticated) {
      router.replace("/");
      return;
    }
    if (session.isDemo) {
      router.replace("/dashboard");
      return;
    }
    initializedRef.current = true;

    const requestedMode = searchParams.get("mode");
    const savedRunId = readActiveRunId();

    getSyncStatus()
      .then((snap) => {
        if (!mountedRef.current) return;
        if (Array.isArray(snap.datasets) && snap.datasets.length > 0) {
          setSteps(snap.datasets);
        }
        setManualCooldownSeed({
          seconds: snap.manualSyncCooldownSeconds ?? 0,
          until: snap.manualSyncCooldownUntil ?? null,
        });
        setRetryCooldownSeed({
          seconds: snap.failedRetryCooldownSeconds ?? 0,
          until: snap.failedRetryCooldownUntil ?? null,
        });
        if (snap.passwordChangedRequired) {
          setPasswordChangedRequired(true);
          setReauthRequired(true);
        }
        if (snap.isRunning) {
          startStream({
            mode: "attach",
            runId: snap.runId || savedRunId,
            preserveExistingSteps: true,
          });
          return;
        }
        if (requestedMode === "attach") {
          if (snap.overallStatus !== "idle") {
            applyStatusSnapshot(snap);
          } else {
            startStream({ mode: "full", preserveExistingSteps: true });
          }
          return;
        }
        if (requestedMode === "retry_failed") {
          if ((snap.failedRetryCooldownSeconds ?? 0) > 0) {
            applyStatusSnapshot(snap);
            setCooldownBlockedNotice(
              "Failed items can be retried after the 1-minute cooldown finishes."
            );
            return;
          }
          if (snap.failedSteps.length > 0) {
            startStream({
              mode: "retry_failed",
              steps: snap.failedSteps,
              preserveExistingSteps: true,
            });
          } else if (snap.overallStatus !== "idle") {
            applyStatusSnapshot(snap);
          } else {
            startStream({ mode: "full", preserveExistingSteps: true });
          }
          return;
        }
        // Login after logout ALWAYS runs a full sync regardless of cooldown
        if (session.loginSyncPending) {
          startStream({ mode: "full", preserveExistingSteps: true });
          return;
        }
        // Respect server-enforced manual sync cooldown (cannot skip by refreshing /sync)
        if ((snap.manualSyncCooldownSeconds ?? 0) > 0) {
          applyStatusSnapshot(snap);
          setCooldownBlockedNotice(
            "Manual sync is on a 10-minute cooldown after your last successful manual sync."
          );
          return;
        }
        if ((snap.failedRetryCooldownSeconds ?? 0) > 0 && snap.failedSteps.length > 0) {
          applyStatusSnapshot(snap);
          setCooldownBlockedNotice(
            "Failed items can be retried once the 1-minute cooldown finishes."
          );
          return;
        }
        startStream({ mode: "full", preserveExistingSteps: true });
      })
      .catch(() => {
        if (!mountedRef.current) return;
        startStream({ mode: "full" });
      });
  }, [
    authLoading,
    session?.authenticated,
    session?.isDemo,
    session?.loginSyncPending,
    router,
    searchParams,
    startStream,
    applyStatusSnapshot,
  ]);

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
    if (failedRetryCooldownSeconds > 0 || isThrottled) return;
    setRetryingKey(key);
    setSteps((prev) =>
      prev.map((s) => (s.key === key ? { ...s, state: "running", message: null, errorType: null } : s))
    );
    try {
      const updated = await retrySyncStep(key);
      if (typeof updated.failedRetryCooldownSeconds === "number") {
        setRetryCooldownSeed({
          seconds: updated.failedRetryCooldownSeconds,
          until: updated.failedRetryCooldownUntil ?? null,
        });
      }
      setSteps((prev) => {
        const next = prev.map((s) =>
          s.key === key
            ? {
                ...s,
                state: updated.state,
                status: updated.status,
                message: updated.message,
                errorType: updated.errorType ?? null,
                lastSyncedAt: updated.lastSyncedAt ?? s.lastSyncedAt,
                preservedCached: updated.preservedCached ?? false,
                refreshedInRun: updated.state === "done" && !updated.preservedCached,
              }
            : s
        );
        const failed = getFailedStepKeys(next);
        const outcome: SyncOutcome =
          failed.length === 0 ? "success" : failed.length >= next.length ? "failed" : "partly_synced";
        setComplete((curr) =>
          curr
            ? {
                ...curr,
                syncOutcome: outcome,
                failedSteps: failed,
                lastSyncedAt: updated.lastSyncedAt || curr.lastSyncedAt,
                reauthRequired: failed.length === 0 ? false : curr.reauthRequired,
              }
            : curr
        );
        if (failed.length === 0) {
          setStreamError(null);
          setReauthRequired(false);
          setPasswordChangedRequired(false);
        }
        return next;
      });
      bumpDataVersion();
      await refreshSession();
    } catch (err) {
      if (err instanceof ApiError && err.code === "password_changed") {
        setPasswordChangedRequired(true);
        setReauthRequired(true);
        setReauthOpen(true);
      } else if (err instanceof ApiError && err.code === "reauth_required") {
        setReauthRequired(true);
        setReauthOpen(true);
      } else if (err instanceof ApiError && err.code === "retry_cooldown") {
        setRetryCooldownSeed({
          seconds: err.retryAfter ?? 60,
          until: err.cooldownUntil ?? null,
        });
        setCooldownBlockedNotice(err.message);
      } else if (err instanceof ApiError && err.retryAfter && err.retryAfter > 0) {
        setThrottleWait(err.retryAfter);
      }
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

  const failedSteps = useMemo(() => steps.filter((s) => s.state === "error"), [steps]);
  const failedKeys = useMemo(() => failedSteps.map((s) => s.key), [failedSteps]);

  const handleRetryFailedOnly = () => {
    if (failedKeys.length === 0 || failedRetryCooldownSeconds > 0 || isThrottled) return;
    if (passwordChangedRequired || (reauthRequired && !session?.hasStoredCredential)) {
      setReauthOpen(true);
      return;
    }
    startStream({
      mode: "retry_failed",
      steps: failedKeys,
      preserveExistingSteps: true,
    });
  };

  const completedCount = useMemo(
    () =>
      steps.filter((s) => s.state === "done" || s.state === "not_published" || s.state === "error")
        .length,
    [steps]
  );
  const notRefreshedSteps = useMemo(
    () => steps.filter((s) => getStepVisualStatus(s) === "not_refreshed"),
    [steps]
  );
  const succeededCount = useMemo(
    () =>
      steps.filter((s) => {
        const v = getStepVisualStatus(s);
        return v === "refreshed" || v === "yet_to_be_published";
      }).length,
    [steps]
  );
  const derivedState = useMemo(() => deriveSyncOutcome(steps), [steps]);
  const isFinished =
    !reconnecting && (complete !== null || (completedCount === steps.length && derivedState !== "running"));

  const finalOutcome: SyncOutcome | null = isFinished
    ? complete?.syncOutcome ??
      (failedSteps.length === 0
        ? "success"
        : failedSteps.length >= steps.length
          ? "failed"
          : "partly_synced")
    : null;

  const hasAnyFailure =
    failedSteps.length > 0 ||
    notRefreshedSteps.length > 0 ||
    reauthRequired ||
    Boolean(streamError);

  const progressPct = useMemo(
    () => computeSyncProgressPct(steps, { isFinished, hasFailure: hasAnyFailure }),
    [steps, isFinished, hasAnyFailure]
  );

  const outcomeBadgeStyles =
    finalOutcome === "success"
      ? {
          color: "var(--ec-present)",
          borderColor: "color-mix(in srgb, var(--ec-present) 45%, transparent)",
          backgroundColor: "color-mix(in srgb, var(--ec-present) 14%, transparent)",
        }
      : finalOutcome === "partly_synced"
        ? {
            color: "var(--ec-exemption)",
            borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-exemption) 14%, transparent)",
          }
        : finalOutcome === "failed"
          ? {
              color: "var(--ec-absent)",
              borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
            }
          : undefined;

  const headingText = getSyncScreenHeading({
    reconnecting,
    isFinished,
    finalOutcome,
    reauthRequired,
    hasFailure: hasAnyFailure,
    hasSyncedData: Boolean(session?.hasSyncedData),
    showSyncStatusNotice,
  });

  const showErrorBanner =
    !reconnecting &&
    (reauthRequired ||
      (showSyncStatusNotice
        ? Boolean(streamError)
        : Boolean(
            streamError &&
              (finalOutcome === "failed" || throttleWait > 0 || !isFinished)
          )));

  const cachedTimestamp = formatDatasetSyncTimeIst(complete?.lastSyncedAt || session?.lastSyncedAt);

  return (
    <div className="relative min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] overflow-x-hidden">
      <AmbientBackground intensity={0.28} />

      <div className="relative z-10 max-w-6xl mx-auto px-4 sm:px-6 py-8 sm:py-12 space-y-6">
        {/* Top Banner */}
        <header className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex items-center gap-2 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1 ec-text-12 font-mono text-[var(--ec-muted)]">
                <ShieldCheck className="h-3.5 w-3.5 text-[var(--ec-accent)]" aria-hidden="true" />
                Live Read-Only Portal Sync · {session?.rollNumber ?? "…"}
              </div>
              {showSyncStatusNotice && finalOutcome && (
                <span
                  data-testid="sync-outcome-badge"
                  className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 ec-text-12 font-bold"
                  style={outcomeBadgeStyles}
                >
                  {finalOutcome === "success" ? (
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : finalOutcome === "partly_synced" ? (
                    <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {formatSyncOutcomeLabel(finalOutcome)}
                </span>
              )}
            </div>
            <h1 className="ec-text-36 font-extrabold">
              <GradientText
                colors={[tokens.primary, tokens.accent, tokens.primary]}
                animationSpeed={6}
              >
                {headingText}
              </GradientText>
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {showSyncStatusNotice && isFinished && failedKeys.length > 0 && (
              <button
                type="button"
                disabled={isThrottled || failedRetryCooldownSeconds > 0 || retryingKey !== null}
                onClick={handleRetryFailedOnly}
                className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-primary)] bg-[var(--ec-surface)] px-4 py-3 ec-text-14 font-bold text-[var(--ec-primary)] hover:bg-[var(--ec-primary)]/10 disabled:opacity-50 disabled:cursor-not-allowed transition cursor-pointer"
              >
                <RefreshCw className="h-4 w-4" aria-hidden="true" />
                {isThrottled
                  ? `Wait ${throttleWait}s`
                  : failedRetryCooldownSeconds > 0
                    ? `Retry failed in ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                    : `Retry failed items (${failedKeys.length})`}
              </button>
            )}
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
            {isFinished && (session?.hasSyncedData || finalOutcome !== "failed") && (
              <button
                type="button"
                onClick={() => router.push("/dashboard")}
                className="inline-flex items-center gap-2 rounded-2xl px-6 py-3.5 ec-text-16 font-bold text-white shadow-lg transition hover:brightness-110 active:scale-[0.98] cursor-pointer"
                style={{
                  background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
                }}
              >
                {showSyncStatusNotice && failedSteps.length > 0
                  ? "Continue to dashboard"
                  : "Enter dashboard"}
                <ArrowRight className="h-5 w-5" aria-hidden="true" />
              </button>
            )}
          </div>
        </header>

        {/* Genuine Progress Bar */}
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 ec-text-14">
            <span className="font-semibold text-[var(--ec-text)]">
              {reconnecting
                ? "Connection interrupted — reconnecting to your running sync…"
                : isFinished
                  ? !showSyncStatusNotice
                    ? hasAnyFailure
                      ? `Refreshed ${succeededCount} of ${steps.length} datasets (${Math.max(failedSteps.length, notRefreshedSteps.length)} not refreshed)`
                      : `Refreshed all ${steps.length} datasets`
                    : finalOutcome === "success" && !hasAnyFailure
                      ? `Success: synced all ${steps.length} datasets`
                      : finalOutcome === "partly_synced"
                        ? `Partly synced: ${succeededCount} of ${steps.length} datasets refreshed (${failedSteps.length} failed)`
                        : `Failed: ${failedSteps.length} of ${steps.length} datasets could not refresh`
                  : `Synced ${completedCount} of ${steps.length} datasets`}
            </span>
            <span className="font-mono font-bold text-[var(--ec-primary)]">{progressPct}%</span>
          </div>
          <div className="h-2.5 w-full rounded-full bg-[var(--ec-surface-elevated)] overflow-hidden">
            <div
              className="h-full rounded-full transition-all duration-300"
              style={{
                width: `${progressPct}%`,
                background:
                  hasAnyFailure && finalOutcome === "failed"
                    ? "var(--ec-absent)"
                    : hasAnyFailure
                      ? "var(--ec-exemption)"
                      : `linear-gradient(90deg, var(--ec-primary), var(--ec-accent))`,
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

        {/* Reconnecting Notice */}
        {reconnecting && (
          <div
            role="status"
            className="rounded-2xl border px-4 py-3 flex items-center gap-3 ec-text-14"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-primary) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-primary) 10%, transparent)",
            }}
          >
            <WifiOff className="h-5 w-5 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            <span className="text-[var(--ec-text)]">
              Stream disconnected. Your sync is still running on the server — reconnecting to live
              progress automatically…
            </span>
          </div>
        )}

        {/* Cooldown Notice Banner */}
        {isFinished && (manualCooldownSeconds > 0 || (failedRetryCooldownSeconds > 0 && failedKeys.length > 0)) && (
          <div
            role="status"
            data-testid="sync-cooldown-banner"
            className="rounded-2xl border px-4 py-3 flex flex-wrap items-center justify-between gap-3 ec-text-14"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-primary) 40%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-primary) 10%, transparent)",
            }}
          >
            <div className="flex items-center gap-2.5">
              <Clock3 className="h-5 w-5 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
              <div>
                <p className="font-semibold text-[var(--ec-text)]">
                  {failedRetryCooldownSeconds > 0 && failedKeys.length > 0
                    ? `Failed items can be retried in ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                    : `Next manual sync available in ${formatCooldownCountdown(manualCooldownSeconds)}`}
                </p>
                {cooldownBlockedNotice && (
                  <p className="ec-text-12 text-[var(--ec-muted)]">{cooldownBlockedNotice}</p>
                )}
              </div>
            </div>
          </div>
        )}

        {/* Expired Session / Stream Error Banner */}
        {showErrorBanner && (
          <div
            role="alert"
            className="rounded-2xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            style={{
              borderColor:
                showSyncStatusNotice && finalOutcome === "partly_synced"
                  ? "color-mix(in srgb, var(--ec-exemption) 45%, transparent)"
                  : "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
              backgroundColor:
                showSyncStatusNotice && finalOutcome === "partly_synced"
                  ? "color-mix(in srgb, var(--ec-exemption) 12%, transparent)"
                  : "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
            }}
          >
            <div className="flex items-start gap-2.5 ec-text-14">
              <AlertTriangle
                className="h-5 w-5 shrink-0 mt-0.5"
                style={{
                  color:
                    showSyncStatusNotice && finalOutcome === "partly_synced"
                      ? "var(--ec-exemption)"
                      : "var(--ec-absent)",
                }}
              />
              <div className="space-y-1">
                <p className="font-semibold text-[var(--ec-text)]">
                  {passwordChangedRequired
                    ? "Your PSG Tech portal password appears to have changed. Enter your new password to sync — CampusOS did not retry the old password."
                    : reauthRequired
                      ? "Your college portal session expired. Enter your password to refresh live data."
                      : streamError}
                </p>
                {throttleWait > 0 && (
                  <p className="ec-text-12 font-mono text-[var(--ec-exemption)]">
                    Portal cooldown remaining: {throttleWait}s
                  </p>
                )}
                {session?.hasSyncedData && (
                  <p className="ec-text-12 text-[var(--ec-muted)]">
                    Previously synced data (<span className="font-mono">{cachedTimestamp}</span>) was
                    not overwritten and remains available.
                  </p>
                )}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              {reauthRequired ? (
                <button
                  type="button"
                  onClick={() => setReauthOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white cursor-pointer"
                >
                  <LogIn className="h-4 w-4" aria-hidden="true" />
                  {passwordChangedRequired ? "Enter New Password" : "Confirm Password"}
                </button>
              ) : showSyncStatusNotice && failedKeys.length > 0 ? (
                <button
                  type="button"
                  disabled={throttleWait > 0 || failedRetryCooldownSeconds > 0}
                  onClick={handleRetryFailedOnly}
                  className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold hover:border-[var(--ec-primary)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  {throttleWait > 0
                    ? `Wait ${throttleWait}s`
                    : failedRetryCooldownSeconds > 0
                      ? `Retry in ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                      : `Retry Failed (${failedKeys.length})`}
                </button>
              ) : (
                <button
                  type="button"
                  disabled={throttleWait > 0 || manualCooldownSeconds > 0 || failedRetryCooldownSeconds > 0}
                  onClick={() => startStream({ mode: "full", preserveExistingSteps: true })}
                  className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold hover:border-[var(--ec-primary)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  {throttleWait > 0
                    ? `Wait ${throttleWait}s`
                    : manualCooldownSeconds > 0
                      ? `Wait ${formatCooldownCountdown(manualCooldownSeconds)}`
                      : failedRetryCooldownSeconds > 0
                        ? `Wait ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                        : "Retry Sync"}
                </button>
              )}
              {session?.hasSyncedData && (
                <button
                  type="button"
                  onClick={() => router.push("/dashboard")}
                  className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold text-[var(--ec-text)] cursor-pointer"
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
            <div className="flex items-center justify-between gap-2 mb-1">
              <h2 className="ec-text-20 font-bold text-[var(--ec-text)]">Portal Datasets</h2>
              {showSyncStatusNotice && isFinished && failedKeys.length > 0 && (
                <button
                  type="button"
                  disabled={isThrottled || failedRetryCooldownSeconds > 0 || retryingKey !== null}
                  onClick={handleRetryFailedOnly}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-primary)]/50 bg-[var(--ec-primary)]/10 px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-primary)] hover:bg-[var(--ec-primary)]/20 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  {failedRetryCooldownSeconds > 0
                    ? `Wait ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                    : `Retry failed (${failedKeys.length})`}
                </button>
              )}
            </div>

            <ul className="space-y-2">
              {steps.map((step) => {
                const isRetrying = retryingKey === step.key;
                const visual = isRetrying ? "running" : getStepVisualStatus(step);
                return (
                  <li
                    key={step.key}
                    className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-3 flex items-center justify-between gap-3"
                  >
                    <div className="flex items-start gap-3 min-w-0">
                      <div className="mt-0.5 shrink-0">
                        {visual === "refreshed" ? (
                          <CheckCircle2
                            className="h-5 w-5 text-[var(--ec-present)]"
                            aria-label="Refreshed"
                          />
                        ) : visual === "yet_to_be_published" ? (
                          <Clock3
                            className="h-5 w-5 text-[var(--ec-primary)]"
                            aria-label="Yet to be Published"
                          />
                        ) : visual === "not_refreshed" ? (
                          <AlertTriangle
                            className="h-5 w-5"
                            style={{
                              color: showSyncStatusNotice
                                ? "var(--ec-absent)"
                                : "var(--ec-exemption)",
                            }}
                            aria-label="Not refreshed"
                          />
                        ) : visual === "running" ? (
                          <Loader2
                            className="h-5 w-5 text-[var(--ec-primary)] animate-spin"
                            aria-label="Syncing"
                          />
                        ) : (
                          <span
                            className="block h-5 w-5 rounded-full border-2 border-[var(--ec-border)]"
                            aria-label="Waiting"
                          />
                        )}
                      </div>

                      <div className="min-w-0 space-y-0.5">
                        <div className="ec-text-14 font-semibold text-[var(--ec-text)] truncate">
                          {step.label}
                        </div>
                        {visual === "yet_to_be_published" && (
                          <div className="ec-text-12 text-[var(--ec-primary)] truncate">
                            Yet to be Published
                          </div>
                        )}
                        {visual === "not_refreshed" && (
                          <div
                            className="ec-text-12 truncate"
                            style={{
                              color: showSyncStatusNotice
                                ? "var(--ec-absent)"
                                : "var(--ec-exemption)",
                            }}
                          >
                            {showSyncStatusNotice && step.message
                              ? `Not refreshed · ${step.message}`
                              : "Not refreshed"}
                          </div>
                        )}
                        <div className="text-[11px] font-mono text-[var(--ec-muted)] truncate">
                          Last synced: {formatDatasetSyncTimeIst(step.lastSyncedAt)}
                          {visual === "not_refreshed" && step.preservedCached
                            ? " · Saved data kept"
                            : ""}
                        </div>
                      </div>
                    </div>

                    {step.state === "error" && (
                      <button
                        type="button"
                        onClick={() => void handleRetryStep(step.key)}
                        disabled={isRetrying || throttleWait > 0 || failedRetryCooldownSeconds > 0}
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer shrink-0"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${isRetrying ? "animate-spin" : ""}`}
                          aria-hidden="true"
                        />
                        {failedRetryCooldownSeconds > 0
                          ? formatCooldownCountdown(failedRetryCooldownSeconds)
                          : "Retry"}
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

      <ReauthModal
        open={reauthOpen}
        rollNumber={session?.rollNumber ?? ""}
        reason={passwordChangedRequired ? "password_changed" : "sync_needed"}
        defaultStoreConsent={
          passwordChangedRequired ? true : Boolean(session?.hasStoredCredential)
        }
        onClose={() => setReauthOpen(false)}
        onSuccess={() => {
          setReauthOpen(false);
          setReauthRequired(false);
          setPasswordChangedRequired(false);
          setStreamError(null);
          setCooldownBlockedNotice(null);
          if (failedKeys.length > 0 && failedKeys.length < steps.length) {
            startStream({
              mode: "retry_failed",
              steps: failedKeys,
              preserveExistingSteps: true,
            });
          } else {
            startStream({ mode: "full", preserveExistingSteps: true });
          }
        }}
      />
    </div>
  );
}

export default function SyncPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen w-full bg-[var(--ec-bg)] flex items-center justify-center ec-text-14 text-[var(--ec-muted)]">
          Loading sync…
        </div>
      }
    >
      <SyncPageInner />
    </Suspense>
  );
}
