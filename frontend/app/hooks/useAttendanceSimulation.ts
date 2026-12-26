"use client";

import { useCallback, useEffect, useState } from "react";
import {
  getAttendanceSimulations,
  resetAttendanceSimulations,
  saveAttendanceSimulations,
} from "~/services";
import type {
  AttendanceStatus,
  SimulatedAttendanceMark,
  SimulationHistoryEntry,
} from "~/types";
import { useAuth } from "@/context/AuthContext";

const SIM_SYNC_EVENT = "campusos-server-sim-updated";

export interface DayPeriodTarget {
  period: number;
  courseCode: string;
}

interface SimStoreState {
  marks: SimulatedAttendanceMark[];
  history: SimulationHistoryEntry[];
  loaded: boolean;
}

let sharedState: SimStoreState = { marks: [], history: [], loaded: false };
let sharedOwnerRoll: string | null = null;
const listeners = new Set<() => void>();

function notifyListeners() {
  for (const l of listeners) l();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(SIM_SYNC_EVENT));
  }
}

export function resetSharedSimulationState(): void {
  sharedOwnerRoll = null;
  sharedState = { marks: [], history: [], loaded: false };
  notifyListeners();
}

export function useAttendanceSimulation() {
  const { session, dataVersion } = useAuth();
  const [state, setState] = useState<SimStoreState>(sharedState);
  const [saving, setSaving] = useState(false);

  const authRoll = session?.authenticated ? session.rollNumber : null;

  const reloadFromServer = useCallback(async () => {
    const roll = authRoll;
    if (!roll) {
      sharedOwnerRoll = null;
      sharedState = { marks: [], history: [], loaded: true };
      notifyListeners();
      return;
    }
    if (sharedOwnerRoll && sharedOwnerRoll !== roll) {
      // Immediately wipe prior student's in-memory simulation state on shared device switch
      sharedState = { marks: [], history: [], loaded: false };
      notifyListeners();
    }
    sharedOwnerRoll = roll;
    try {
      const res = await getAttendanceSimulations();
      if (sharedOwnerRoll !== roll) return;
      sharedState = { marks: res.marks ?? [], history: res.history ?? [], loaded: true };
      notifyListeners();
    } catch {
      sharedState = { ...sharedState, loaded: true };
      notifyListeners();
    }
  }, [authRoll]);

  useEffect(() => {
    const onChange = () => setState({ ...sharedState });
    listeners.add(onChange);
    return () => {
      listeners.delete(onChange);
    };
  }, []);

  useEffect(() => {
    void reloadFromServer();
  }, [reloadFromServer, dataVersion]);

  const commit = useCallback(
    async (
      updater: (prev: SimulatedAttendanceMark[]) => SimulatedAttendanceMark[],
      action = "update",
      detail?: Record<string, unknown>
    ) => {
      const next = updater(sharedState.marks);
      sharedState = { ...sharedState, marks: next };
      notifyListeners();
      setSaving(true);
      try {
        const res = await saveAttendanceSimulations(next, action, detail);
        sharedState = { marks: res.marks ?? next, history: res.history ?? sharedState.history, loaded: true };
        notifyListeners();
      } catch {
        // Keep optimistic state if offline briefly
      } finally {
        setSaving(false);
      }
    },
    []
  );

  const setPeriodMark = useCallback(
    (date: string, period: number, courseCode: string, status: AttendanceStatus) => {
      void commit(
        (prev) => {
          const idx = prev.findIndex((m) => m.date === date && m.period === period);
          if (idx >= 0) {
            if (prev[idx].status === status) {
              return prev.filter((_, i) => i !== idx);
            }
            const copy = [...prev];
            copy[idx] = { ...copy[idx], status, courseCode, updatedAt: new Date().toISOString() };
            return copy;
          }
          return [
            ...prev,
            { date, period, courseCode, status, updatedAt: new Date().toISOString() },
          ];
        },
        "mark_period",
        { date, period, courseCode, status }
      );
    },
    [commit]
  );

  const clearPeriodMark = useCallback(
    (date: string, period: number) => {
      void commit(
        (prev) => prev.filter((m) => !(m.date === date && m.period === period)),
        "clear_period",
        { date, period }
      );
    },
    [commit]
  );

  const setMultipleMarks = useCallback(
    (date: string, targets: DayPeriodTarget[], status: AttendanceStatus) => {
      void commit(
        (prev) => {
          const targetPeriods = new Set(targets.map((t) => t.period));
          const kept = prev.filter((m) => !(m.date === date && targetPeriods.has(m.period)));
          const nowIso = new Date().toISOString();
          const added: SimulatedAttendanceMark[] = targets.map((t) => ({
            date,
            period: t.period,
            courseCode: t.courseCode,
            status,
            updatedAt: nowIso,
          }));
          return [...kept, ...added];
        },
        "mark_day",
        { date, periods: targets.length, status }
      );
    },
    [commit]
  );

  const clearMultipleMarks = useCallback(
    (date: string, periods: number[]) => {
      const set = new Set(periods);
      void commit(
        (prev) => prev.filter((m) => !(m.date === date && set.has(m.period))),
        "clear_block",
        { date, periods: periods.length }
      );
    },
    [commit]
  );

  const clearDayMarks = useCallback(
    (date: string) => {
      void commit((prev) => prev.filter((m) => m.date !== date), "clear_day", { date });
    },
    [commit]
  );

  const resetSimulation = useCallback(async () => {
    sharedState = { ...sharedState, marks: [] };
    notifyListeners();
    setSaving(true);
    try {
      const res = await resetAttendanceSimulations();
      sharedState = { marks: res.marks ?? [], history: res.history ?? [], loaded: true };
      notifyListeners();
    } finally {
      setSaving(false);
    }
  }, []);

  return {
    marks: state.marks,
    history: state.history,
    loaded: state.loaded,
    saving,
    reloadFromServer,
    setPeriodMark,
    clearPeriodMark,
    setMultipleMarks,
    clearMultipleMarks,
    clearDayMarks,
    resetSimulation,
  };
}
