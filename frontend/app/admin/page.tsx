"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Building2,
  CalendarDays,
  CalendarOff,
  KeyRound,
  LogOut,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { adminLogout, getAdminSession } from "~/services";
import type { AdminSession } from "~/types";
import { AdminEventsManager } from "@/components/admin/AdminEventsManager";
import { AdminHolidaysManager } from "@/components/admin/AdminHolidaysManager";
import { AdminLoginCard } from "@/components/admin/AdminLoginCard";
import {
  AdminAccountsManager,
  AdminDepartmentsManager,
  AdminAuditLogViewer,
  ChangePasswordModal,
} from "@/components/admin/AdminManagementPanels";
import { useAuth } from "@/context/AuthContext";

type AdminTab = "events" | "holidays" | "departments" | "admins" | "audit";

export default function AdminPortalPage() {
  const router = useRouter();
  const { session: studentSession, loading: studentLoading, logout: studentLogout } = useAuth();
  const [admin, setAdmin] = useState<AdminSession | null>(null);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState<AdminTab>("events");
  const [pwModalOpen, setPwModalOpen] = useState(false);

  const isDemoSession = Boolean(studentSession?.authenticated && studentSession?.isDemo);

  useEffect(() => {
    if (studentLoading || isDemoSession) return;
    let cancelled = false;
    void getAdminSession()
      .then((sess) => {
        if (!cancelled) setAdmin(sess);
      })
      .catch(() => {
        if (!cancelled) setAdmin(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [studentLoading, isDemoSession]);

  if (studentLoading) {
    return (
      <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-muted)] flex items-center justify-center ec-text-14">
        Checking admin session…
      </div>
    );
  }

  if (isDemoSession) {
    return (
      <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] flex items-center justify-center p-4">
        <div className="max-w-md w-full rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 sm:p-8 space-y-5 shadow-2xl text-center">
          <div
            className="mx-auto h-14 w-14 rounded-2xl flex items-center justify-center"
            style={{
              backgroundColor: "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
              color: "var(--ec-absent)",
            }}
          >
            <ShieldAlert className="h-7 w-7" aria-hidden="true" />
          </div>
          <div className="space-y-1.5">
            <span className="inline-block rounded-full bg-[var(--ec-exemption)] px-2.5 py-0.5 font-mono text-[11px] font-extrabold uppercase text-black">
              Demo Mode
            </span>
            <h1 className="ec-text-24 font-extrabold text-[var(--ec-text)]">
              Admin Access Disabled
            </h1>
            <p className="ec-text-14 text-[var(--ec-muted)]">
              Demo accounts cannot access admin pages. Exit Demo Mode if you need to sign in to an
              administrator account.
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
            <button
              type="button"
              onClick={() => router.replace("/dashboard")}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2.5 ec-text-14 font-semibold text-white cursor-pointer"
            >
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
              Back to Demo
            </button>
            <button
              type="button"
              onClick={async () => {
                await studentLogout();
                router.replace("/");
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-absent)] cursor-pointer"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              Exit Demo
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-muted)] flex items-center justify-center ec-text-14">
        Checking admin session…
      </div>
    );
  }

  if (!admin) {
    return <AdminLoginCard onSuccess={(sess) => setAdmin(sess)} />;
  }

  const isSuperAdmin = admin.role === "super_admin";

  const tabs: Array<{ id: AdminTab; label: string; Icon: React.ElementType }> = [
    { id: "events", label: "Events", Icon: CalendarDays },
    { id: "holidays", label: "Holidays", Icon: CalendarOff },
    { id: "departments", label: "Departments", Icon: Building2 },
    ...(isSuperAdmin ? [{ id: "admins" as const, label: "Admins", Icon: ShieldCheck }] : []),
    { id: "audit", label: "Audit Log", Icon: ScrollText },
  ];

  const handleLogout = async () => {
    await adminLogout();
    setAdmin(null);
  };

  return (
    <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)]">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 border-b border-[var(--ec-border)] bg-[var(--ec-surface)]/95 backdrop-blur-xl">
        <div className="max-w-[1440px] mx-auto px-4 sm:px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className="h-9 w-9 rounded-xl flex items-center justify-center font-heading font-extrabold text-white text-sm"
              style={{ background: "linear-gradient(135deg, var(--ec-primary), var(--ec-accent))" }}
            >
              CO
            </div>
            <div>
              <h1 className="ec-text-16 font-extrabold flex items-center gap-2">
                CampusOS Admin
                <span className="rounded-full border border-[var(--ec-primary)]/40 bg-[var(--ec-primary)]/12 px-2 py-0.5 font-mono text-[11px] uppercase text-[var(--ec-primary)]">
                  {isSuperAdmin ? "Super Admin" : "Admin"}
                </span>
              </h1>
              <p className="ec-text-12 font-mono text-[var(--ec-muted)]">
                {admin.displayName} (@{admin.username})
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPwModalOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
            >
              <KeyRound className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
              Password
            </button>
            <button
              type="button"
              onClick={() => void handleLogout()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-12 font-semibold text-[var(--ec-absent)] hover:border-[var(--ec-absent)] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              Logout
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="max-w-[1440px] mx-auto px-4 sm:px-6 pb-2.5 flex gap-1.5 overflow-x-auto no-scrollbar">
          {tabs.map(({ id, label, Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setActiveTab(id)}
                className={`whitespace-nowrap inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 ec-text-14 font-semibold transition cursor-pointer shrink-0 ${
                  active
                    ? "bg-[var(--ec-primary)] text-white"
                    : "text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:bg-[var(--ec-surface-elevated)]"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                {label}
              </button>
            );
          })}
        </div>
      </header>

      <main className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 sm:py-8">
        {activeTab === "events" && <AdminEventsManager />}
        {activeTab === "holidays" && <AdminHolidaysManager />}
        {activeTab === "departments" && <AdminDepartmentsManager isSuperAdmin={isSuperAdmin} />}
        {activeTab === "admins" && isSuperAdmin && (
          <AdminAccountsManager currentAdminId={admin.id} />
        )}
        {activeTab === "audit" && <AdminAuditLogViewer />}
      </main>

      <ChangePasswordModal open={pwModalOpen} onClose={() => setPwModalOpen(false)} />
    </div>
  );
}
