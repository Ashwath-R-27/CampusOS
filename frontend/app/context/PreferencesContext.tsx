"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useSyncExternalStore,
} from "react";
import {
  DEFAULT_USER_PREFERENCES,
  hexToRgb,
  type PaletteTokens,
  relativeLuminance,
  resolvePaletteTokens,
} from "~/config/themes";
import { getServerSettings, saveServerSettings } from "~/services";
import type { AnimationLevel, TabType, UserPreferences } from "~/types";

const PREFS_STORAGE_KEY = "campusos_ui_preferences_v3";
const LEGACY_PREFS_STORAGE_KEY = "ecampus_ui_preferences_v2";
const PREFS_SYNC_EVENT = "campusos-prefs-updated";

const VALID_TAB_SET = new Set<TabType>([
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
]);

function sanitizeTab(tab: unknown, fallback: TabType): TabType {
  return typeof tab === "string" && VALID_TAB_SET.has(tab as TabType)
    ? (tab as TabType)
    : fallback;
}

function sanitizeDockTabs(tabs: unknown): TabType[] {
  if (!Array.isArray(tabs) || tabs.length !== 4) {
    return DEFAULT_USER_PREFERENCES.mobileDockTabs;
  }
  const cleaned: TabType[] = [];
  for (let i = 0; i < 4; i++) {
    const candidate = sanitizeTab(tabs[i], DEFAULT_USER_PREFERENCES.mobileDockTabs[i]);
    if (!cleaned.includes(candidate)) {
      cleaned.push(candidate);
    } else {
      const replacement = DEFAULT_USER_PREFERENCES.mobileDockTabs.find(
        (d) => !cleaned.includes(d)
      );
      cleaned.push(replacement ?? "overview");
    }
  }
  return cleaned;
}

let cachedRaw: string | null | undefined = undefined;
let cachedPrefs: UserPreferences = DEFAULT_USER_PREFERENCES;

function readStoredPrefs(): UserPreferences {
  if (typeof window === "undefined") return DEFAULT_USER_PREFERENCES;
  try {
    const raw =
      window.localStorage.getItem(PREFS_STORAGE_KEY) ??
      window.localStorage.getItem(LEGACY_PREFS_STORAGE_KEY);
    if (raw === cachedRaw) return cachedPrefs;
    cachedRaw = raw;
    if (!raw) {
      cachedPrefs = DEFAULT_USER_PREFERENCES;
      return cachedPrefs;
    }
    const parsed = JSON.parse(raw) as Partial<UserPreferences>;
    cachedPrefs = {
      ...DEFAULT_USER_PREFERENCES,
      ...parsed,
      customColors: {
        ...DEFAULT_USER_PREFERENCES.customColors,
        ...(parsed.customColors ?? {}),
      },
      mobileDockTabs: sanitizeDockTabs(parsed.mobileDockTabs),
      defaultLandingTab: sanitizeTab(
        parsed.defaultLandingTab,
        DEFAULT_USER_PREFERENCES.defaultLandingTab
      ),
    };
    return cachedPrefs;
  } catch {
    return DEFAULT_USER_PREFERENCES;
  }
}

function writeStoredPrefs(next: UserPreferences): void {
  if (typeof window === "undefined") return;
  try {
    const raw = JSON.stringify(next);
    window.localStorage.setItem(PREFS_STORAGE_KEY, raw);
    cachedRaw = raw;
    cachedPrefs = next;
    window.dispatchEvent(new CustomEvent(PREFS_SYNC_EVENT));
  } catch {
    // Ignore storage quota errors
  }
}

export function clearLocalPreferencesCache(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(PREFS_STORAGE_KEY);
    window.localStorage.removeItem(LEGACY_PREFS_STORAGE_KEY);
    cachedRaw = null;
    cachedPrefs = DEFAULT_USER_PREFERENCES;
    window.dispatchEvent(new CustomEvent(PREFS_SYNC_EVENT));
  } catch {
    // Ignore storage errors
  }
}

function subscribePrefs(cb: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(PREFS_SYNC_EVENT, cb);
  window.addEventListener("storage", cb);
  return () => {
    window.removeEventListener(PREFS_SYNC_EVENT, cb);
    window.removeEventListener("storage", cb);
  };
}

function getServerPrefsSnapshot(): UserPreferences {
  return DEFAULT_USER_PREFERENCES;
}

