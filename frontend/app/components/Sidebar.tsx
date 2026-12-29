"use client";

import { useCallback, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { motion } from "motion/react";
import {
  BookOpen,
  Calendar,
  CalendarCheck,
  CalendarClock,
  CalendarDays,
  Database,
  FileCheck,
  GraduationCap,
  Info,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  Power,
  RefreshCcw,
  SlidersHorizontal,
} from "lucide-react";
import { calculateProjectedAttendance } from "~/lib/attendance";
import { formatCooldownCountdown } from "~/lib/sync-status";
import { getAttendance, getCourses, getProfile, resolveApiUrl } from "~/services";
import type { TabType } from "~/types";
import { AnimatedTooltip } from "@/components/ui/PopupPrimitives";
import GradientText from "@/components/reactbits/GradientText";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useAttendanceSimulation } from "@/hooks/useAttendanceSimulation";

export type { TabType };

interface SidebarProps {
  activeTab: TabType;
  setActiveTab: (tab: TabType) => void;
  onTriggerSync: () => void;
  manualCooldownSeconds?: number;
  backgroundSyncing?: boolean;
}

interface FloatingTooltip {
  label: string;
  top: number;
  left: number;
}

function formatSyncedShort(iso: string | null | undefined): string {
  if (!iso) return "Not synced";
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "Synced";
  }
}

