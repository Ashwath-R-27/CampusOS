"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  FlaskConical,
  Loader2,
  LogOut,
  RefreshCcw,
  XCircle,
} from "lucide-react";
import { getSyncStatus } from "~/services";
import { formatDatasetSyncTimeIst, formatSyncOutcomeLabel } from "~/lib/sync-status";
import type { SyncStatusResponse } from "~/types";
import SideBar, { TabType } from "@/components/Sidebar";
import NavBar from "@/components/Bottombar";
import ClickSpark from "@/components/reactbits/ClickSpark";
import { AmbientBackground } from "@/components/ui/AmbientBackground";
import { ReauthModal } from "@/components/ui/ReauthModal";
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

function formatSyncedIst(iso: string | null | undefined): string {
  if (!iso) return "Not synced yet";
  try {
    return (
      new Date(iso).toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      }) + " IST"
    );
  } catch {
    return iso;
  }
}

function DashboardShell() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { session, loading: authLoading, dataVersion, logout } = useAuth();
  const { prefs, tokens, effectiveAnimation } = usePreferences();

  const urlTab = searchParams.get("tab") as TabType | null;
  const [selectedTab, setSelectedTab] = useState<TabType | null>(null);
  const [reauthOpen, setReauthOpen] = useState(false);
  const [reauthTargetUrl, setReauthTargetUrl] = useState<string>("/sync");
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const [showSyncDetails, setShowSyncDetails] = useState(false);

  const activeTab: TabType =
    selectedTab ??
    (urlTab && VALID_TABS.includes(urlTab) ? urlTab : prefs.defaultLandingTab || "overview");

  // Auth & Pre-Sync Guard
  useEffect(() => {
    if (authLoading) return;
    if (!session?.authenticated) {
      router.replace("/");
    } else if (!session.hasSyncedData) {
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

  // Load persisted per-dataset sync status (timestamps, outcome, failed items)
  useEffect(() => {
    if (authLoading || !session?.authenticated || session.isDemo) return;
    let cancelled = false;
    getSyncStatus()
      .then((res) => {
        if (!cancelled) setSyncStatus(res);
      })
      .catch(() => {
        // Non-blocking status display
      });
    return () => {
      cancelled = true;
    };
  }, [authLoading, session?.authenticated, session?.isDemo, session?.lastSyncedAt, dataVersion]);

  function handleTriggerSync() {
    if (session?.isDemo) return;
    if (syncStatus?.isRunning || session?.activeSyncRunId) {
      router.push("/sync?mode=attach");
      return;
    }
    if (session?.hasLivePortalSession || session?.hasStoredCredential) {
      router.push("/sync");
    } else {
      setReauthTargetUrl("/sync");
      setReauthOpen(true);
    }
  }

  function handleRetryFailedOnly() {
    if (session?.isDemo) return;
    if (
      (session?.hasLivePortalSession || session?.hasStoredCredential) &&
      !syncStatus?.reauthRequired
    ) {
      router.push("/sync?mode=retry_failed");
    } else {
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
  const effectiveOutcome =
    syncStatus?.overallStatus && syncStatus.overallStatus !== "idle"
      ? syncStatus.overallStatus
      : session.syncOutcome ??
        (session.lastSyncStatus === "ok"
          ? "success"
          : session.lastSyncStatus === "partial"
            ? "partly_synced"
            : session.lastSyncStatus === "portal_unavailable" ||
                session.lastSyncStatus === "portal_throttled" ||
                session.lastSyncStatus === "session_expired"
              ? "failed"
              : null);
  const failedSyncSteps = syncStatus?.failedSteps ?? session.failedSyncSteps ?? [];
  const isPortalDegraded =
    !isDemo &&
    ((session.portalThrottledForSeconds ?? 0) > 0 ||
      effectiveOutcome === "partly_synced" ||
      effectiveOutcome === "failed" ||
      session.lastSyncStatus === "portal_unavailable" ||
      session.lastSyncStatus === "portal_throttled" ||
      session.lastSyncStatus === "partial" ||
      session.lastSyncStatus === "session_expired");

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
          />
        </div>

        {/* Main scrollable content area with cached-status banner & smooth tab transitions */}
        <main
          data-ec-scroll-container="true"
          className="relative z-10 flex-1 min-w-0 overflow-y-auto custom-scrollbar p-4 sm:p-6 md:p-8 pb-28 min-[850px]:pb-10"
        >
          {/* Demo Mode Banner OR Cached Data / Portal Outage Banner */}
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
          ) : !isDemo && (syncStatus?.isRunning || session.activeSyncRunId) ? (
            <div
              role="status"
              className="max-w-[1440px] mx-auto mb-5 rounded-2xl border px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ec-text-14"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-primary) 45%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-primary) 10%, transparent)",
              }}
            >
              <div className="flex items-center gap-2.5">
                <Loader2 className="h-4 w-4 text-[var(--ec-primary)] animate-spin shrink-0" />
                <span className="font-semibold text-[var(--ec-text)]">
                  Portal sync is running in the background…
                </span>
              </div>
              <button
                type="button"
                onClick={() => router.push("/sync?mode=attach")}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white cursor-pointer shrink-0 self-start sm:self-auto"
              >
                View Live Progress
              </button>
            </div>
          ) : isPortalDegraded ? (
            <div
              role="status"
              className="max-w-[1440px] mx-auto mb-5 rounded-2xl border px-4 py-3 space-y-3 ec-text-14"
              style={{
                borderColor:
                  effectiveOutcome === "failed"
                    ? "color-mix(in srgb, var(--ec-absent) 45%, transparent)"
                    : "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                backgroundColor:
                  effectiveOutcome === "failed"
                    ? "color-mix(in srgb, var(--ec-absent) 10%, transparent)"
                    : "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
              }}
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  {effectiveOutcome === "failed" ? (
                    <XCircle
                      className="h-5 w-5 text-[var(--ec-absent)] shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                  ) : (
                    <AlertTriangle
                      className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                  )}
                  <div>
                    <p className="font-semibold text-[var(--ec-text)] flex flex-wrap items-center gap-2">
                      <span className="rounded-full border border-current/30 px-2 py-0.5 ec-text-12 font-bold">
                        {formatSyncOutcomeLabel(effectiveOutcome)}
                      </span>
                      <span>
                        {(session.portalThrottledForSeconds ?? 0) > 0
                          ? `College portal is busy (wait ~${session.portalThrottledForSeconds}s) — showing cached data.`
                          : effectiveOutcome === "partly_synced"
                            ? `${failedSyncSteps.length} dataset(s) failed on last sync — cached data preserved.`
                            : "Last sync failed — showing your cached data."}
                      </span>
                    </p>
                    <p className="ec-text-12 font-mono text-[var(--ec-muted)] mt-0.5">
                      Last synced: {formatSyncedIst(session.lastSyncedAt)}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0 self-start sm:self-auto">
                  {syncStatus && syncStatus.datasets.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setShowSyncDetails((v) => !v)}
                      className="inline-flex items-center gap-1 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-2 ec-text-12 font-semibold text-[var(--ec-text)] cursor-pointer"
                    >
                      Details
                      {showSyncDetails ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                  )}
                  {failedSyncSteps.length > 0 ? (
                    <button
                      type="button"
                      onClick={handleRetryFailedOnly}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white cursor-pointer"
                    >
                      <RefreshCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Retry Failed ({failedSyncSteps.length})
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={handleTriggerSync}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer"
                    >
                      <RefreshCcw className="h-3.5 w-3.5 text-[var(--ec-primary)]" aria-hidden="true" />
                      Try Sync
                    </button>
                  )}
                </div>
              </div>
              {showSyncDetails && syncStatus && (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2 pt-2 border-t border-[var(--ec-border)]/60">
                  {syncStatus.datasets.map((ds) => (
                    <div
                      key={ds.key}
                      className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-2 space-y-0.5"
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="ec-text-12 font-semibold text-[var(--ec-text)] truncate">
                          {ds.label}
                        </span>
                        {ds.state === "error" ? (
                          <AlertTriangle className="h-3.5 w-3.5 text-[var(--ec-absent)] shrink-0" />
                        ) : (
                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ec-present)] shrink-0" />
                        )}
                      </div>
                      <p className="text-[11px] font-mono text-[var(--ec-muted)] truncate">
                        {formatDatasetSyncTimeIst(ds.lastSyncedAt)}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : session.lastSyncedAt ? (
            <div className="max-w-[1440px] mx-auto mb-4 space-y-2">
              <div className="flex items-center justify-end gap-2 ec-text-12 font-mono text-[var(--ec-muted)]">
                <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ec-present)]" aria-hidden="true" />
                <span className="font-semibold text-[var(--ec-present)]">
                  {formatSyncOutcomeLabel(effectiveOutcome || "success")}
                </span>
                <span>·</span>
                <Clock3 className="h-3.5 w-3.5 text-[var(--ec-primary)]" aria-hidden="true" />
                <span>Last synced: {formatSyncedIst(session.lastSyncedAt)}</span>
                {syncStatus && syncStatus.datasets.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setShowSyncDetails((v) => !v)}
                    className="inline-flex items-center gap-0.5 text-[var(--ec-primary)] hover:underline cursor-pointer ml-1"
                  >
                    {showSyncDetails ? "Hide" : "Datasets"}
                    {showSyncDetails ? (
                      <ChevronUp className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5" />
                    )}
                  </button>
                )}
              </div>
              {showSyncDetails && syncStatus && (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-3">
                  {syncStatus.datasets.map((ds) => (
                    <div
                      key={ds.key}
                      className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 space-y-0.5"
                    >
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="ec-text-12 font-semibold text-[var(--ec-text)] truncate">
                          {ds.label}
                        </span>
                        <CheckCircle2 className="h-3.5 w-3.5 text-[var(--ec-present)] shrink-0" />
                      </div>
                      <p className="text-[11px] font-mono text-[var(--ec-muted)] truncate">
                        {formatDatasetSyncTimeIst(ds.lastSyncedAt)}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : null}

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
          />
        </main>

        <ReauthModal
          open={reauthOpen}
          rollNumber={session.rollNumber}
          onClose={() => setReauthOpen(false)}
          onSuccess={() => {
            setReauthOpen(false);
            router.push(reauthTargetUrl);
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
