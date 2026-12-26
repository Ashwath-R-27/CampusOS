import type { SyncOutcome, SyncStepInfo } from "~/types";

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

export function getFailedStepKeys(steps: SyncStepInfo[]): string[] {
  return steps.filter((s) => s.state === "error").map((s) => s.key);
}
