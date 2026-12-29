import type { SyncOutcome, SyncStepInfo } from "~/types";
import { formatPortalDateDDMMYYYY } from "./date";

/**
 * Controls whether the student-facing sync status notice ("Partly synced" banner,
 * expandable dataset details, and "Retry Failed" actions) is rendered.
 * Defaults to false (`NO`); only an explicit `"YES"` enables it.
 */
export function isSyncStatusNoticeEnabled(
  rawValue: string | null | undefined = process.env.NEXT_PUBLIC_SHOW_SYNC_STATUS
): boolean {
  return (rawValue ?? "NO").trim().toUpperCase() === "YES";
}

export function deriveSyncOutcome(steps: SyncStepInfo[]): SyncOutcome | "running" | "idle" {
  if (!steps.length) return "idle";
  const hasRunning = steps.some((s) => s.state === "running");
  const completed = steps.filter(
    (s) => s.state === "done" || s.state === "not_published" || s.state === "error"
  );
  if (hasRunning || (completed.length > 0 && completed.length < steps.length)) {
    return "running";
  }
  if (completed.length === 0) return "idle";
  const failedCount = steps.filter((s) => s.state === "error").length;
  if (failedCount === 0) return "success";
  if (failedCount >= steps.length) return "failed";
  return "partly_synced";
}

export function formatSyncOutcomeLabel(outcome: SyncOutcome | "running" | "idle" | null | undefined): string {
  switch (outcome) {
    case "success":
      return "Success";
    case "partly_synced":
      return "Partly synced";
    case "failed":
      return "Failed";
    case "running":
      return "Syncing";
    default:
      return "Not synced";
  }
}

