"use client";

import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  Loader2,
  RefreshCcw,
  XCircle,
} from "lucide-react";
import {
  formatCooldownCountdown,
  formatDatasetSyncTimeIst,
  formatSyncedIst,
  formatSyncOutcomeLabel,
  isSyncStatusNoticeEnabled,
} from "~/lib/sync-status";
import type { AuthSession, SyncStatusResponse } from "~/types";

export interface DashboardSyncStatusNoticeProps {
  /** Overrides `NEXT_PUBLIC_SHOW_SYNC_STATUS` (primarily for testing). */
  enabled?: boolean;
  isDemo: boolean;
  session: AuthSession;
  syncStatus: SyncStatusResponse | null;
  manualCooldownSeconds?: number;
  failedRetryCooldownSeconds?: number;
  onViewLiveProgress: () => void;
  onTriggerSync: () => void;
  onRetryFailed: () => void;
}

/**
 * Reusable dashboard sync status notice ("Partly synced" / "Failed" banner,
 * running sync notice, expandable per-dataset sync timestamps, and "Retry Failed").
 *
 * Gated by `NEXT_PUBLIC_SHOW_SYNC_STATUS=YES` (default `NO`). When disabled,
 * returns `null` directly so no empty wrapper or vertical spacing is rendered.
 */
export function DashboardSyncStatusNotice({
  enabled = isSyncStatusNoticeEnabled(),
  isDemo,
  session,
  syncStatus,
  manualCooldownSeconds = 0,
  failedRetryCooldownSeconds = 0,
  onViewLiveProgress,
  onTriggerSync,
  onRetryFailed,
}: DashboardSyncStatusNoticeProps) {
  const [showSyncDetails, setShowSyncDetails] = useState(false);

  if (!enabled || isDemo) {
    return null;
  }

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
    (session.portalThrottledForSeconds ?? 0) > 0 ||
    effectiveOutcome === "partly_synced" ||
    effectiveOutcome === "failed" ||
    session.lastSyncStatus === "portal_unavailable" ||
    session.lastSyncStatus === "portal_throttled" ||
    session.lastSyncStatus === "partial" ||
    session.lastSyncStatus === "session_expired";

  if (syncStatus?.isRunning || session.activeSyncRunId) {
    return (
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
          onClick={onViewLiveProgress}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white cursor-pointer shrink-0 self-start sm:self-auto"
        >
          View Live Progress
        </button>
      </div>
    );
  }

  if (isPortalDegraded) {
    return (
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
                disabled={failedRetryCooldownSeconds > 0}
                onClick={onRetryFailed}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-3.5 py-2 ec-text-12 font-bold text-white disabled:opacity-55 disabled:cursor-not-allowed cursor-pointer"
              >
                <RefreshCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {failedRetryCooldownSeconds > 0
                  ? `Retry in ${formatCooldownCountdown(failedRetryCooldownSeconds)}`
                  : `Retry Failed (${failedSyncSteps.length})`}
              </button>
            ) : (
              <button
                type="button"
                disabled={manualCooldownSeconds > 0}
                onClick={onTriggerSync}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] disabled:opacity-55 disabled:cursor-not-allowed transition cursor-pointer"
              >
                <RefreshCcw className="h-3.5 w-3.5 text-[var(--ec-primary)]" aria-hidden="true" />
                {manualCooldownSeconds > 0
                  ? `Sync in ${formatCooldownCountdown(manualCooldownSeconds)}`
                  : "Try Sync"}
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
    );
  }

  if (session.lastSyncedAt) {
    return (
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
    );
  }

  return null;
}
