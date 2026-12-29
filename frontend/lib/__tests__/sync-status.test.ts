import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import {
  computeRemainingCooldownSeconds,
  computeSyncProgressPct,
  deriveSyncOutcome,
  formatAttendanceUpToLabel,
  formatCooldownCountdown,
  formatDatasetSyncTimeIst,
  formatStaleThresholdLabel,
  formatSyncOutcomeLabel,
  getFailedStepKeys,
  getStepVisualStatus,
  getSyncScreenHeading,
  isStepRefreshedInRun,
  isSyncDataStale,
  isSyncStatusNoticeEnabled,
} from "../sync-status";
import { DashboardSyncStatusNotice } from "@/components/sync/DashboardSyncStatusNotice";
import type { AuthSession, SyncStatusResponse, SyncStepInfo } from "~/types";

const makeSteps = (states: Array<SyncStepInfo["state"]>): SyncStepInfo[] =>
  states.map((state, idx) => ({
    key: `step_${idx}`,
    label: `Step ${idx}`,
    state,
  }));

const ORIGINAL_FLAG = process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS;

afterEach(() => {
  if (ORIGINAL_FLAG === undefined) {
    delete process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS;
  } else {
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = ORIGINAL_FLAG;
  }
});

const baseSession: AuthSession = {
  authenticated: true,
  rollNumber: "25Z001",
  name: "Test Student",
  batch: "2025-2029",
  programme: "BE CSE",
  hasPhoto: false,
  photoUrl: null,
  hasSyncedData: true,
  rememberMe: false,
  lastSyncedAt: "2026-12-26T17:00:00+00:00",
  lastSyncStatus: "partial",
  syncOutcome: "partly_synced",
  failedSyncSteps: ["attendance"],
  hasLivePortalSession: true,
  hasStoredCredential: false,
  isDemo: false,
};

const partlySyncedStatus: SyncStatusResponse = {
  isRunning: false,
  runId: "run-1",
  mode: "full",
  overallStatus: "partly_synced",
  startedAt: "2026-12-26T16:59:00+00:00",
  finishedAt: "2026-12-26T17:00:00+00:00",
  lastSyncedAt: "2026-12-26T17:00:00+00:00",
  lastSyncStatus: "partial",
  errorCode: null,
  errorMessage: null,
  reauthRequired: false,
  portalThrottledForSeconds: 0,
  portalThrottleReason: null,
  completedCount: 10,
  totalCount: 10,
  failedSteps: ["attendance"],
  prunedSimulationsCount: 0,
  datasets: [
    {
      key: "profile",
      label: "Profile & Photo",
      state: "done",
      status: "ready",
      lastSyncedAt: "2026-12-26T17:00:00+00:00",
    },
    {
      key: "attendance",
      label: "Attendance Standing",
      state: "error",
      status: "error",
      message: "Portal timeout",
      lastSyncedAt: "2026-12-25T17:00:00+00:00",
      preservedCached: true,
    },
    {
      key: "seating",
      label: "Exam Hall Seating",
      state: "not_published",
      status: "not_published",
      message: "Yet to be Published",
      lastSyncedAt: "2026-12-26T17:00:00+00:00",
    },
  ],
};

