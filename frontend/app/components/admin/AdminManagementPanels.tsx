"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Building2,
  Check,
  GitMerge,
  KeyRound,
  Plus,
  ScrollText,
  ShieldCheck,
  UserCheck,
  UserX,
  X,
} from "lucide-react";
import {
  ApiError,
  adminChangePassword,
  adminCreateDepartment,
  adminCreateUser,
  adminListAuditLogs,
  adminListDepartments,
  adminListUsers,
  adminMergeDepartment,
  adminResetUserPassword,
  adminSetUserStatus,
  adminUpdateDepartment,
} from "~/services";
import type {
  AdminUserRecord,
  AuditLogEntry,
  DepartmentRecord,
} from "~/types";
import { AnimatedDialog, AnimatedSelect, ConfirmDialog } from "@/components/ui/PopupPrimitives";

// ------------------------------------------------------------------
// Departments Manager (Super Admin can edit names & merge codes)
// ------------------------------------------------------------------

export function AdminDepartmentsManager({ isSuperAdmin }: { isSuperAdmin: boolean }) {
  const [depts, setDepts] = useState<DepartmentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [editingCode, setEditingCode] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [newCode, setNewCode] = useState("");
  const [newName, setNewName] = useState("");
  const [adding, setAdding] = useState(false);
  const [mergeSource, setMergeSource] = useState("");
  const [mergeTarget, setMergeTarget] = useState("");
  const [confirmMergeOpen, setConfirmMergeOpen] = useState(false);
  const [merging, setMerging] = useState(false);

  useEffect(() => {
    let cancelled = false;
    adminListDepartments()
      .then((list) => {
        if (cancelled) return;
        setDepts(list);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Failed to load departments.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadTick]);

  const handleAddDepartment = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setAdding(true);
    try {
      await adminCreateDepartment(newCode.trim().toUpperCase(), newName.trim());
      setNewCode("");
      setNewName("");
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to add department.");
    } finally {
      setAdding(false);
    }
  };

  const handleRename = async (code: string) => {
    setError(null);
    try {
      await adminUpdateDepartment(code, editName);
      setEditingCode(null);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update department.");
    }
  };

  const handleMerge = (e: React.FormEvent) => {
    e.preventDefault();
    if (!mergeSource || !mergeTarget || mergeSource === mergeTarget) return;
    setConfirmMergeOpen(true);
  };

  const handleConfirmMerge = async () => {
    if (!mergeSource || !mergeTarget || mergeSource === mergeTarget) return;
    setError(null);
    setMerging(true);
    try {
      await adminMergeDepartment(mergeSource, mergeTarget);
      setMergeSource("");
      setMergeTarget("");
      setConfirmMergeOpen(false);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to merge department.");
      setConfirmMergeOpen(false);
    } finally {
      setMerging(false);
    }
  };

  return (
    <div className="space-y-5">
      <h2 className="ec-text-20 font-bold flex items-center gap-2">
        <Building2 className="h-5 w-5 text-[var(--ec-primary)]" />
        Departments ({depts.length})
      </h2>

      {error && <InlineError message={error} />}

      {/* Add Department Form (Admin & Super Admin) */}
      <form
        onSubmit={handleAddDepartment}
        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 sm:p-5 flex flex-wrap items-end gap-3"
      >
        <label className="space-y-1 ec-text-12 w-32">
          <span className="font-semibold text-[var(--ec-muted)]">Code (letters)</span>
          <input
            type="text"
            required
            maxLength={10}
            placeholder="M"
            value={newCode}
            onChange={(e) => setNewCode(e.target.value.toUpperCase().replace(/[^A-Z]/g, ""))}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-14 uppercase"
          />
        </label>
        <label className="space-y-1 ec-text-12 flex-1 min-w-[200px]">
          <span className="font-semibold text-[var(--ec-muted)]">Programme Name</span>
          <input
            type="text"
            required
            minLength={2}
            maxLength={160}
            placeholder="Mechanical Engineering"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
          />
        </label>
        <button
          type="submit"
          disabled={adding || !newCode || newName.trim().length < 2}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white disabled:opacity-40 cursor-pointer"
        >
          <Plus className="h-4 w-4" />
          {adding ? "Adding…" : "Add Department"}
        </button>
      </form>

      {loading ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">Loading departments…</p>
      ) : (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse min-w-[600px] ec-text-14">
              <thead className="bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)] font-mono text-[var(--ec-muted)]">
                <tr>
                  <th className="py-3 px-4 text-left">Code</th>
                  <th className="py-3 px-4 text-left">Programme Name</th>
                  <th className="py-3 px-4 text-left">Aliases</th>
                  <th className="py-3 px-4 text-center">Students</th>
                  {isSuperAdmin && <th className="py-3 px-4 text-right">Action</th>}
                </tr>
              </thead>
              <tbody>
                {depts.map((d) => (
                  <tr key={d.code} className="border-b last:border-b-0 border-[var(--ec-border)]/70">
                    <td className="py-3 px-4 font-mono font-bold text-[var(--ec-primary)]">
                      {d.code}
                    </td>
                    <td className="py-3 px-4">
                      {editingCode === d.code ? (
                        <div className="flex items-center gap-2">
                          <input
                            type="text"
                            value={editName}
                            onChange={(e) => setEditName(e.target.value)}
                            className="flex-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1.5 ec-text-14"
                          />
                          <button
                            type="button"
                            onClick={() => void handleRename(d.code)}
                            className="rounded-lg bg-[var(--ec-primary)] p-1.5 text-white cursor-pointer"
                            aria-label="Save name"
                          >
                            <Check className="h-4 w-4" />
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingCode(null)}
                            className="rounded-lg border border-[var(--ec-border)] p-1.5 text-[var(--ec-muted)] cursor-pointer"
                            aria-label="Cancel"
                          >
                            <X className="h-4 w-4" />
                          </button>
                        </div>
                      ) : (
                        <span className="font-semibold">{d.name}</span>
                      )}
                    </td>
                    <td className="py-3 px-4 font-mono ec-text-12 text-[var(--ec-muted)]">
                      {d.aliases.length > 0 ? d.aliases.join(", ") : "—"}
                    </td>
                    <td className="py-3 px-4 text-center font-mono">{d.studentCount}</td>
                    {isSuperAdmin && (
                      <td className="py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingCode(d.code);
                            setEditName(d.name);
                          }}
                          className="rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-1 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
                        >
                          Edit
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {isSuperAdmin && depts.length >= 2 && (
        <form
          onSubmit={handleMerge}
          className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 sm:p-5 flex flex-wrap items-end gap-3"
        >
          <label className="space-y-1 ec-text-12 flex-1 min-w-[160px]">
            <span className="font-semibold text-[var(--ec-muted)]">Merge Source Code</span>
            <AnimatedSelect
              value={mergeSource}
              onChange={setMergeSource}
              ariaLabel="Merge Source Code"
              options={[
                { value: "", label: "Select source…" },
                ...depts.map((d) => ({ value: d.code, label: `${d.code} — ${d.name}` })),
              ]}
              className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
            />
          </label>
          <label className="space-y-1 ec-text-12 flex-1 min-w-[160px]">
            <span className="font-semibold text-[var(--ec-muted)]">Into Canonical Code</span>
            <AnimatedSelect
              value={mergeTarget}
              onChange={setMergeTarget}
              ariaLabel="Into Canonical Code"
              options={[
                { value: "", label: "Select target…" },
                ...depts
                  .filter((d) => d.code !== mergeSource)
                  .map((d) => ({ value: d.code, label: `${d.code} — ${d.name}` })),
              ]}
              className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
            />
          </label>
          <button
            type="submit"
            disabled={!mergeSource || !mergeTarget || mergeSource === mergeTarget}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white disabled:opacity-40 cursor-pointer"
          >
            <GitMerge className="h-4 w-4" />
            Merge
          </button>
        </form>
      )}

      <ConfirmDialog
        open={confirmMergeOpen}
        title="Merge Department?"
        description={`Merge department ${mergeSource} into ${mergeTarget}? All aliases and references will move to ${mergeTarget}.`}
        confirmLabel="Merge Department"
        cancelLabel="Cancel"
        loading={merging}
        loadingLabel="Merging…"
        tone="primary"
        onCancel={() => setConfirmMergeOpen(false)}
        onConfirm={() => void handleConfirmMerge()}
      />
    </div>
  );
}

// ------------------------------------------------------------------
// Super Admin Accounts Manager
// ------------------------------------------------------------------

export function AdminAccountsManager({ currentAdminId }: { currentAdminId: number }) {
  const [users, setUsers] = useState<AdminUserRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [resetTarget, setResetTarget] = useState<AdminUserRecord | null>(null);
  const [resetPw, setResetPw] = useState("");

  useEffect(() => {
    let cancelled = false;
    adminListUsers()
      .then((list) => {
        if (cancelled) return;
        setUsers(list);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Failed to load admin accounts.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadTick]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await adminCreateUser({ username: username.trim(), displayName: displayName.trim(), password });
      setUsername("");
      setDisplayName("");
      setPassword("");
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create admin.");
    }
  };

  const handleToggleActive = async (u: AdminUserRecord) => {
    setError(null);
    try {
      await adminSetUserStatus(u.id, !u.isActive);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update account status.");
    }
  };

  const handleReset = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resetTarget) return;
    setError(null);
    try {
      await adminResetUserPassword(resetTarget.id, resetPw);
      setResetTarget(null);
      setResetPw("");
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to reset password.");
    }
  };

  return (
    <div className="space-y-5">
      <h2 className="ec-text-20 font-bold flex items-center gap-2">
        <ShieldCheck className="h-5 w-5 text-[var(--ec-accent)]" />
        Admin Accounts
      </h2>

      {error && <InlineError message={error} />}

      <form
        onSubmit={handleCreate}
        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 sm:p-5 grid grid-cols-1 md:grid-cols-4 gap-3 items-end"
      >
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Username</span>
          <input
            type="text"
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="events_admin"
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-14"
          />
        </label>
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Display Name</span>
          <input
            type="text"
            required
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="Events Coordinator"
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
          />
        </label>
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Initial Password (10+ chars)</span>
          <input
            type="password"
            required
            minLength={10}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
          />
        </label>
        <button
          type="submit"
          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white cursor-pointer"
        >
          <Plus className="h-4 w-4" />
          Create Admin
        </button>
      </form>

      {loading ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">Loading accounts…</p>
      ) : (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse min-w-[640px] ec-text-14">
              <thead className="bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)] font-mono text-[var(--ec-muted)]">
                <tr>
                  <th className="py-3 px-4 text-left">Username</th>
                  <th className="py-3 px-4 text-left">Name</th>
                  <th className="py-3 px-4 text-left">Role</th>
                  <th className="py-3 px-4 text-left">Status</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id} className="border-b last:border-b-0 border-[var(--ec-border)]/70">
                    <td className="py-3 px-4 font-mono font-bold">{u.username}</td>
                    <td className="py-3 px-4">{u.displayName}</td>
                    <td className="py-3 px-4 font-mono ec-text-12 uppercase text-[var(--ec-primary)]">
                      {u.role === "super_admin" ? "Super Admin" : "Admin"}
                    </td>
                    <td className="py-3 px-4">
                      <span
                        className="rounded-full px-2.5 py-0.5 ec-text-12 font-semibold"
                        style={{
                          color: u.isActive ? "var(--ec-present)" : "var(--ec-absent)",
                          backgroundColor: u.isActive
                            ? "color-mix(in srgb, var(--ec-present) 14%, transparent)"
                            : "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
                        }}
                      >
                        {u.isActive ? "Active" : "Disabled"}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-right">
                      <div className="inline-flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            setResetTarget(u);
                            setResetPw("");
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
                        >
                          <KeyRound className="h-3.5 w-3.5" />
                          Reset PW
                        </button>
                        {u.id !== currentAdminId && (
                          <button
                            type="button"
                            onClick={() => void handleToggleActive(u)}
                            className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold cursor-pointer"
                            style={{ color: u.isActive ? "var(--ec-absent)" : "var(--ec-present)" }}
                          >
                            {u.isActive ? (
                              <>
                                <UserX className="h-3.5 w-3.5" /> Disable
                              </>
                            ) : (
                              <>
                                <UserCheck className="h-3.5 w-3.5" /> Enable
                              </>
                            )}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <AnimatedDialog
        open={resetTarget !== null}
        onClose={() => setResetTarget(null)}
        ariaLabel={resetTarget ? `Reset password for ${resetTarget.username}` : "Reset password"}
        desktopVariant="modal"
        backdropClassName="bg-black/75"
        panelClassName="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 shadow-2xl"
      >
        {resetTarget && (
          <form onSubmit={handleReset} className="space-y-4">
            <h3 className="ec-text-20 font-bold">Reset Password · {resetTarget.username}</h3>
            <input
              type="password"
              required
              minLength={10}
              autoFocus
              value={resetPw}
              onChange={(e) => setResetPw(e.target.value)}
              placeholder="New password (10+ chars)"
              className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setResetTarget(null)}
                className="rounded-xl border border-[var(--ec-border)] px-4 py-2 ec-text-14 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white cursor-pointer"
              >
                Reset
              </button>
            </div>
          </form>
        )}
      </AnimatedDialog>
    </div>
  );
}

// ------------------------------------------------------------------
// Audit Log Viewer
// ------------------------------------------------------------------

export function AdminAuditLogViewer() {
  const [logs, setLogs] = useState<AuditLogEntry[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    void adminListAuditLogs(150)
      .then(setLogs)
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="space-y-4">
      <h2 className="ec-text-20 font-bold flex items-center gap-2">
        <ScrollText className="h-5 w-5 text-[var(--ec-primary)]" />
        Audit Log
      </h2>

      {loading ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">Loading audit log…</p>
      ) : logs.length === 0 ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">No audit records yet.</p>
      ) : (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden">
          <div className="overflow-x-auto max-h-[65vh] custom-scrollbar">
            <table className="w-full border-collapse min-w-[700px] ec-text-12 font-mono">
              <thead className="sticky top-0 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)] text-[var(--ec-muted)]">
                <tr>
                  <th className="py-2.5 px-3 text-left">Timestamp (UTC)</th>
                  <th className="py-2.5 px-3 text-left">Actor</th>
                  <th className="py-2.5 px-3 text-left">Action</th>
                  <th className="py-2.5 px-3 text-left">Entity</th>
                  <th className="py-2.5 px-3 text-left">Details</th>
                </tr>
              </thead>
              <tbody>
                {logs.map((l) => (
                  <tr key={l.id} className="border-b last:border-b-0 border-[var(--ec-border)]/70">
                    <td className="py-2.5 px-3 text-[var(--ec-muted)] whitespace-nowrap">
                      {l.createdAt.slice(0, 19).replace("T", " ")}
                    </td>
                    <td className="py-2.5 px-3 text-[var(--ec-text)] whitespace-nowrap">
                      {l.actorUsername} <span className="text-[var(--ec-muted)]">({l.actorRole})</span>
                    </td>
                    <td className="py-2.5 px-3 font-bold text-[var(--ec-primary)] whitespace-nowrap">
                      {l.action}
                    </td>
                    <td className="py-2.5 px-3 text-[var(--ec-text)] whitespace-nowrap">
                      {l.entityType}
                      {l.entityId ? `#${l.entityId}` : ""}
                    </td>
                    <td className="py-2.5 px-3 text-[var(--ec-muted)] max-w-md truncate">
                      {JSON.stringify(l.details)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------
// Change Own Password Modal
// ------------------------------------------------------------------

export function ChangePasswordModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const handleClose = () => {
    if (saving) return;
    setError(null);
    setDone(false);
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await adminChangePassword(currentPassword, newPassword);
      setDone(true);
      setCurrentPassword("");
      setNewPassword("");
      setTimeout(() => {
        setDone(false);
        onClose();
      }, 900);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to change password.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <AnimatedDialog
      open={open}
      onClose={handleClose}
      ariaLabel="Change admin password"
      desktopVariant="modal"
      backdropClassName="bg-black/75"
      closeOnOutsideClick={!saving}
      panelClassName="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 shadow-2xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="ec-text-20 font-bold">Change Password</h3>
          <button
            type="button"
            onClick={handleClose}
            aria-label="Close"
            className="p-1.5 text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {error && <InlineError message={error} />}
        {done && (
          <div className="rounded-xl bg-[var(--ec-present)]/15 px-3 py-2 ec-text-14 text-[var(--ec-present)] font-semibold">
            Password updated.
          </div>
        )}

        <input
          type="password"
          required
          autoFocus
          placeholder="Current password"
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
          className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
        />
        <input
          type="password"
          required
          minLength={10}
          placeholder="New password (10+ chars)"
          value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)}
          className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
        />
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={handleClose}
            className="rounded-xl border border-[var(--ec-border)] px-4 py-2 ec-text-14 cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white disabled:opacity-60 cursor-pointer"
          >
            {saving ? "Saving…" : "Update"}
          </button>
        </div>
      </form>
    </AnimatedDialog>
  );
}

function InlineError({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-xl border p-3 ec-text-14 text-[var(--ec-absent)] flex items-center gap-2"
      style={{
        borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
        backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
      }}
    >
      <AlertTriangle className="h-4 w-4 shrink-0" />
      <span>{message}</span>
    </div>
  );
}
