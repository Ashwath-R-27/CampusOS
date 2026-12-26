import { describe, expect, it } from "vitest";
import {
  deriveSyncOutcome,
  formatDatasetSyncTimeIst,
  formatSyncOutcomeLabel,
  getFailedStepKeys,
} from "../sync-status";
import type { SyncStepInfo } from "~/types";

const makeSteps = (states: Array<SyncStepInfo["state"]>): SyncStepInfo[] =>
  states.map((state, idx) => ({
    key: `step_${idx}`,
    label: `Step ${idx}`,
    state,
  }));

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
});