describe("sync-status helpers", () => {
  it("classifies Success, Partly synced, Failed, and Running accurately", () => {
    expect(deriveSyncOutcome(makeSteps(["done", "not_published", "done"]))).toBe("success");
    expect(deriveSyncOutcome(makeSteps(["done", "error", "done"]))).toBe("partly_synced");
    expect(deriveSyncOutcome(makeSteps(["error", "error", "error"]))).toBe("failed");
    expect(deriveSyncOutcome(makeSteps(["done", "running", "pending"]))).toBe("running");
    expect(deriveSyncOutcome(makeSteps(["pending", "pending"]))).toBe("idle");
  });

  it("formats exact user-facing labels for outcomes", () => {
    expect(formatSyncOutcomeLabel("success")).toBe("Success");
    expect(formatSyncOutcomeLabel("partly_synced")).toBe("Partly synced");
    expect(formatSyncOutcomeLabel("failed")).toBe("Failed");
    expect(formatSyncOutcomeLabel("running")).toBe("Syncing");
    expect(formatSyncOutcomeLabel(null)).toBe("Not synced");
  });

  it("extracts only failed step keys for failed-only retry", () => {
    const steps: SyncStepInfo[] = [
      { key: "profile", label: "Profile", state: "done" },
      { key: "attendance", label: "Attendance", state: "error" },
      { key: "seating", label: "Seating", state: "not_published" },
      { key: "holidays", label: "Holidays", state: "error" },
    ];
    expect(getFailedStepKeys(steps)).toEqual(["attendance", "holidays"]);
  });

  it("formats dataset last sync timestamp or Never synced", () => {
    expect(formatDatasetSyncTimeIst(null)).toBe("Never synced");
    expect(formatDatasetSyncTimeIst(undefined)).toBe("Never synced");
    const formatted = formatDatasetSyncTimeIst("2026-12-26T17:00:00+00:00");
    expect(formatted).toContain("IST");
    expect(formatted).toContain("Dec");
  });

  it("defaults NEXT_PUBLIC_SHOW_SYNC_STATUS to NO and enables only on YES", () => {
    delete process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS;
    expect(isSyncStatusNoticeEnabled()).toBe(false);
    expect(isSyncStatusNoticeEnabled(undefined)).toBe(false);
    expect(isSyncStatusNoticeEnabled("")).toBe(false);
    expect(isSyncStatusNoticeEnabled("NO")).toBe(false);
    expect(isSyncStatusNoticeEnabled("no")).toBe(false);
    expect(isSyncStatusNoticeEnabled("false")).toBe(false);
    expect(isSyncStatusNoticeEnabled("YES")).toBe(true);
    expect(isSyncStatusNoticeEnabled(" yes ")).toBe(true);

    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "NO";
    expect(isSyncStatusNoticeEnabled()).toBe(false);
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "YES";
    expect(isSyncStatusNoticeEnabled()).toBe(true);
  });

  it("formats saved attendance freshness label as Attendance up to <date>", () => {
    expect(formatAttendanceUpToLabel("2026-12-09")).toBe("Attendance up to 09-12-2026");
    expect(formatAttendanceUpToLabel("09-12-2026")).toBe("Attendance up to 09-12-2026");
    expect(formatAttendanceUpToLabel("")).toBe("Saved attendance snapshot");
    expect(formatAttendanceUpToLabel(null)).toBe("Saved attendance snapshot");
  });

  it("marks green tick only for steps refreshed in this run, unpublished as Yet to be Published, and failed/stale as not_refreshed", () => {
    const refreshed: SyncStepInfo = { key: "timetable", label: "Timetable", state: "done", refreshedInRun: true, preservedCached: false };
    const failedKeptOld: SyncStepInfo = { key: "profile", label: "Profile", state: "error", refreshedInRun: false, preservedCached: true };
    const staleCachedDone: SyncStepInfo = { key: "grades", label: "Grades", state: "done", refreshedInRun: false, preservedCached: true };
    const unpublished: SyncStepInfo = { key: "attendance", label: "Attendance", state: "not_published", refreshedInRun: false };

    expect(isStepRefreshedInRun(refreshed)).toBe(true);
    expect(getStepVisualStatus(refreshed)).toBe("refreshed");

    expect(isStepRefreshedInRun(failedKeptOld)).toBe(false);
    expect(getStepVisualStatus(failedKeptOld)).toBe("not_refreshed");

    expect(isStepRefreshedInRun(staleCachedDone)).toBe(false);
    expect(getStepVisualStatus(staleCachedDone)).toBe("not_refreshed");

    expect(isStepRefreshedInRun(unpublished)).toBe(false);
    expect(getStepVisualStatus(unpublished)).toBe("yet_to_be_published");
  });

  it("never shows 100% or Ready/Complete together with a failure, while unpublished counts toward 100%", () => {
    const allOkWithUnpublished: SyncStepInfo[] = [
      { key: "profile", label: "Profile", state: "done", refreshedInRun: true },
      { key: "attendance", label: "Attendance", state: "not_published", refreshedInRun: false },
    ];
    expect(computeSyncProgressPct(allOkWithUnpublished, { isFinished: true, hasFailure: false })).toBe(100);
    expect(
      getSyncScreenHeading({
        reconnecting: false,
        isFinished: true,
        finalOutcome: "success",
        reauthRequired: false,
        hasFailure: false,
        hasSyncedData: true,
        showSyncStatusNotice: false,
      })
    ).toBe("Your CampusOS Is Ready");

    const partlyFailed: SyncStepInfo[] = [
      { key: "profile", label: "Profile", state: "error", refreshedInRun: false, preservedCached: true },
      { key: "grades", label: "Grades", state: "error", refreshedInRun: false, preservedCached: true },
      { key: "timetable", label: "Timetable", state: "done", refreshedInRun: true },
      { key: "attendance", label: "Attendance", state: "not_published", refreshedInRun: false },
    ];
    expect(computeSyncProgressPct(partlyFailed, { isFinished: true, hasFailure: true })).toBe(50);
    expect(computeSyncProgressPct(partlyFailed, { isFinished: false, hasFailure: true })).toBe(99);

    const headingNoFlagReauth = getSyncScreenHeading({
      reconnecting: false,
      isFinished: true,
      finalOutcome: "partly_synced",
      reauthRequired: true,
      hasFailure: true,
      hasSyncedData: true,
      showSyncStatusNotice: false,
    });
    expect(headingNoFlagReauth).toBe("Sign In Required");
    expect(headingNoFlagReauth).not.toContain("Ready");
    expect(headingNoFlagReauth).not.toContain("Partly");

    const headingNoFlagIncomplete = getSyncScreenHeading({
      reconnecting: false,
      isFinished: true,
      finalOutcome: "partly_synced",
      reauthRequired: false,
      hasFailure: true,
      hasSyncedData: true,
      showSyncStatusNotice: false,
    });
    expect(headingNoFlagIncomplete).toBe("Sync Incomplete");
    expect(headingNoFlagIncomplete).not.toContain("Ready");
  });

  it("formats cooldown countdowns and calculates remaining seconds accurately", () => {
    expect(formatCooldownCountdown(0)).toBe("00:00");
    expect(formatCooldownCountdown(-5)).toBe("00:00");
    expect(formatCooldownCountdown(59)).toBe("00:59");
    expect(formatCooldownCountdown(60)).toBe("01:00");
    expect(formatCooldownCountdown(600)).toBe("10:00");
    expect(formatCooldownCountdown(605.2)).toBe("10:06");

    const nowMs = Date.parse("2026-12-29T12:00:00.000Z");
    expect(computeRemainingCooldownSeconds(null, nowMs)).toBe(0);
    expect(computeRemainingCooldownSeconds("not-a-date", nowMs)).toBe(0);
    expect(computeRemainingCooldownSeconds("2026-12-29T11:59:59.000Z", nowMs)).toBe(0);
    expect(computeRemainingCooldownSeconds("2026-12-29T12:10:00.000Z", nowMs)).toBe(600);
    expect(computeRemainingCooldownSeconds("2026-12-29T12:00:45.200Z", nowMs)).toBe(46);
  });

  it("detects stale sync data with default 6h and configurable thresholds", () => {
    const nowMs = Date.parse("2026-12-29T18:00:00.000Z");
    expect(isSyncDataStale(null, 6, nowMs)).toBe(true);
    expect(isSyncDataStale("2026-12-29T13:00:00.000Z", 6, nowMs)).toBe(false); // 5h old
    expect(isSyncDataStale("2026-12-29T12:00:00.000Z", 6, nowMs)).toBe(true); // 6h old
    expect(isSyncDataStale("2026-12-29T16:30:00.000Z", 1, nowMs)).toBe(true); // 1.5h old vs 1h threshold
    expect(isSyncDataStale("2026-12-29T16:30:00.000Z", 2, nowMs)).toBe(false); // 1.5h old vs 2h threshold

    expect(formatStaleThresholdLabel(6)).toBe("6 hours");
    expect(formatStaleThresholdLabel(1)).toBe("1 hour");
    expect(formatStaleThresholdLabel(0.5)).toBe("30 minutes");
    expect(formatStaleThresholdLabel(1.5)).toBe("1.5 hours");
  });
});