export default function SideBar({
  activeTab,
  setActiveTab,
  onTriggerSync,
  manualCooldownSeconds = 0,
  backgroundSyncing = false,
}: SidebarProps) {
  const router = useRouter();
  const { session, dataVersion, logout } = useAuth();
  const { prefs, tokens, effectiveAnimation, updatePrefs } = usePreferences();

  const collapsed = prefs.sidebarDefaultCollapsed;
  const [tooltip, setTooltip] = useState<FloatingTooltip | null>(null);
  const [failedPhotoKey, setFailedPhotoKey] = useState<string | null>(null);

  const profileState = useAsyncData(() => getProfile(), [dataVersion]);
  const attendanceState = useAsyncData(() => getAttendance(), [dataVersion]);
  const coursesState = useAsyncData(() => getCourses(), [dataVersion]);
  const { marks } = useAttendanceSimulation();

  const toggleCollapsed = useCallback(() => {
    setTooltip(null);
    updatePrefs({ sidebarDefaultCollapsed: !collapsed }, false);
  }, [collapsed, updatePrefs]);

  const handleLogout = useCallback(async () => {
    await logout();
    router.replace("/");
  }, [logout, router]);

  const summary = useMemo(() => {
    if (
      attendanceState.status !== "ready" ||
      !attendanceState.data ||
      !attendanceState.data.courses.some((c) => c.total > 0)
    ) {
      return null;
    }
    return calculateProjectedAttendance(attendanceState.data, marks, {
      minPercent: prefs.minAttendancePercent,
      exemptionCountsAsAttended: prefs.includeExemptions,
    });
  }, [
    attendanceState.status,
    attendanceState.data,
    marks,
    prefs.minAttendancePercent,
    prefs.includeExemptions,
  ]);

  const safeSubjectCount = summary ? summary.courses.filter((c) => c.meetsMinimum).length : 0;
  const totalSubjectCount = summary ? summary.courses.length : 0;
  const isDemo = Boolean(session?.isDemo);

  const showTooltip = useCallback(
    (label: string, el: HTMLElement) => {
      if (!collapsed) return;
      const rect = el.getBoundingClientRect();
      setTooltip({ label, top: rect.top + rect.height / 2, left: rect.right + 12 });
    },
    [collapsed]
  );

  const hideTooltip = useCallback(() => setTooltip(null), []);

  const displayName = profileState.data?.name || session?.name || "Student";
  const displayRoll = profileState.data?.rollNumber || session?.rollNumber || "";
  const semesterLabel = profileState.data?.semesterLabel || "Current Semester";
  const totalCredits = coursesState.data?.totalCredits ?? null;
  const profileHasPhoto = profileState.data
    ? Boolean(profileState.data.hasPhoto)
    : Boolean(session?.hasPhoto);
  const photoKey = `${displayRoll}:${dataVersion}:${profileHasPhoto ? "1" : "0"}`;
  const hasPhoto = Boolean(profileHasPhoto && failedPhotoKey !== photoKey);
  const initials = displayName
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");

  return (
    <>
      <aside
        aria-label="Primary navigation"
        className={`hidden min-[850px]:flex relative flex-col m-3 h-[calc(100vh-1.5rem)] rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)]/95 backdrop-blur-xl text-[var(--ec-text)] shrink-0 overflow-hidden shadow-2xl transition-[width] duration-300 ease-out ${
          collapsed ? "w-[84px]" : "w-[300px]"
        }`}
      >
        {/* Signature Animated Gradient Edge */}
        <div
          aria-hidden="true"
          className="ec-sidebar-edge absolute left-0 top-6 bottom-6 w-[3.5px] rounded-r-full opacity-90"
        />

        {/* Top Brand + Profile Header */}
        <div
          className={`flex items-center border-b border-[var(--ec-border)] ${
            collapsed ? "flex-col gap-2.5 px-2.5 py-4" : "justify-between px-4 py-4 pl-5"
          }`}
        >
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setActiveTab("info")}
              aria-label="Open Your Info"
              className="relative h-11 w-11 rounded-2xl overflow-hidden border-2 border-[var(--ec-primary)]/60 shrink-0 cursor-pointer transition hover:scale-105"
              style={{
                background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
              }}
            >
              {hasPhoto ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  key={`${displayRoll}-${dataVersion}`}
                  src={resolveApiUrl(`/api/student/photo?v=${dataVersion}`)}
                  alt={displayName}
                  onError={() => setFailedPhotoKey(photoKey)}
                  className="h-full w-full object-cover"
                />
              ) : (
                <span className="h-full w-full flex items-center justify-center font-heading font-extrabold ec-text-14 text-white">
                  {initials || "CO"}
                </span>
              )}
            </button>

            {!collapsed && (
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <h2 className="ec-text-16 font-extrabold leading-tight truncate">
                    <GradientText
                      colors={[tokens.primary, tokens.accent, tokens.primary]}
                      animationSpeed={7}
                    >
                      CampusOS
                    </GradientText>
                  </h2>
                  {isDemo && (
                    <span
                      className="rounded-full border px-1.5 py-0.2 text-[10px] font-mono font-bold uppercase text-[var(--ec-exemption)] shrink-0"
                      style={{
                        borderColor: "color-mix(in srgb, var(--ec-exemption) 50%, transparent)",
                        backgroundColor: "color-mix(in srgb, var(--ec-exemption) 14%, transparent)",
                      }}
                    >
                      Demo
                    </span>
                  )}
                </div>
                <p className="ec-text-12 font-semibold text-[var(--ec-text)] truncate mt-0.5">
                  {displayName}
                </p>
                <p className="text-[11px] font-mono text-[var(--ec-muted)] truncate">
                  {displayRoll}
                  {session?.batch ? ` · ${session.batch}` : ""}
                </p>
              </div>
            )}
          </div>

          <div className={`flex items-center shrink-0 ${collapsed ? "flex-col gap-1.5" : "gap-1"}`}>
            {!isDemo && (() => {
              const syncOnCooldown = manualCooldownSeconds > 0 && !backgroundSyncing;
              const countdownText = formatCooldownCountdown(manualCooldownSeconds);
              const syncTooltip = backgroundSyncing
                ? "Background sync running — click to view"
                : syncOnCooldown
                  ? `Manual sync available in ${countdownText}`
                  : `Sync portal data · Last synced: ${formatSyncedShort(session?.lastSyncedAt)}`;
              return (
                <button
                  type="button"
                  disabled={syncOnCooldown}
                  onClick={onTriggerSync}
                  onMouseEnter={(e) => showTooltip(syncTooltip, e.currentTarget)}
                  onMouseLeave={hideTooltip}
                  aria-label={syncTooltip}
                  title={syncTooltip}
                  data-testid="sidebar-sync-button"
                  className={`group rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] flex items-center justify-center gap-1 transition ${
                    collapsed ? "p-2" : syncOnCooldown ? "px-2 py-1.5" : "p-2"
                  } ${
                    syncOnCooldown
                      ? "opacity-55 cursor-not-allowed text-[var(--ec-muted)]"
                      : "cursor-pointer text-[var(--ec-text)] hover:border-[var(--ec-primary)] hover:text-[var(--ec-primary)]"
                  }`}
                >
                  <RefreshCcw
                    className={`h-4 w-4 shrink-0 ${
                      backgroundSyncing
                        ? "animate-spin text-[var(--ec-primary)]"
                        : syncOnCooldown
                          ? ""
                          : "transition-transform duration-500 group-hover:rotate-180"
                    }`}
                    aria-hidden="true"
                  />
                  {!collapsed && syncOnCooldown && (
                    <span className="font-mono text-[11px] font-semibold tabular-nums">
                      {countdownText}
                    </span>
                  )}
                </button>
              );
            })()}

            <button
              type="button"
              onClick={toggleCollapsed}
              onMouseEnter={(e) =>
                showTooltip(collapsed ? "Expand sidebar" : "Collapse sidebar", e.currentTarget)
              }
              onMouseLeave={hideTooltip}
              onFocus={(e) =>
                showTooltip(collapsed ? "Expand sidebar" : "Collapse sidebar", e.currentTarget)
              }
              onBlur={hideTooltip}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-expanded={!collapsed}
              className="cursor-pointer p-2 rounded-xl border border-transparent hover:border-[var(--ec-border)] hover:bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] transition"
            >
              {collapsed ? (
                <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Per-Subject Attendance Standing Widget (no total attendance %) */}
        {collapsed ? (
          <div className="flex justify-center py-3 border-b border-[var(--ec-border)]/70">
            <button
              type="button"
              onClick={() => setActiveTab("attendance")}
              onMouseEnter={(e) =>
                showTooltip(
                  summary
                    ? `Subjects ≥${prefs.minAttendancePercent}%: ${safeSubjectCount} of ${totalSubjectCount}`
                    : "Attendance: Yet to be Published",
                  e.currentTarget
                )
              }
              onMouseLeave={hideTooltip}
              className="h-12 w-12 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] flex flex-col items-center justify-center cursor-pointer hover:border-[var(--ec-primary)] transition"
              aria-label="Open Attendance"
            >
              <span
                className="font-mono text-xs font-extrabold"
                style={{
                  color:
                    !summary
                      ? "var(--ec-muted)"
                      : safeSubjectCount === totalSubjectCount
                        ? "var(--ec-present)"
                        : "var(--ec-absent)",
                }}
              >
                {summary ? `${safeSubjectCount}/${totalSubjectCount}` : "—"}
              </span>
              <span className="text-[9px] font-mono uppercase text-[var(--ec-muted)]">Subj</span>
            </button>
          </div>
        ) : (
          <div
            className="mx-4 mt-3.5 rounded-2xl border border-[var(--ec-border)] p-3.5 space-y-2"
            style={{
              background:
                "linear-gradient(135deg, var(--ec-surface-elevated) 0%, rgba(var(--ec-primary-rgb), 0.12) 100%)",
            }}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--ec-primary)] truncate">
                {semesterLabel}
              </span>
              <button
                type="button"
                onClick={() => setActiveTab("attendance")}
                className="rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2 py-0.5 font-mono text-[11px] font-bold cursor-pointer hover:border-[var(--ec-primary)] transition"
                style={{
                  color:
                    !summary
                      ? "var(--ec-muted)"
                      : safeSubjectCount === totalSubjectCount
                        ? "var(--ec-present)"
                        : "var(--ec-absent)",
                }}
              >
                {summary
                  ? `${safeSubjectCount}/${totalSubjectCount} ≥${prefs.minAttendancePercent}%`
                  : "Unpublished"}
              </button>
            </div>
            <div className="ec-text-12 text-[var(--ec-muted)] flex items-center justify-between">
              <span>Credits</span>
              <strong className="font-mono text-[var(--ec-text)]">
                {totalCredits !== null ? totalCredits : "—"}
              </strong>
            </div>
            <div className="ec-text-12 text-[var(--ec-muted)] flex items-center justify-between">
              <span>{isDemo ? "Mode" : "Synced"}</span>
              <span className="font-mono text-[var(--ec-text)]">
                {isDemo ? "Demo" : formatSyncedShort(session?.lastSyncedAt)}
              </span>
            </div>
          </div>
        )}

        {/* Navigation Links with Sliding Active Pill */}
        <nav className="flex-1 overflow-y-auto min-h-0 custom-scrollbar px-3.5 py-3 space-y-4">
          <div className="space-y-1">
            <NavItem
              tabId="overview"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={LayoutDashboard}
              label="Overview"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
          </div>

          <NavSection title="STUDY" collapsed={collapsed}>
            <NavItem
              tabId="attendance"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={CalendarCheck}
              label="Attendance"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="timetable-calendar"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={Calendar}
              label="Timetable Calendar"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="courses"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={BookOpen}
              label="Courses"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="question-bank"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={Database}
              label="Question Bank"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
          </NavSection>

          <NavSection title="ASSESSMENTS" collapsed={collapsed}>
            <NavItem
              tabId="exam-timetable"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={CalendarClock}
              label="Timetable"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="internal-marks"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={FileCheck}
              label="Internal Marks"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="cgpa"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={GraduationCap}
              label="CGPA and End Semester Marks"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
          </NavSection>

          <NavSection title="EVENTS" collapsed={collapsed}>
            <NavItem
              tabId="events"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={CalendarDays}
              label="Events"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
          </NavSection>

          <NavSection title="ACCOUNT" collapsed={collapsed}>
            <NavItem
              tabId="info"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={Info}
              label="Your Info"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <NavItem
              tabId="settings"
              activeTab={activeTab}
              onClick={setActiveTab}
              icon={SlidersHorizontal}
              label="Settings"
              collapsed={collapsed}
              animatePill={effectiveAnimation !== "off"}
              onHover={showTooltip}
              onLeave={hideTooltip}
            />
            <button
              type="button"
              onClick={() => void handleLogout()}
              onMouseEnter={(e) => showTooltip(isDemo ? "Exit Demo" : "Logout", e.currentTarget)}
              onMouseLeave={hideTooltip}
              onFocus={(e) => showTooltip(isDemo ? "Exit Demo" : "Logout", e.currentTarget)}
              onBlur={hideTooltip}
              aria-label={isDemo ? "Exit Demo" : "Logout"}
              className={`group relative flex items-center w-full cursor-pointer rounded-xl border border-transparent text-[var(--ec-absent)] hover:bg-[var(--ec-absent)]/12 transition ${
                collapsed ? "justify-center p-2.5" : "gap-3 px-3 py-2.5"
              }`}
            >
              <Power className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
              {!collapsed && (
                <span className="text-left ec-text-14 font-semibold truncate">
                  {isDemo ? "Exit Demo" : "Logout"}
                </span>
              )}
            </button>
          </NavSection>
        </nav>
      </aside>

      {/* Non-clipping animated tooltip for minimized sidebar */}
      <AnimatedTooltip
        open={Boolean(collapsed && tooltip)}
        label={tooltip?.label ?? ""}
        top={tooltip?.top ?? 0}
        left={tooltip?.left ?? 0}
        placement="right"
      />
    </>
  );
}

