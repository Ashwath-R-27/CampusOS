"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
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
  LayoutGrid,
  Power,
  RefreshCcw,
  Settings,
  X,
} from "lucide-react";
import { formatCooldownCountdown } from "~/lib/sync-status";
import type { TabType } from "~/types";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";
import { useIsMobileViewport } from "@/hooks/usePopupBehavior";

export type { TabType };

interface NavbarProps {
  activeTab: TabType;
  setActiveTab: (tab: TabType) => void;
  onTriggerSync: () => void;
  manualCooldownSeconds?: number;
  backgroundSyncing?: boolean;
}

export const TAB_METADATA: Record<
  TabType,
  { shortLabel: string; label: string; icon: React.ElementType; accent: string }
> = {
  overview: { shortLabel: "Overview", label: "Overview", icon: LayoutDashboard, accent: "var(--ec-primary)" },
  attendance: { shortLabel: "Attend", label: "Attendance", icon: CalendarCheck, accent: "var(--ec-present)" },
  "timetable-calendar": { shortLabel: "Calendar", label: "Timetable Calendar", icon: Calendar, accent: "var(--ec-accent)" },
  courses: { shortLabel: "Courses", label: "Courses", icon: BookOpen, accent: "var(--ec-primary)" },
  "question-bank": { shortLabel: "Q-Bank", label: "Question Bank", icon: Database, accent: "#A78BFA" },
  "exam-timetable": { shortLabel: "Exams", label: "Exam Timetable", icon: CalendarClock, accent: "var(--ec-exemption)" },
  "internal-marks": { shortLabel: "Marks", label: "Internal Marks", icon: FileCheck, accent: "var(--ec-primary)" },
  cgpa: { shortLabel: "CGPA", label: "CGPA & Grades", icon: GraduationCap, accent: "var(--ec-accent)" },
  events: { shortLabel: "Events", label: "Events", icon: CalendarDays, accent: "#F472B6" },
  info: { shortLabel: "Info", label: "Your Info", icon: Info, accent: "var(--ec-primary)" },
  settings: { shortLabel: "Settings", label: "Settings", icon: Settings, accent: "var(--ec-muted)" },
};