describe("DashboardSyncStatusNotice feature flag behavior", () => {
  const noop = () => {};

  it("renders nothing (zero DOM, zero empty space) when NEXT_PUBLIC_SHOW_SYNC_STATUS is NO or unset", () => {
    delete process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS;
    const htmlDefault = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: baseSession,
        syncStatus: partlySyncedStatus,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlDefault).toBe("");

    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "NO";
    const htmlNo = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: baseSession,
        syncStatus: partlySyncedStatus,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlNo).toBe("");
    expect(htmlNo).not.toContain("Partly synced");
    expect(htmlNo).not.toContain("Details");
    expect(htmlNo).not.toContain("Retry Failed");
  });

  it("renders Partly synced banner, Details, and Retry Failed when NEXT_PUBLIC_SHOW_SYNC_STATUS=YES", () => {
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "YES";
    const htmlYes = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: baseSession,
        syncStatus: partlySyncedStatus,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlYes).toContain("Partly synced");
    expect(htmlYes).toContain("Details");
    expect(htmlYes).toContain("Retry Failed (1)");
    expect(htmlYes).toContain("Last synced:");
  });

  it("renders Success status strip when NEXT_PUBLIC_SHOW_SYNC_STATUS=YES and all datasets succeeded", () => {
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "YES";
    const okSession: AuthSession = {
      ...baseSession,
      lastSyncStatus: "ok",
      syncOutcome: "success",
      failedSyncSteps: [],
    };
    const okStatus: SyncStatusResponse = {
      ...partlySyncedStatus,
      overallStatus: "success",
      lastSyncStatus: "ok",
      failedSteps: [],
      datasets: partlySyncedStatus.datasets.filter((d) => d.state !== "error"),
    };
    const htmlOk = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: okSession,
        syncStatus: okStatus,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlOk).toContain("Success");
    expect(htmlOk).toContain("Datasets");
    expect(htmlOk).not.toContain("Partly synced");
    expect(htmlOk).not.toContain("Retry Failed");
  });

  it("disables Retry Failed and Try Sync buttons with live countdowns when cooldowns are active", () => {
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "YES";
    const htmlRetryCooldown = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: baseSession,
        syncStatus: partlySyncedStatus,
        manualCooldownSeconds: 599,
        failedRetryCooldownSeconds: 45,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlRetryCooldown).toContain("Retry in 00:45");
    expect(htmlRetryCooldown).toContain("disabled");

    const htmlManualCooldown = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: false,
        session: {
          ...baseSession,
          lastSyncStatus: "portal_unavailable",
          syncOutcome: "failed",
          failedSyncSteps: [],
        },
        syncStatus: {
          ...partlySyncedStatus,
          overallStatus: "failed",
          lastSyncStatus: "portal_unavailable",
          failedSteps: [],
        },
        manualCooldownSeconds: 599,
        failedRetryCooldownSeconds: 0,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlManualCooldown).toContain("Sync in 09:59");
    expect(htmlManualCooldown).toContain("disabled");
  });

  it("never renders in Demo Mode even when NEXT_PUBLIC_SHOW_SYNC_STATUS=YES", () => {
    process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS = "YES";
    const htmlDemo = renderToStaticMarkup(
      React.createElement(DashboardSyncStatusNotice, {
        isDemo: true,
        session: { ...baseSession, isDemo: true },
        syncStatus: partlySyncedStatus,
        onViewLiveProgress: noop,
        onTriggerSync: noop,
        onRetryFailed: noop,
      })
    );
    expect(htmlDemo).toBe("");
  });
});