export function formatDatasetSyncTimeIst(iso: string | null | undefined): string {
  if (!iso) return "Never synced";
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

export function formatSyncedIst(iso: string | null | undefined): string {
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

/**
 * Formats the saved attendance freshness label ("Attendance up to DD-MM-YYYY")
 * so stale cached attendance never looks freshly updated.
 */
export function formatAttendanceUpToLabel(
  lastSyncedDate: string | null | undefined
): string {
  const trimmed = (lastSyncedDate ?? "").trim();
  if (!trimmed) return "Saved attendance snapshot";
  return `Attendance up to ${formatPortalDateDDMMYYYY(trimmed)}`;
}

export function getFailedStepKeys(steps: SyncStepInfo[]): string[] {
  return steps.filter((s) => s.state === "error").map((s) => s.key);
}

export type SyncStepVisualStatus =
  | "refreshed"
  | "yet_to_be_published"
  | "not_refreshed"
  | "running"
  | "pending";

/**
 * A green tick strictly means the dataset was refreshed in the current sync run
 * (state === "done", not preserved cached fallback, and not explicitly marked unrefreshed).
 */
export function isStepRefreshedInRun(step: SyncStepInfo): boolean {
  return step.state === "done" && !step.preservedCached && step.refreshedInRun !== false;
}

/**
 * Classifies how a sync step should be rendered on the sync screen:
 * - "refreshed": green tick (fresh data fetched in this run)
 * - "yet_to_be_published": unpublished on portal (calm info, never an error)
 * - "not_refreshed": failed or kept older cached data (never a green tick)
 * - "running" / "pending": in progress / waiting
 */
export function getStepVisualStatus(step: SyncStepInfo): SyncStepVisualStatus {
  if (step.state === "running") return "running";
  if (step.state === "pending") return "pending";
  if (step.state === "not_published") return "yet_to_be_published";
  if (step.state === "error" || step.preservedCached || step.refreshedInRun === false) {
    return "not_refreshed";
  }
  return "refreshed";
}

/**
 * Computes the progress bar percentage.
 * Never returns 100% when any failure/error is present.
 * Unpublished ("not_published") datasets are NOT failures and count toward completion.
 */
export function computeSyncProgressPct(
  steps: SyncStepInfo[],
  opts?: { isFinished?: boolean; hasFailure?: boolean }
): number {
  const total = Math.max(1, steps.length);
  const isFinished = Boolean(opts?.isFinished);
  const anyStepFailed = steps.some((s) => getStepVisualStatus(s) === "not_refreshed");
  const hasFailure = Boolean(opts?.hasFailure) || anyStepFailed;

  if (isFinished) {
    const okCount = steps.filter((s) => {
      const v = getStepVisualStatus(s);
      return v === "refreshed" || v === "yet_to_be_published";
    }).length;
    const rawPct = Math.round((okCount / total) * 100);
    return hasFailure ? Math.min(99, rawPct) : rawPct;
  }

  const processed = steps.filter(
    (s) => s.state === "done" || s.state === "not_published" || s.state === "error"
  ).length;
  const rawPct = Math.round((processed / total) * 100);
  return hasFailure ? Math.min(99, rawPct) : rawPct;
}

/**
 * Computes the sync screen heading.
 * Never returns "Your CampusOS Is Ready" or "Sync Complete" when there is a failure.
 */
export function getSyncScreenHeading(opts: {
  reconnecting: boolean;
  isFinished: boolean;
  finalOutcome: SyncOutcome | null;
  reauthRequired: boolean;
  hasFailure: boolean;
  hasSyncedData: boolean;
  showSyncStatusNotice: boolean;
}): string {
  if (opts.reconnecting) return "Reconnecting to Your Sync…";
  if (!opts.isFinished) return "Syncing Your Portal Data";
  if (!opts.hasFailure && !opts.reauthRequired && opts.finalOutcome === "success") {
    return opts.showSyncStatusNotice ? "Sync Complete" : "Your CampusOS Is Ready";
  }
  if (opts.showSyncStatusNotice) {
    return opts.finalOutcome === "partly_synced" ? "Partly Synced" : "Sync Failed";
  }
  if (opts.reauthRequired) return "Sign In Required";
  if (opts.finalOutcome === "failed" && !opts.hasSyncedData) return "Sync Unavailable";
  return "Sync Incomplete";
}

/**
 * Formats a cooldown duration in seconds as `MM:SS` (e.g. `09:42` or `0:45`).
 */
export function formatCooldownCountdown(seconds: number): string {
  const clamped = Math.max(0, Math.ceil(Number.isFinite(seconds) ? seconds : 0));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  const paddedSecs = String(secs).padStart(2, "0");
  return mins >= 10 ? `${mins}:${paddedSecs}` : `${String(mins).padStart(2, "0")}:${paddedSecs}`;
}

/**
 * Computes remaining cooldown seconds from an ISO-8601 UTC deadline timestamp.
 */
export function computeRemainingCooldownSeconds(
  untilIso: string | null | undefined,
  nowMs: number = Date.now()
): number {
  if (!untilIso) return 0;
  const parsed = Date.parse(untilIso);
  if (!Number.isFinite(parsed)) return 0;
  const diffMs = parsed - nowMs;
  if (diffMs <= 0) return 0;
  return Math.ceil(diffMs / 1000);
}

/**
 * Returns true when `lastSuccessfulSyncAt` is missing or older than `thresholdHours`.
 */
export function isSyncDataStale(
  lastSuccessfulSyncAt: string | null | undefined,
  thresholdHours: number = 6,
  nowMs: number = Date.now()
): boolean {
  if (!lastSuccessfulSyncAt) return true;
  const parsed = Date.parse(lastSuccessfulSyncAt);
  if (!Number.isFinite(parsed)) return true;
  const thresholdMs = Math.max(1000, thresholdHours * 3600 * 1000);
  return nowMs - parsed >= thresholdMs;
}

export function formatStaleThresholdLabel(thresholdHours: number = 6): string {
  if (!Number.isFinite(thresholdHours) || thresholdHours <= 0) return "6 hours";
  if (thresholdHours < 1) {
    const mins = Math.max(1, Math.round(thresholdHours * 60));
    return `${mins} minute${mins === 1 ? "" : "s"}`;
  }
  const rounded = Number.isInteger(thresholdHours)
    ? String(thresholdHours)
    : thresholdHours.toFixed(1).replace(/\.0$/, "");
  return `${rounded} hour${rounded === "1" ? "" : "s"}`;
}
