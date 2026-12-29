"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  clearCachedCsrfToken,
  getAuthSession,
  logoutAllDevices,
  logoutStudent,
} from "~/services";
import type { AuthSession } from "~/types";
import { clearLocalPreferencesCache, usePreferences } from "@/context/PreferencesContext";
import { resetSharedSimulationState } from "@/hooks/useAttendanceSimulation";

const STORAGE_KEYS_TO_CLEAR = [
  "campusos_last_roll_number_v3",
  "ecampus_last_roll_number_v2",
];

function clearStudentBrowserState(): void {
  resetSharedSimulationState();
  clearLocalPreferencesCache();
  clearCachedCsrfToken();
  if (typeof window !== "undefined") {
    try {
      for (const key of STORAGE_KEYS_TO_CLEAR) {
        window.localStorage.removeItem(key);
      }
      for (const key of Object.keys(window.localStorage)) {
        if (key.startsWith("campusos_") || key.startsWith("ecampus_")) {
          window.localStorage.removeItem(key);
        }
      }
      for (const key of Object.keys(window.sessionStorage)) {
        if (key.startsWith("campusos_") || key.startsWith("ecampus_")) {
          window.sessionStorage.removeItem(key);
        }
      }
    } catch {
      // Ignore storage errors
    }
  }
  if (typeof document !== "undefined") {
    try {
      document.cookie = "campusos_csrf=; Max-Age=0; path=/; SameSite=Lax";
    } catch {
      // Ignore cookie errors
    }
  }
}

interface AuthContextValue {
  session: AuthSession | null;
  loading: boolean;
  dataVersion: number;
  refreshSession: () => Promise<AuthSession | null>;
  bumpDataVersion: () => void;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  clearLocalStudentState: () => void;
  completeAccountDeletion: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [dataVersion, setDataVersion] = useState<number>(0);
  const lastRollRef = useRef<string | null>(null);
  const { loadServerPrefs } = usePreferences();

  const applySession = useCallback(
    (me: AuthSession | null) => {
      const nextRoll = me?.authenticated ? me.rollNumber : null;
      if (lastRollRef.current && nextRoll && lastRollRef.current !== nextRoll) {
        clearStudentBrowserState();
      }
      lastRollRef.current = nextRoll;
      setSession(me);
      if (me?.authenticated) {
        void loadServerPrefs();
      }
    },
    [loadServerPrefs]
  );

  const refreshSession = useCallback(async () => {
    try {
      const me = await getAuthSession();
      applySession(me);
      return me;
    } catch {
      applySession(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, [applySession]);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      try {
        const me = await getAuthSession();
        if (cancelled) return;
        applySession(me);
      } catch {
        if (!cancelled) applySession(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [applySession]);

  const bumpDataVersion = useCallback(() => {
    setDataVersion((v) => v + 1);
  }, []);

  const logout = useCallback(async () => {
    try {
      await logoutStudent();
    } catch {
      // Clear local state regardless
    } finally {
      lastRollRef.current = null;
      clearStudentBrowserState();
      setSession(null);
      setDataVersion((v) => v + 1);
    }
  }, []);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllDevices();
    } catch {
      // Clear local state regardless
    } finally {
      lastRollRef.current = null;
      clearStudentBrowserState();
      setSession(null);
      setDataVersion((v) => v + 1);
    }
  }, []);

  const completeAccountDeletion = useCallback(() => {
    lastRollRef.current = null;
    clearStudentBrowserState();
    setSession(null);
    setDataVersion((v) => v + 1);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      loading,
      dataVersion,
      refreshSession,
      bumpDataVersion,
      logout,
      logoutAll,
      clearLocalStudentState: clearStudentBrowserState,
      completeAccountDeletion,
    }),
    [
      session,
      loading,
      dataVersion,
      refreshSession,
      bumpDataVersion,
      logout,
      logoutAll,
      completeAccountDeletion,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