function NavSection({
  title,
  collapsed,
  children,
}: {
  title: string;
  collapsed: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1">
      {collapsed ? (
        <div className="mx-auto my-2 h-px w-8 bg-[var(--ec-border)]" aria-hidden="true" />
      ) : (
        <h3 className="px-2.5 pb-1 text-[11px] font-bold tracking-widest text-[var(--ec-muted)]">
          {title}
        </h3>
      )}
      {children}
    </div>
  );
}

interface NavItemProps {
  tabId: TabType;
  activeTab: TabType;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
  collapsed: boolean;
  animatePill: boolean;
  onHover: (label: string, el: HTMLElement) => void;
  onLeave: () => void;
}

function NavItem({
  tabId,
  activeTab,
  onClick,
  icon: Icon,
  label,
  collapsed,
  animatePill,
  onHover,
  onLeave,
}: NavItemProps) {
  const isActive = activeTab === tabId;

  return (
    <button
      type="button"
      onClick={() => onClick(tabId)}
      onMouseEnter={(e) => onHover(label, e.currentTarget)}
      onMouseLeave={onLeave}
      onFocus={(e) => onHover(label, e.currentTarget)}
      onBlur={onLeave}
      aria-label={label}
      aria-current={isActive ? "page" : undefined}
      className={`group relative flex items-center w-full cursor-pointer rounded-xl transition-colors duration-200 ${
        collapsed ? "justify-center p-2.5" : "gap-3 px-3 py-2.5"
      } ${
        isActive
          ? "text-[var(--ec-text)] font-semibold"
          : "text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:bg-[var(--ec-surface-elevated)]/70"
      }`}
    >
      {isActive &&
        (animatePill ? (
          <motion.span
            layoutId="sidebar-active-pill"
            transition={{ type: "spring", stiffness: 380, damping: 30 }}
            className="absolute inset-0 rounded-xl border"
            style={{
              backgroundColor: "rgba(var(--ec-primary-rgb), 0.16)",
              borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
              boxShadow: "0 6px 20px -10px rgba(var(--ec-primary-rgb), 0.7)",
            }}
            aria-hidden="true"
          />
        ) : (
          <span
            className="absolute inset-0 rounded-xl border"
            style={{
              backgroundColor: "rgba(var(--ec-primary-rgb), 0.16)",
              borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
            }}
            aria-hidden="true"
          />
        ))}

      {isActive && (
        <span
          className="relative z-10 absolute left-0 top-1/2 -translate-y-1/2 h-5 w-1 rounded-r-full bg-[var(--ec-primary)]"
          aria-hidden="true"
        />
      )}
      <Icon
        className={`relative z-10 h-[18px] w-[18px] shrink-0 transition-colors ${
          isActive ? "text-[var(--ec-primary)]" : "group-hover:text-[var(--ec-text)]"
        }`}
        aria-hidden="true"
      />
      {!collapsed && (
        <span className="relative z-10 text-left ec-text-14 leading-snug truncate">{label}</span>
      )}
    </button>
  );
}
