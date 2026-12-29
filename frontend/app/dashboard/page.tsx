"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, FlaskConical, KeyRound, Loader2, LogOut, RefreshCcw, X } from "lucide-react";
import { getSyncStatus, getSyncStreamUrl, triggerAutoSync } from "~/services";
import {
  formatStaleThresholdLabel,
  isSyncDataStale,
  isSyncStatusNoticeEnabled,
} from "~/lib/sync-status";
import type { SyncCompletePayload, SyncStatusResponse } from "~/types";
import SideBar, { TabType } from "@/components/Sidebar";
import NavBar from "@/components/Bottombar";
import ClickSpark from "@/components/reactbits/ClickSpark";
import { AmbientBackground } from "@/components/ui/AmbientBackground";
import { ReauthModal } from "@/components/ui/ReauthModal";
import { DashboardSyncStatusNotice } from "@/components/sync/DashboardSyncStatusNotice";
import OverviewView from "@/components/views/Overview";
import AttendanceView from "@/components/views/Attendance";
import TimetableCalendarView from "@/components/views/TimetableCalendar";
import Course from "@/components/views/Courses";
import QuestionBank from "@/components/views/QuestionBank";
import ExamTimetableView from "@/components/views/ExamTimetable";
import InternalMarksView from "@/components/views/InternalMarks";
import CgpaResultsView from "@/components/views/CgpaResults";
import EventsView from "@/components/views/Events";
import YourInfoView from "@/components/views/YourInfo";
import SettingsView from "@/components/views/Settings";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useCooldownCountdown } from "@/hooks/useCooldownCountdown";

const VALID_TABS: readonly TabType[] = [
  "overview",
  "attendance",
  "timetable-calendar",
  "courses",
  "question-bank",
  "exam-timetable",
  "internal-marks",
  "cgpa",
  "events",
  "info",
  "settings",
];

