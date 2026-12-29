"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  Check,
  Download,
  LogOut,
  Monitor,
  Moon,
  Palette,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  Sun,
  Trash2,
  Type,
} from "lucide-react";
import {
  DEFAULT_USER_PREFERENCES,
  THEME_PALETTES,
  buildTokensFromCustom,
  getContrastRatio,
} from "~/config/themes";
import { ApiError, deleteMyAccount, getExportDataUrl } from "~/services";
import type {
  AnimationLevel,
  CustomThemeColors,
  FontSizeScale,
  TabType,
  ThemeMode,
} from "~/types";
import { TAB_METADATA } from "@/components/Bottombar";
import { AnimatedSelect, ConfirmDialog } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";

const DOCK_CANDIDATE_TABS: TabType[] = [
  "overview",
  "attendance",
  "timetable-calendar",
  "courses",
  "exam-timetable",
  "internal-marks",
  "cgpa",
  "info",
  "settings",
];

const LANDING_TABS: TabType[] = [
  "overview",
  "attendance",
  "timetable-calendar",
  "courses",
  "exam-timetable",
  "internal-marks",
  "cgpa",
];

export default function SettingsView() {
  const router = useRouter();
  const { session, logoutAll, completeAccountDeletion } = useAuth();
  const { prefs, tokens, updatePrefs, resetPrefs } = usePreferences();

  const [confirmLogoutAllOpen, setConfirmLogoutAllOpen] = useState(false);
  const [loggingOutAll, setLoggingOutAll] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // Display active theme tokens when a curated palette is selected so Light/Dark preview matches immediately
  const displayedColors: CustomThemeColors = useMemo(
    () =>
      prefs.palette === "custom"
        ? prefs.customColors
        : {
            primary: tokens.primary,
            accent: tokens.accent,
            background: tokens.bg,
            surface: tokens.surface,
          },
    [prefs.palette, prefs.customColors, tokens]
  );

  // Live contrast analysis for Custom Color Picker
  const customPreviewTokens = useMemo(
    () => buildTokensFromCustom(displayedColors),
    [displayedColors]
  );

  const contrastReport = useMemo(() => {
    const textOnBg = getContrastRatio(customPreviewTokens.text, customPreviewTokens.bg);
    const textOnSurface = getContrastRatio(customPreviewTokens.text, customPreviewTokens.surface);
    const primaryOnSurface = getContrastRatio(
      customPreviewTokens.primary,
      customPreviewTokens.surface
    );
    const warnings: string[] = [];
    if (textOnBg < 4.5) warnings.push(`Text vs Background (${textOnBg}:1 < 4.5:1 AA)`);
    if (textOnSurface < 4.5) warnings.push(`Text vs Surface (${textOnSurface}:1 < 4.5:1 AA)`);
    if (primaryOnSurface < 3.0) {
      warnings.push(`Primary vs Surface (${primaryOnSurface}:1 < 3.0:1 UI contrast)`);
    }
    return { textOnBg, textOnSurface, primaryOnSurface, warnings };
  }, [customPreviewTokens]);

  const updateCustomColor = (key: keyof CustomThemeColors, value: string) => {
    updatePrefs({
      palette: "custom",
      customColors: { ...displayedColors, [key]: value },
    });
  };

  const setDockSlot = (slotIdx: number, tab: TabType) => {
    const next = [...prefs.mobileDockTabs];
    const existingIdx = next.indexOf(tab);
    if (existingIdx !== -1 && existingIdx !== slotIdx) {
      next[existingIdx] = next[slotIdx];
    }
    next[slotIdx] = tab;
    updatePrefs({ mobileDockTabs: next });
  };

  const handleLogoutAllDevices = async () => {
    setLoggingOutAll(true);
    try {
      await logoutAll();
      setConfirmLogoutAllOpen(false);
      router.replace("/");
    } finally {
      setLoggingOutAll(false);
    }
  };

  const handleDeleteData = async () => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteMyAccount();
      setConfirmDeleteOpen(false);
      completeAccountDeletion();
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setConfirmDeleteOpen(false);
        completeAccountDeletion();
        router.replace("/");
        return;
      }
      setDeleteError(
        err instanceof ApiError && err.message
          ? err.message
          : "Could not delete your account right now. Please try again."
      );
      setConfirmDeleteOpen(false);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Page Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Account · Personalization &amp; Privacy
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <SlidersHorizontal className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Settings
          </h1>
        </div>

        <button
          type="button"
          onClick={resetPrefs}
          className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer self-start sm:self-auto"
        >
          <RotateCcw className="h-4 w-4" aria-hidden="true" />
          Reset All Defaults
        </button>
      </header>

      {/* Section 1: Color Palettes & Theme Mode */}
      <section aria-labelledby="settings-theme-heading" className="ec-card rounded-3xl p-5 sm:p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <h2 id="settings-theme-heading" className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
            <Palette className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
            Color Palettes &amp; Theme Mode
          </h2>

          {/* Light / Dark / System Switcher */}
          <div
            role="group"
            aria-label="Color scheme mode"
            className="inline-flex rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-1 gap-1 self-start"
          >
            {(
              [
                { id: "light", label: "Light", Icon: Sun },
                { id: "dark", label: "Dark", Icon: Moon },
                { id: "system", label: "System", Icon: Monitor },
              ] as Array<{ id: ThemeMode; label: string; Icon: React.ElementType }>
            ).map(({ id, label, Icon }) => (
              <button
                key={id}
                type="button"
                onClick={() => updatePrefs({ themeMode: id })}
                aria-pressed={prefs.themeMode === id}
                className={`px-3.5 py-2 rounded-xl ec-text-14 font-semibold inline-flex items-center gap-1.5 transition cursor-pointer ${
                  prefs.themeMode === id
                    ? "bg-[var(--ec-primary)] text-white"
                    : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* 6 Curated Palettes */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5">
          {THEME_PALETTES.map((pal) => {
            const active = prefs.palette === pal.id;
            return (
              <button
                key={pal.id}
                type="button"
                onClick={() => updatePrefs({ palette: pal.id })}
                aria-pressed={active}
                className={`text-left rounded-2xl border p-4 transition-all cursor-pointer ${
                  active
                    ? "border-[var(--ec-primary)] ring-2 ring-[var(--ec-primary)]/35 bg-[var(--ec-surface-elevated)]"
                    : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/60 hover:border-[var(--ec-primary)]/50"
                }`}
              >
                <div className="flex items-center justify-between gap-2 mb-2.5">
                  <div className="flex items-center gap-1.5">
                    {pal.swatches.map((hex, idx) => (
                      <span
                        key={idx}
                        className="h-6 w-6 rounded-full border border-white/20 shadow-xs"
                        style={{ backgroundColor: hex }}
                      />
                    ))}
                  </div>
                  {active && (
                    <span className="h-6 w-6 rounded-full bg-[var(--ec-primary)] text-white flex items-center justify-center">
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    </span>
                  )}
                </div>
                <div className="ec-text-16 font-bold text-[var(--ec-text)]">{pal.name}</div>
                <div className="ec-text-12 text-[var(--ec-muted)]">{pal.tagline}</div>
              </button>
            );
          })}
        </div>

        {/* Custom Color Picker with Live Preview, Contrast Warning & Reset */}
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/70 p-4 sm:p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="ec-text-16 font-bold text-[var(--ec-text)]">
              Custom Color Picker{" "}
              {prefs.palette === "custom" && (
                <span className="ml-2 rounded-full bg-[var(--ec-primary)]/15 border border-[var(--ec-primary)]/40 px-2.5 py-0.5 ec-text-12 text-[var(--ec-primary)]">
                  Active
                </span>
              )}
            </h3>
            <button
              type="button"
              onClick={() =>
                updatePrefs({
                  palette: "cobalt-aurora",
                  customColors: DEFAULT_USER_PREFERENCES.customColors,
                })
              }
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-12 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset Colors
            </button>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-center">
            <div className="lg:col-span-7 grid grid-cols-2 sm:grid-cols-4 gap-3">
              {(
                [
                  { key: "primary", label: "Primary" },
                  { key: "accent", label: "Accent" },
                  { key: "background", label: "Background" },
                  { key: "surface", label: "Surface" },
                ] as const
              ).map(({ key, label }) => (
                <label
                  key={key}
                  className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-3 flex flex-col gap-2 cursor-pointer"
                >
                  <span className="ec-text-12 font-semibold text-[var(--ec-muted)]">{label}</span>
                  <div className="flex items-center gap-2">
                    <input
                      type="color"
                      value={displayedColors[key]}
                      onChange={(e) => updateCustomColor(key, e.target.value)}
                      aria-label={`Pick custom ${label} color`}
                      className="h-8 w-10 rounded-lg border border-[var(--ec-border)] bg-transparent cursor-pointer"
                    />
                    <span className="font-mono ec-text-12 text-[var(--ec-text)] uppercase">
                      {displayedColors[key]}
                    </span>
                  </div>
                </label>
              ))}
            </div>

            {/* Live Preview Swatch */}
            <div
              className="lg:col-span-5 rounded-2xl border p-4 space-y-2.5"
              style={{
                backgroundColor: customPreviewTokens.bg,
                borderColor: customPreviewTokens.border,
                color: customPreviewTokens.text,
              }}
            >
              <div className="flex items-center justify-between ec-text-12 font-mono">
                <span style={{ color: customPreviewTokens.muted }}>LIVE PREVIEW</span>
                <span style={{ color: customPreviewTokens.accent }}>
                  Contrast {contrastReport.textOnSurface}:1
                </span>
              </div>
              <div
                className="rounded-xl p-3 border flex items-center justify-between gap-2"
                style={{
                  backgroundColor: customPreviewTokens.surface,
                  borderColor: customPreviewTokens.border,
                }}
              >
                <div>
                  <div className="ec-text-14 font-bold">Linear Algebra</div>
                  <div className="ec-text-12" style={{ color: customPreviewTokens.muted }}>
                    Internal 36/40 · On track
                  </div>
                </div>
                <span
                  className="rounded-lg px-2.5 py-1 font-mono ec-text-12 font-bold text-white"
                  style={{ backgroundColor: customPreviewTokens.primary }}
                >
                  90%
                </span>
              </div>
            </div>
          </div>

          {contrastReport.warnings.length > 0 && (
            <div
              role="alert"
              className="rounded-xl border px-4 py-3 flex items-start gap-2.5 ec-text-14 text-[var(--ec-exemption)]"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
              }}
            >
              <AlertTriangle className="h-5 w-5 shrink-0 mt-0.5" aria-hidden="true" />
              <div>
                <strong>Low contrast warning:</strong> {contrastReport.warnings.join(" · ")}. Adjust
                colors for comfortable readability.
              </div>
            </div>
          )}
        </div>
      </section>

      {/* Section 2: Typography, Motion & Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <section className="ec-card rounded-3xl p-5 sm:p-6 space-y-5">
          <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
            <Type className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
            Typography &amp; Motion
          </h2>

          {/* Font Size */}
          <div className="space-y-2">
            <span className="ec-text-14 font-semibold text-[var(--ec-text)]">Font Size</span>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  { id: "compact", label: "Compact" },
                  { id: "standard", label: "Standard (16px)" },
                  { id: "large", label: "Large" },
                ] as Array<{ id: FontSizeScale; label: string }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => updatePrefs({ fontSize: opt.id })}
                  aria-pressed={prefs.fontSize === opt.id}
                  className={`rounded-xl border py-2.5 px-3 ec-text-14 font-semibold transition cursor-pointer ${
                    prefs.fontSize === opt.id
                      ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white"
                      : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {/* Animation Level */}
          <div className="space-y-2">
            <span className="ec-text-14 font-semibold text-[var(--ec-text)]">
              Animation Level
            </span>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  { id: "full", label: "Full" },
                  { id: "reduced", label: "Reduced" },
                  { id: "off", label: "Off" },
                ] as Array<{ id: AnimationLevel; label: string }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => updatePrefs({ animationLevel: opt.id })}
                  aria-pressed={prefs.animationLevel === opt.id}
                  className={`rounded-xl border py-2.5 px-3 ec-text-14 font-semibold transition cursor-pointer ${
                    prefs.animationLevel === opt.id
                      ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white"
                      : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {/* Sidebar Default & Default Landing Page */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold text-[var(--ec-text)]">Sidebar Default</span>
              <AnimatedSelect
                value={prefs.sidebarDefaultCollapsed ? "minimized" : "expanded"}
                onChange={(val) =>
                  updatePrefs({ sidebarDefaultCollapsed: val === "minimized" })
                }
                ariaLabel="Sidebar Default"
                options={[
                  { value: "expanded", label: "Expanded (300px)" },
                  { value: "minimized", label: "Minimized (84px)" },
                ]}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2.5 ec-text-14 text-[var(--ec-text)]"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold text-[var(--ec-text)]">Default Landing Page</span>
              <AnimatedSelect
                value={prefs.defaultLandingTab}
                onChange={(val) => updatePrefs({ defaultLandingTab: val as TabType })}
                ariaLabel="Default Landing Page"
                options={LANDING_TABS.map((t) => ({
                  value: t,
                  label: TAB_METADATA[t].label,
                }))}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2.5 ec-text-14 text-[var(--ec-text)]"
              />
            </label>
          </div>
        </section>

        {/* Academic Targets + Mobile Dock Customization */}
        <section className="ec-card rounded-3xl p-5 sm:p-6 space-y-5">
          <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
            <Smartphone className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
            Academic Rules &amp; Mobile Dock
          </h2>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold text-[var(--ec-text)]">Min Attendance (%)</span>
              <input
                type="number"
                min={50}
                max={99}
                value={prefs.minAttendancePercent}
                onChange={(e) =>
                  updatePrefs({
                    minAttendancePercent: Math.min(99, Math.max(50, Number(e.target.value) || 75)),
                  })
                }
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-16 font-bold text-[var(--ec-text)]"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold text-[var(--ec-text)]">Min ESE Pass (/100)</span>
              <input
                type="number"
                min={35}
                max={60}
                value={prefs.minEsePassMark}
                onChange={(e) =>
                  updatePrefs({
                    minEsePassMark: Math.min(60, Math.max(35, Number(e.target.value) || 45)),
                  })
                }
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-16 font-bold text-[var(--ec-text)]"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold text-[var(--ec-text)]">Last Working Day</span>
              <input
                type="date"
                value={prefs.lastWorkingDayOverride}
                onChange={(e) => updatePrefs({ lastWorkingDayOverride: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-14 text-[var(--ec-text)]"
              />
            </label>
          </div>

          {/* Mobile Dock 4-Slot Customizer */}
          <div className="space-y-2.5 pt-2 border-t border-[var(--ec-border)]">
            <div className="flex items-center justify-between">
              <span className="ec-text-14 font-semibold text-[var(--ec-text)]">
                Mobile Dock Shortcuts
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {[0, 1, 2, 3].map((slotIdx) => (
                <label key={slotIdx} className="space-y-1 ec-text-12">
                  <span className="font-mono text-[var(--ec-muted)]">Slot {slotIdx + 1}</span>
                  <AnimatedSelect
                    value={prefs.mobileDockTabs[slotIdx] ?? "overview"}
                    onChange={(val) => setDockSlot(slotIdx, val as TabType)}
                    ariaLabel={`Mobile dock slot ${slotIdx + 1}`}
                    options={DOCK_CANDIDATE_TABS.map((t) => ({
                      value: t,
                      label: TAB_METADATA[t].shortLabel,
                    }))}
                    menuMinWidth={150}
                    className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-2 ec-text-12 font-semibold text-[var(--ec-text)]"
                  />
                </label>
              ))}
            </div>
          </div>
        </section>
      </div>

      {/* Section 3: Data Ownership (Privacy Policy, Export & Delete My Account) */}
      <section className="ec-card rounded-3xl p-5 sm:p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="ec-text-20 font-bold text-[var(--ec-text)]">Your Data &amp; Privacy</h2>
          <Link
            href="/privacy"
            className="inline-flex items-center gap-1.5 ec-text-14 font-semibold text-[var(--ec-primary)] hover:underline"
          >
            <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            Read Privacy Policy
          </Link>
        </div>

        {deleteError && (
          <p role="alert" className="ec-text-14 text-[var(--ec-absent)]">
            {deleteError}
          </p>
        )}

        {!session?.isDemo && (
          <p className="ec-text-12 text-[var(--ec-muted)]">
            {session?.hasStoredCredential
              ? "Encrypted re-sync password storage is active for this session. Logging out deletes your session and stored password immediately."
              : "No portal password is stored for this session. You stay logged in until you click Logout and only enter your password when a sync is needed."}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <a
            href={getExportDataUrl()}
            download
            className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-primary)]/45 bg-[var(--ec-primary)]/14 px-5 py-3 ec-text-14 font-bold text-[var(--ec-primary)] hover:bg-[var(--ec-primary)]/22 transition"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            Export My Data (JSON)
          </a>

          {!session?.isDemo && (
            <button
              type="button"
              onClick={() => setConfirmLogoutAllOpen(true)}
              className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-5 py-3 ec-text-14 font-bold text-[var(--ec-text)] hover:border-[var(--ec-exemption)] hover:text-[var(--ec-exemption)] transition cursor-pointer"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              Log out of all devices
            </button>
          )}

          <button
            type="button"
            onClick={() => setConfirmDeleteOpen(true)}
            className="inline-flex items-center gap-2 rounded-2xl border px-5 py-3 ec-text-14 font-bold text-[var(--ec-absent)] transition cursor-pointer hover:brightness-110"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
            }}
          >
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            {session?.isDemo ? "Exit & Clear Demo Session" : "Delete My Account"}
          </button>
        </div>
      </section>

      {/* Log Out All Devices Confirmation Modal */}
      <ConfirmDialog
        open={confirmLogoutAllOpen}
        ariaLabel="Confirm logging out of all devices"
        title="Log out of all devices?"
        description="This immediately signs you out on every phone, tablet, and computer where CampusOS is logged in and permanently deletes all stored encrypted portal passwords and portal sessions. Your saved CampusOS data stays intact for your next sign-in."
        confirmLabel="Log out of all devices"
        cancelLabel="Cancel"
        loading={loggingOutAll}
        loadingLabel="Logging out…"
        tone="danger"
        onCancel={() => setConfirmLogoutAllOpen(false)}
        onConfirm={() => void handleLogoutAllDevices()}
      />

      {/* Delete Confirmation Modal */}
      <ConfirmDialog
        open={confirmDeleteOpen}
        ariaLabel={
          session?.isDemo
            ? "Confirm clearing demo session"
            : "Confirm permanent account and data deletion"
        }
        title={
          session?.isDemo
            ? "Exit Demo Session?"
            : `Delete Account (${session?.rollNumber ?? ""})?`
        }
        description={
          session?.isDemo
            ? "This clears your temporary in-memory Demo Mode session and returns you to the login page. No real student records exist or are affected."
            : "This permanently deletes your CampusOS account, cached portal snapshots, attendance simulations, history, preferences, encrypted portal cookies, active sessions, and any stored encrypted credentials. Your official PSG Tech college portal data is untouched."
        }
        confirmLabel={session?.isDemo ? "Exit Demo" : "Yes, Delete My Account"}
        cancelLabel="Cancel"
        loading={deleting}
        loadingLabel="Deleting…"
        tone="danger"
        onCancel={() => setConfirmDeleteOpen(false)}
        onConfirm={() => void handleDeleteData()}
      />
    </div>
  );
}