function useMediaQueryMatch(query: string, serverFallback: boolean): boolean {
  return useSyncExternalStore(
    (cb) => {
      if (typeof window === "undefined") return () => {};
      const mq = window.matchMedia(query);
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => (typeof window !== "undefined" ? window.matchMedia(query).matches : serverFallback),
    () => serverFallback
  );
}

interface PreferencesContextValue {
  prefs: UserPreferences;
  tokens: PaletteTokens;
  resolvedDark: boolean;
  effectiveAnimation: AnimationLevel;
  updatePrefs: (patch: Partial<UserPreferences>, persistToServer?: boolean) => void;
  resetPrefs: () => void;
  loadServerPrefs: () => Promise<void>;
}

const PreferencesContext = createContext<PreferencesContextValue | null>(null);

export function PreferencesProvider({ children }: { children: React.ReactNode }) {
  const prefs = useSyncExternalStore(subscribePrefs, readStoredPrefs, getServerPrefsSnapshot);
  const systemDark = useMediaQueryMatch("(prefers-color-scheme: dark)", true);
  const systemReducedMotion = useMediaQueryMatch("(prefers-reduced-motion: reduce)", false);

  const resolvedDark = useMemo(() => {
    if (prefs.palette === "custom") {
      return relativeLuminance(prefs.customColors.background) < 0.35;
    }
    if (prefs.themeMode === "system") return systemDark;
    return prefs.themeMode === "dark";
  }, [prefs.palette, prefs.customColors.background, prefs.themeMode, systemDark]);

  const tokens = useMemo(
    () => resolvePaletteTokens(prefs, resolvedDark),
    [prefs, resolvedDark]
  );

  const effectiveAnimation: AnimationLevel = useMemo(() => {
    if (prefs.animationLevel === "off") return "off";
    if (systemReducedMotion || prefs.animationLevel === "reduced") return "reduced";
    return "full";
  }, [prefs.animationLevel, systemReducedMotion]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    const [pr, pg, pb] = hexToRgb(tokens.primary);
    const [ar, ag, ab] = hexToRgb(tokens.accent);

    root.style.setProperty("--ec-bg", tokens.bg);
    root.style.setProperty("--ec-surface", tokens.surface);
    root.style.setProperty("--ec-surface-elevated", tokens.surfaceElevated);
    root.style.setProperty("--ec-border", tokens.border);
    root.style.setProperty("--ec-primary", tokens.primary);
    root.style.setProperty("--ec-primary-rgb", `${pr}, ${pg}, ${pb}`);
    root.style.setProperty("--ec-accent", tokens.accent);
    root.style.setProperty("--ec-accent-rgb", `${ar}, ${ag}, ${ab}`);
    root.style.setProperty("--ec-text", tokens.text);
    root.style.setProperty("--ec-muted", tokens.muted);
    root.style.setProperty("--ec-present", tokens.present);
    root.style.setProperty("--ec-exemption", tokens.exemption);
    root.style.setProperty("--ec-absent", tokens.absent);
    root.style.colorScheme = resolvedDark ? "dark" : "light";

    root.classList.toggle("dark", resolvedDark);
    root.dataset.fontSize = prefs.fontSize;
    root.dataset.animation = effectiveAnimation;
  }, [tokens, resolvedDark, prefs.fontSize, effectiveAnimation]);

  const updatePrefs = useCallback(
    (patch: Partial<UserPreferences>, persistToServer = true) => {
      const current = readStoredPrefs();
      const next: UserPreferences = {
        ...current,
        ...patch,
        customColors: patch.customColors
          ? { ...current.customColors, ...patch.customColors }
          : current.customColors,
        mobileDockTabs:
          patch.mobileDockTabs !== undefined
            ? sanitizeDockTabs(patch.mobileDockTabs)
            : current.mobileDockTabs,
        defaultLandingTab:
          patch.defaultLandingTab !== undefined
            ? sanitizeTab(patch.defaultLandingTab, DEFAULT_USER_PREFERENCES.defaultLandingTab)
            : current.defaultLandingTab,
      };
      writeStoredPrefs(next);
      if (persistToServer) {
        void saveServerSettings(next).catch(() => {});
      }
    },
    []
  );

  const resetPrefs = useCallback(() => {
    writeStoredPrefs(DEFAULT_USER_PREFERENCES);
    void saveServerSettings(DEFAULT_USER_PREFERENCES).catch(() => {});
  }, []);

  const loadServerPrefs = useCallback(async () => {
    try {
      const serverPrefs = await getServerSettings();
      if (serverPrefs && Object.keys(serverPrefs).length > 0) {
        updatePrefs(serverPrefs, false);
      }
    } catch {
      // Ignore when unauthenticated
    }
  }, [updatePrefs]);

  const value = useMemo<PreferencesContextValue>(
    () => ({
      prefs,
      tokens,
      resolvedDark,
      effectiveAnimation,
      updatePrefs,
      resetPrefs,
      loadServerPrefs,
    }),
    [prefs, tokens, resolvedDark, effectiveAnimation, updatePrefs, resetPrefs, loadServerPrefs]
  );

  return <PreferencesContext.Provider value={value}>{children}</PreferencesContext.Provider>;
}

export function usePreferences(): PreferencesContextValue {
  const ctx = useContext(PreferencesContext);
  if (!ctx) throw new Error("usePreferences must be used within PreferencesProvider");
  return ctx;
}