function DashboardShell() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { session, loading: authLoading, dataVersion, refreshSession, bumpDataVersion, logout } =
    useAuth();
  const { prefs, tokens, effectiveAnimation } = usePreferences();

  const showSyncStatusNotice = isSyncStatusNoticeEnabled();
  const urlTab = searchParams.get("tab") as TabType | null;
  const [selectedTab, setSelectedTab] = useState<TabType | null>(null);
  const [reauthOpen, setReauthOpen] = useState(false);
  const [reauthReason, setReauthReason] = useState<"sync_needed" | "password_changed">(
    "sync_needed"
  );
  const [reauthTargetUrl, setReauthTargetUrl] = useState<string | null>("/sync");
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const [backgroundSyncRunId, setBackgroundSyncRunId] = useState<string | null>(null);
  const [autoSyncPrompt, setAutoSyncPrompt] = useState<
    "password_changed" | "reauth_required" | null
  >(null);
  const [dismissedStalePrompt, setDismissedStalePrompt] = useState(false);

  const bgEsRef = useRef<EventSource | null>(null);
  const autoCheckInFlightRef = useRef<boolean>(false);
  const mountedRef = useRef<boolean>(true);

  const activeTab: TabType =
    selectedTab ??
    (urlTab && VALID_TABS.includes(urlTab) ? urlTab : prefs.defaultLandingTab || "overview");

  const manualCooldownSeconds = useCooldownCountdown(
    syncStatus?.manualSyncCooldownSeconds ?? session?.manualSyncCooldownSeconds,
    syncStatus?.manualSyncCooldownUntil ?? session?.manualSyncCooldownUntil
  );
  const failedRetryCooldownSeconds = useCooldownCountdown(
    syncStatus?.failedRetryCooldownSeconds ?? session?.failedRetryCooldownSeconds,
    syncStatus?.failedRetryCooldownUntil ?? session?.failedRetryCooldownUntil
  );

  const isBackgroundSyncing = Boolean(
    backgroundSyncRunId || syncStatus?.isRunning || session?.activeSyncRunId
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      bgEsRef.current?.close();
    };
  }, []);

  // Auth & Post-Login Full Sync Guard
  useEffect(() => {
    if (authLoading) return;
    if (!session?.authenticated) {
      router.replace("/");
    } else if (!session.isDemo && (session.loginSyncPending || !session.hasSyncedData)) {
      router.replace("/sync");
    }
  }, [authLoading, session, router]);

  function setActiveTab(tab: TabType) {
    setSelectedTab(tab);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", tab);
      window.history.replaceState(null, "", url.toString());
    }
  }

  // Load persisted sync status & cooldowns
  useEffect(() => {
    if (authLoading || !session?.authenticated || session.isDemo) return;
    let cancelled = false;
    getSyncStatus()
      .then((res) => {
        if (cancelled) return;
        setSyncStatus(res);
        if (res.passwordChangedRequired) {
          setAutoSyncPrompt("password_changed");
        }
      })
      .catch(() => {
        // Non-blocking status display
      });
    return () => {
      cancelled = true;
    };
  }, [
    authLoading,
    session?.authenticated,
    session?.isDemo,
    session?.lastSyncedAt,
    dataVersion,
  ]);

  // Attach to a running background sync and refresh dashboard views seamlessly on completion
  const attachToBackgroundSync = useCallback(
    (initialRunId: string) => {
      const connect = (runId: string) => {
        if (!mountedRef.current) return;
        setBackgroundSyncRunId(runId);
        bgEsRef.current?.close();
        const es = new EventSource(getSyncStreamUrl({ mode: "attach", runId }), {
          withCredentials: true,
        });
        bgEsRef.current = es;

        const finishAndRefresh = (payload?: SyncCompletePayload) => {
          es.close();
          if (bgEsRef.current === es) bgEsRef.current = null;
          if (!mountedRef.current) return;
          setBackgroundSyncRunId(null);
          if (payload?.passwordChangedRequired || payload?.errorCode === "password_changed") {
            setAutoSyncPrompt("password_changed");
          } else if (payload?.reauthRequired || payload?.errorCode === "reauth_required") {
            setAutoSyncPrompt("reauth_required");
          } else {
            setAutoSyncPrompt(null);
          }
          bumpDataVersion();
          void refreshSession();
          void getSyncStatus()
            .then((snap) => {
              if (mountedRef.current) setSyncStatus(snap);
            })
            .catch(() => {});
        };

        es.addEventListener("sync_complete", (ev) => {
          try {
            const payload = JSON.parse((ev as MessageEvent).data) as SyncCompletePayload;
            finishAndRefresh(payload);
          } catch {
            finishAndRefresh();
          }
        });

        es.addEventListener("sync_error", () => {
          finishAndRefresh();
        });

        es.onerror = () => {
          es.close();
          if (bgEsRef.current === es) bgEsRef.current = null;
          // Poll once shortly after SSE drops to detect completion without breaking saved views
          window.setTimeout(() => {
            if (!mountedRef.current) return;
            void getSyncStatus()
              .then((snap) => {
                if (!mountedRef.current) return;
                setSyncStatus(snap);
                if (!snap.isRunning) {
                  setBackgroundSyncRunId(null);
                  if (snap.passwordChangedRequired) {
                    setAutoSyncPrompt("password_changed");
                  }
                  bumpDataVersion();
                  void refreshSession();
                } else if (snap.runId) {
                  connect(snap.runId);
                }
              })
              .catch(() => {
                if (mountedRef.current) setBackgroundSyncRunId(null);
              });
          }, 2500);
        };
      };

      connect(initialRunId);
    },
    [bumpDataVersion, refreshSession]
  );

  // Trigger background sync automatically when returning to the site or leaving a tab open
  // and the last successful sync exceeds the configured stale threshold (default 6h).
  const checkAndTriggerStaleSync = useCallback(async () => {
    if (
      authLoading ||
      !session?.authenticated ||
      session.isDemo ||
      !session.hasSyncedData ||
      session.loginSyncPending ||
      session.passwordChangedRequired ||
      autoCheckInFlightRef.current ||
      backgroundSyncRunId
    ) {
      return;
    }

    const thresholdHours = session.staleSyncThresholdHours ?? 6;
    const lastSuccess =
      syncStatus?.lastSuccessfulSyncAt ?? session.lastSuccessfulSyncAt ?? session.lastSyncedAt;
    const locallyStale =
      Boolean(session.isDataStale) || isSyncDataStale(lastSuccess, thresholdHours);
    if (!locallyStale) {
      return;
    }

    autoCheckInFlightRef.current = true;
    try {
      const res = await triggerAutoSync();
      if (!mountedRef.current) return;
      if ((res.started || res.alreadyRunning) && res.runId) {
        setAutoSyncPrompt(null);
        setDismissedStalePrompt(false);
        attachToBackgroundSync(res.runId);
      } else if (res.reason === "password_changed" || res.passwordChangedRequired) {
        setAutoSyncPrompt("password_changed");
        void refreshSession();
      } else if (res.reason === "reauth_required" || res.reauthRequired) {
        setAutoSyncPrompt("reauth_required");
      }
    } catch {
      // Never disturb saved dashboard data if background trigger fails
    } finally {
      autoCheckInFlightRef.current = false;
    }
  }, [
    authLoading,
    session,
    syncStatus?.lastSuccessfulSyncAt,
    backgroundSyncRunId,
    attachToBackgroundSync,
    refreshSession,
    setAutoSyncPrompt,
    setDismissedStalePrompt,
  ]);

  // Run stale-data check on initial return, tab visibility/focus return, reconnect, and periodic tick for long-open tabs
  useEffect(() => {
    if (authLoading || !session?.authenticated || session.isDemo || !session.hasSyncedData) return;

    const initialTimer = window.setTimeout(() => {
      void checkAndTriggerStaleSync();
    }, 0);

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void checkAndTriggerStaleSync();
      }
    };
    const onFocusOrOnline = () => {
      void checkAndTriggerStaleSync();
    };

    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", onFocusOrOnline);
    window.addEventListener("online", onFocusOrOnline);
    const intervalId = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void checkAndTriggerStaleSync();
      }
    }, 60_000);

    return () => {
      window.clearTimeout(initialTimer);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", onFocusOrOnline);
      window.removeEventListener("online", onFocusOrOnline);
      window.clearInterval(intervalId);
    };
  }, [
    authLoading,
    session?.authenticated,
    session?.isDemo,
    session?.hasSyncedData,
    checkAndTriggerStaleSync,
  ]);

  function handleTriggerSync() {
    if (session?.isDemo) return;
    if (isBackgroundSyncing) {
      router.push("/sync?mode=attach");
      return;
    }
    if (manualCooldownSeconds > 0) return;

    if (session?.passwordChangedRequired || autoSyncPrompt === "password_changed") {
      setReauthReason("password_changed");
      setReauthTargetUrl("/sync");
      setReauthOpen(true);
      return;
    }
    if (session?.hasLivePortalSession || session?.hasStoredCredential) {
      router.push("/sync");
    } else {
      setReauthReason("sync_needed");
      setReauthTargetUrl("/sync");
      setReauthOpen(true);
    }
  }

  function handleRetryFailedOnly() {
    if (session?.isDemo) return;
    if (failedRetryCooldownSeconds > 0) return;

    if (session?.passwordChangedRequired || autoSyncPrompt === "password_changed") {
      setReauthReason("password_changed");
      setReauthTargetUrl("/sync?mode=retry_failed");
      setReauthOpen(true);
      return;
    }
    if (
      (session?.hasLivePortalSession || session?.hasStoredCredential) &&
      !syncStatus?.reauthRequired
    ) {
      router.push("/sync?mode=retry_failed");
    } else {
      setReauthReason("sync_needed");
      setReauthTargetUrl("/sync?mode=retry_failed");
      setReauthOpen(true);
    }
  }

  async function handleExitDemo() {
    await logout();
    router.replace("/");
  }

  if (authLoading || !session?.authenticated) {
    return (
      <div className="h-screen w-full bg-[var(--ec-bg)] flex items-center justify-center ec-text-14 text-[var(--ec-muted)]">
        Checking session…
      </div>
    );
  }

  const isDemo = Boolean(session.isDemo);
  const effectivePasswordChanged = Boolean(
    session.passwordChangedRequired || autoSyncPrompt === "password_changed"
  );
  const showStaleReauthBanner =
    !isDemo &&
    !isBackgroundSyncing &&
    !effectivePasswordChanged &&
    autoSyncPrompt === "reauth_required" &&
    !dismissedStalePrompt;

  const renderView = () => {
    switch (activeTab) {
      case "overview":
        return <OverviewView onNavigate={setActiveTab} />;
      case "attendance":
        return <AttendanceView />;
      case "timetable-calendar":
        return <TimetableCalendarView />;
      case "courses":
        return <Course />;
      case "question-bank":
        return <QuestionBank />;
      case "exam-timetable":
        return <ExamTimetableView />;
      case "internal-marks":
        return <InternalMarksView />;
      case "cgpa":
        return <CgpaResultsView />;
      case "info":
        return <YourInfoView />;
      case "settings":
        return <SettingsView />;
      case "events":
        return <EventsView />;
      default:
        return <OverviewView onNavigate={setActiveTab} />;
    }
  };

  return (
    <ClickSpark
      sparkColor={[tokens.primary, tokens.accent]}
      sparkSize={8}
      sparkRadius={15}
      sparkCount={6}
      disabled={effectiveAnimation !== "full"}
    >
      <div className="relative page flex h-screen overflow-hidden bg-[var(--ec-bg)] text-[var(--ec-text)]">
        <AmbientBackground intensity={0.22} />

        {/* Floating collapsible desktop sidebar */}
        <div className="relative z-20 flex shrink-0">
          <SideBar
            activeTab={activeTab}
            setActiveTab={setActiveTab}
            onTriggerSync={handleTriggerSync}
            manualCooldownSeconds={manualCooldownSeconds}
            backgroundSyncing={isBackgroundSyncing}
          />
        </div>

        {/* Main scrollable content area with cached-status banner & smooth tab transitions */}
        <main
          data-ec-scroll-container="true"
          className="relative z-10 flex-1 min-w-0 overflow-y-auto custom-scrollbar p-4 sm:p-6 md:p-8 pb-28 min-[850px]:pb-10"
        >
          {/* Demo Mode Banner OR Background Sync / Password Changed / Stale Data Notices */}
          {isDemo ? (
            <div
              role="status"
              className="max-w-[1440px] mx-auto mb-5 rounded-2xl border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ec-text-14"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-exemption) 55%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
              }}
            >
              <div className="flex items-start gap-2.5">
                <FlaskConical
                  className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5"
                  aria-hidden="true"
                />
                <div>
                  <p className="font-bold text-[var(--ec-text)] flex flex-wrap items-center gap-2">
                    <span className="rounded-full bg-[var(--ec-exemption)] px-2 py-0.5 font-mono text-[11px] font-extrabold uppercase text-black">
                      Demo
                    </span>
                    <span>Viewing invented sample student data</span>
                  </p>
                  <p className="ec-text-12 text-[var(--ec-muted)] mt-0.5">
                    Demo Mode never connects to the college portal, never touches real records, and
                    cannot access admin pages.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => void handleExitDemo()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-absent)] hover:text-[var(--ec-absent)] transition cursor-pointer shrink-0 self-start sm:self-auto"
              >
                <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                Exit Demo
              </button>
            </div>
          ) : (
            <>
              {isBackgroundSyncing && !showSyncStatusNotice && (
                <div
                  role="status"
                  className="max-w-[1440px] mx-auto mb-4 rounded-2xl border px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 ec-text-12"
                  style={{
                    borderColor: "color-mix(in srgb, var(--ec-primary) 40%, transparent)",
                    backgroundColor: "color-mix(in srgb, var(--ec-primary) 10%, transparent)",
                  }}
                >
                  <div className="flex items-center gap-2">
                    <Loader2 className="h-4 w-4 text-[var(--ec-primary)] animate-spin shrink-0" />
                    <span className="font-semibold text-[var(--ec-text)]">
                      Syncing fresh portal data in the background while showing your saved data…
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => router.push("/sync?mode=attach")}
                    className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 font-semibold text-[var(--ec-primary)] hover:border-[var(--ec-primary)] transition cursor-pointer"
                  >
                    View progress
                  </button>
                </div>
              )}

              {effectivePasswordChanged && (
                <div
                  role="alert"
                  className="max-w-[1440px] mx-auto mb-4 rounded-2xl border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ec-text-14"
                  style={{
                    borderColor: "color-mix(in srgb, var(--ec-exemption) 55%, transparent)",
                    backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
                  }}
                >
                  <div className="flex items-start gap-2.5">
                    <KeyRound
                      className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                    <div>
                      <p className="font-bold text-[var(--ec-text)]">
                        Portal password changed — saved data still available
                      </p>
                      <p className="ec-text-12 text-[var(--ec-muted)] mt-0.5">
                        Your old saved password was cleared and not retried. Enter your new PSG Tech
                        password whenever you&apos;re ready to sync again.
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setReauthReason("password_changed");
                      setReauthTargetUrl(null);
                      setReauthOpen(true);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white hover:brightness-110 transition cursor-pointer shrink-0 self-start sm:self-auto"
                  >
                    <RefreshCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    Update Password &amp; Sync
                  </button>
                </div>
              )}

              {showStaleReauthBanner && (
                <div
                  role="status"
                  className="max-w-[1440px] mx-auto mb-4 rounded-2xl border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ec-text-14"
                  style={{
                    borderColor: "color-mix(in srgb, var(--ec-border) 90%, transparent)",
                    backgroundColor: "var(--ec-surface)",
                  }}
                >
                  <div className="flex items-start gap-2.5">
                    <AlertTriangle
                      className="h-5 w-5 text-[var(--ec-primary)] shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                    <div>
                      <p className="font-semibold text-[var(--ec-text)]">
                        Saved data is over{" "}
                        {formatStaleThresholdLabel(session.staleSyncThresholdHours ?? 6)} old
                      </p>
                      <p className="ec-text-12 text-[var(--ec-muted)] mt-0.5">
                        Enter your PSG Tech password to refresh in the background, or keep browsing
                        your saved data.
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0 self-start sm:self-auto">
                    <button
                      type="button"
                      onClick={() => {
                        setReauthReason("sync_needed");
                        setReauthTargetUrl(null);
                        setReauthOpen(true);
                      }}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white hover:brightness-110 transition cursor-pointer"
                    >
                      <RefreshCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Refresh Data
                    </button>
                    <button
                      type="button"
                      aria-label="Dismiss stale data notice"
                      onClick={() => setDismissedStalePrompt(true)}
                      className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              )}

              {showSyncStatusNotice && (
                <DashboardSyncStatusNotice
                  enabled={showSyncStatusNotice}
                  isDemo={isDemo}
                  session={session}
                  syncStatus={syncStatus}
                  manualCooldownSeconds={manualCooldownSeconds}
                  failedRetryCooldownSeconds={failedRetryCooldownSeconds}
                  onViewLiveProgress={() => router.push("/sync?mode=attach")}
                  onTriggerSync={handleTriggerSync}
                  onRetryFailed={handleRetryFailedOnly}
                />
              )}
            </>
          )}

          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={effectiveAnimation === "off" ? false : { opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={effectiveAnimation === "off" ? undefined : { opacity: 0, y: -6 }}
              transition={{ duration: effectiveAnimation === "reduced" ? 0.12 : 0.22 }}
            >
              {renderView()}
            </motion.div>
          </AnimatePresence>

          <NavBar
            activeTab={activeTab}
            setActiveTab={setActiveTab}
            onTriggerSync={handleTriggerSync}
            manualCooldownSeconds={manualCooldownSeconds}
            backgroundSyncing={isBackgroundSyncing}
          />
        </main>

        <ReauthModal
          open={reauthOpen}
          rollNumber={session.rollNumber}
          reason={reauthReason}
          defaultStoreConsent={
            reauthReason === "password_changed" ? true : Boolean(session.hasStoredCredential)
          }
          onClose={() => setReauthOpen(false)}
          onSuccess={() => {
            setReauthOpen(false);
            setAutoSyncPrompt(null);
            setDismissedStalePrompt(false);
            void refreshSession();
            if (reauthTargetUrl) {
              router.push(reauthTargetUrl);
            } else {
              // Trigger background sync right away while staying on the dashboard!
              void triggerAutoSync().then((res) => {
                if ((res.started || res.alreadyRunning) && res.runId) {
                  attachToBackgroundSync(res.runId);
                } else {
                  router.push("/sync");
                }
              });
            }
          }}
        />
      </div>
    </ClickSpark>
  );
}

export default function DashboardPage() {
  return (
    <Suspense
      fallback={
        <div className="h-screen w-full bg-[var(--ec-bg)] flex items-center justify-center ec-text-14 text-[var(--ec-muted)]">
          Loading CampusOS…
        </div>
      }
    >
      <DashboardShell />
    </Suspense>
  );
}