export default function NavBar({
  activeTab,
  setActiveTab,
  onTriggerSync,
  manualCooldownSeconds = 0,
  backgroundSyncing = false,
}: NavbarProps) {
  const router = useRouter();
  const { session, logout } = useAuth();
  const { prefs } = usePreferences();
  const isMobileDock = useIsMobileViewport(850);
  const [showMore, setShowMore] = useState(false);
  const isDemo = Boolean(session?.isDemo);

  const primaryDockTabs = useMemo<TabType[]>(() => {
    const raw = prefs.mobileDockTabs;
    if (Array.isArray(raw) && raw.length === 4) return raw;
    return ["overview", "timetable-calendar", "internal-marks", "cgpa"];
  }, [prefs.mobileDockTabs]);

  const isMoreActive = !primaryDockTabs.includes(activeTab);

  // Close the mobile-only sheet if viewport widens past the 850px dock breakpoint
  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia("(max-width: 849px)");
    const onChange = (e: MediaQueryListEvent) => {
      if (!e.matches) setShowMore(false);
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  function selectModule(tab: TabType) {
    setActiveTab(tab);
    setShowMore(false);
  }

  return (
    <>
      {/* Floating blurred mobile bottom dock (customizable 4 slots + More) */}
      <nav
        aria-label="Mobile navigation"
        className="min-[850px]:hidden fixed bottom-[calc(env(safe-area-inset-bottom,0px)+12px)] left-1/2 -translate-x-1/2 w-[calc(100%-1.5rem)] max-w-[440px] z-40 rounded-[26px] border border-[var(--ec-border)] bg-[var(--ec-surface)]/92 backdrop-blur-xl px-1.5 py-1.5 shadow-2xl grid grid-cols-5 gap-1"
      >
        {primaryDockTabs.map((tabId) => {
          const meta = TAB_METADATA[tabId] ?? TAB_METADATA.overview;
          return (
            <DockButton
              key={tabId}
              tabId={tabId}
              activeTab={activeTab}
              onClick={selectModule}
              icon={meta.icon}
              label={meta.shortLabel}
            />
          );
        })}

        <button
          type="button"
          onClick={() => setShowMore(true)}
          aria-haspopup="dialog"
          aria-expanded={showMore}
          className={`relative flex flex-col items-center justify-center gap-0.5 py-1.5 px-1 rounded-2xl border transition-all duration-200 active:scale-95 cursor-pointer ${
            showMore || isMoreActive
              ? "text-[var(--ec-primary)]"
              : "border-transparent text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
          }`}
          style={
            showMore || isMoreActive
              ? {
                  backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)",
                  borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
                }
              : undefined
          }
        >
          <LayoutGrid className="h-5 w-5 shrink-0" aria-hidden="true" />
          <span className="text-[11px] font-semibold leading-tight">More</span>
          {isMoreActive && (
            <span
              className="absolute top-1 right-2 h-1.5 w-1.5 rounded-full bg-[var(--ec-accent)]"
              aria-hidden="true"
            />
          )}
        </button>
      </nav>

      {/* Sliding "More" bottom sheet (shared sheet animation + swipe down to close) */}
      <AnimatedDialog
        open={showMore && isMobileDock}
        onClose={() => setShowMore(false)}
        ariaLabel="More navigation links"
        alwaysSheet
        showMobileHandle
        backdropClassName="bg-black/60"
        overlayClassName="min-[850px]:hidden"
        panelClassName="w-full bg-[var(--ec-surface)] border-t border-[var(--ec-border)] rounded-t-[28px] pb-[calc(env(safe-area-inset-bottom,0px)+20px)] px-4 shadow-2xl"
      >
        <div
          data-sheet-drag-zone="true"
          className="flex items-center justify-between mt-2 mb-4 px-1"
        >
          <div className="flex items-center gap-2">
            <h2 className="ec-text-16 font-bold text-[var(--ec-text)]">All Modules</h2>
            {isDemo && (
              <span className="rounded-full bg-[var(--ec-exemption)] px-2 py-0.5 font-mono text-[10px] font-extrabold uppercase text-black">
                Demo
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {!isDemo && (() => {
              const syncOnCooldown = manualCooldownSeconds > 0 && !backgroundSyncing;
              const countdownText = formatCooldownCountdown(manualCooldownSeconds);
              return (
                <button
                  type="button"
                  disabled={syncOnCooldown}
                  onClick={() => {
                    if (syncOnCooldown) return;
                    setShowMore(false);
                    onTriggerSync();
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-12 font-semibold transition ${
                    syncOnCooldown
                      ? "opacity-55 cursor-not-allowed text-[var(--ec-muted)]"
                      : "text-[var(--ec-text)] cursor-pointer"
                  }`}
                >
                  <RefreshCcw
                    className={`h-3.5 w-3.5 text-[var(--ec-primary)] ${
                      backgroundSyncing ? "animate-spin" : ""
                    }`}
                    aria-hidden="true"
                  />
                  {backgroundSyncing
                    ? "Syncing…"
                    : syncOnCooldown
                      ? `Sync (${countdownText})`
                      : "Sync"}
                </button>
              );
            })()}
            <button
              type="button"
              onClick={() => setShowMore(false)}
              aria-label="Close navigation sheet"
              className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-2 text-[var(--ec-muted)] hover:text-[var(--ec-text)] transition cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="max-h-[60vh] overflow-y-auto custom-scrollbar space-y-4 pr-1">
          <SheetGroup title="STUDY">
            {(["overview", "attendance", "timetable-calendar", "courses", "question-bank"] as TabType[]).map(
              (t) => (
                <SheetItem
                  key={t}
                  tabId={t}
                  activeTab={activeTab}
                  onClick={selectModule}
                  icon={TAB_METADATA[t].icon}
                  label={TAB_METADATA[t].label}
                  accent={TAB_METADATA[t].accent}
                />
              )
            )}
          </SheetGroup>

          <SheetGroup title="ASSESSMENTS">
            {(["exam-timetable", "internal-marks", "cgpa"] as TabType[]).map((t) => (
              <SheetItem
                key={t}
                tabId={t}
                activeTab={activeTab}
                onClick={selectModule}
                icon={TAB_METADATA[t].icon}
                label={TAB_METADATA[t].label}
                accent={TAB_METADATA[t].accent}
              />
            ))}
          </SheetGroup>

          <SheetGroup title="EVENTS">
            {(["events"] as TabType[]).map((t) => (
              <SheetItem
                key={t}
                tabId={t}
                activeTab={activeTab}
                onClick={selectModule}
                icon={TAB_METADATA[t].icon}
                label={TAB_METADATA[t].label}
                accent={TAB_METADATA[t].accent}
              />
            ))}
          </SheetGroup>

          <SheetGroup title="ACCOUNT">
            {(["info", "settings"] as TabType[]).map((t) => (
              <SheetItem
                key={t}
                tabId={t}
                activeTab={activeTab}
                onClick={selectModule}
                icon={TAB_METADATA[t].icon}
                label={TAB_METADATA[t].label}
                accent={TAB_METADATA[t].accent}
              />
            ))}
            <button
              type="button"
              onClick={async () => {
                setShowMore(false);
                await logout();
                router.replace("/");
              }}
              className="flex items-center gap-2.5 rounded-2xl border px-3.5 py-3 text-left transition cursor-pointer text-[var(--ec-absent)]"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-absent) 10%, transparent)",
              }}
            >
              <div className="h-8 w-8 rounded-xl flex items-center justify-center shrink-0 bg-[var(--ec-absent)]/15">
                <Power className="h-4 w-4" aria-hidden="true" />
              </div>
              <span className="ec-text-14 font-semibold leading-tight">
                {isDemo ? "Exit Demo" : "Logout"}
              </span>
            </button>
          </SheetGroup>
        </div>
      </AnimatedDialog>
    </>
  );
}

function DockButton({
  tabId,
  activeTab,
  onClick,
  icon: Icon,
  label,
}: {
  tabId: TabType;
  activeTab: TabType;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
}) {
  const isActive = activeTab === tabId;

  return (
    <button
      type="button"
      onClick={() => onClick(tabId)}
      aria-current={isActive ? "page" : undefined}
      className={`flex flex-col items-center justify-center gap-0.5 py-1.5 px-1 rounded-2xl border transition-all duration-200 active:scale-95 cursor-pointer ${
        isActive
          ? "text-[var(--ec-text)]"
          : "border-transparent text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
      }`}
      style={
        isActive
          ? {
              backgroundColor: "rgba(var(--ec-primary-rgb), 0.16)",
              borderColor: "rgba(var(--ec-primary-rgb), 0.5)",
              boxShadow: "0 0 16px -4px rgba(var(--ec-primary-rgb), 0.65)",
            }
          : undefined
      }
    >
      <Icon
        className={`h-5 w-5 shrink-0 transition-transform ${
          isActive ? "text-[var(--ec-primary)] scale-110" : ""
        }`}
        aria-hidden="true"
      />
      <span className={`text-[11px] leading-tight truncate max-w-full ${isActive ? "font-bold" : "font-medium"}`}>
        {label}
      </span>
    </button>
  );
}

function SheetGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="text-[11px] font-bold tracking-widest text-[var(--ec-muted)] mb-2 px-1">{title}</h3>
      <div className="grid grid-cols-2 gap-2.5">{children}</div>
    </div>
  );
}

function SheetItem({
  tabId,
  activeTab,
  onClick,
  icon: Icon,
  label,
  accent,
}: {
  tabId: TabType;
  activeTab: TabType;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
  accent: string;
}) {
  const isActive = activeTab === tabId;

  return (
    <button
      type="button"
      onClick={() => onClick(tabId)}
      aria-current={isActive ? "page" : undefined}
      className={`flex items-center gap-2.5 rounded-2xl border px-3.5 py-3 text-left transition active:scale-[0.98] cursor-pointer ${
        isActive
          ? "text-[var(--ec-text)]"
          : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-text)] hover:border-[var(--ec-primary)]/50"
      }`}
      style={
        isActive
          ? {
              borderColor: "rgba(var(--ec-primary-rgb), 0.6)",
              backgroundColor: "rgba(var(--ec-primary-rgb), 0.15)",
            }
          : undefined
      }
    >
      <div
        className="h-8 w-8 rounded-xl flex items-center justify-center shrink-0"
        style={{ backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)", color: accent }}
      >
        <Icon className="h-4 w-4" aria-hidden="true" />
      </div>
      <span className="ec-text-12 font-semibold leading-tight">{label}</span>
    </button>
  );
}
