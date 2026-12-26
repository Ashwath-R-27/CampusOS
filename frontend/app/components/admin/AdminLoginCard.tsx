"use client";

import { useState } from "react";
import { AlertTriangle, Eye, EyeOff, Lock, Shield, User } from "lucide-react";
import { ApiError, adminLogin } from "~/services";
import type { AdminSession } from "~/types";
import { AmbientBackground } from "@/components/ui/AmbientBackground";

export function AdminLoginCard({ onSuccess }: { onSuccess: (sess: AdminSession) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!username.trim() || !password) {
      setError("Enter both username and password.");
      return;
    }
    setSubmitting(true);
    try {
      const sess = await adminLogin(username.trim(), password);
      setPassword("");
      onSuccess(sess);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="relative min-h-screen w-full bg-[var(--ec-bg)] text-[var(--ec-text)] flex items-center justify-center px-4 py-10 overflow-hidden">
      <AmbientBackground intensity={0.3} />

      <div className="relative z-10 w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)]/95 backdrop-blur-xl p-6 sm:p-8 shadow-2xl space-y-6">
        <div className="flex items-center justify-between gap-3">
          <div>
            <div className="inline-flex items-center gap-1.5 ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-primary)] mb-1">
              <Shield className="h-3.5 w-3.5" aria-hidden="true" />
              CampusOS Admin
            </div>
            <h1 className="ec-text-28 font-extrabold text-[var(--ec-text)]">Admin Sign In</h1>
          </div>
          <div
            className="h-11 w-11 rounded-2xl flex items-center justify-center font-heading font-extrabold text-white shrink-0"
            style={{ background: "linear-gradient(135deg, var(--ec-primary), var(--ec-accent))" }}
          >
            CO
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-2xl border p-3.5 flex items-start gap-2.5 ec-text-14"
            style={{
              borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
            }}
          >
            <AlertTriangle className="h-5 w-5 text-[var(--ec-absent)] shrink-0 mt-0.5" />
            <span className="text-[var(--ec-text)]">{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="admin-username" className="block ec-text-14 font-semibold">
              Username
            </label>
            <div className="relative">
              <User className="h-4 w-4 text-[var(--ec-muted)] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                id="admin-username"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] pl-10 pr-4 py-3 font-mono ec-text-14 text-[var(--ec-text)] focus:border-[var(--ec-primary)] focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="admin-password" className="block ec-text-14 font-semibold">
              Password
            </label>
            <div className="relative">
              <Lock className="h-4 w-4 text-[var(--ec-muted)] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                id="admin-password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] pl-10 pr-12 py-3 ec-text-14 text-[var(--ec-text)] focus:border-[var(--ec-primary)] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                className="absolute right-3 top-1/2 -translate-y-1/2 p-1.5 text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-2xl py-3 px-5 ec-text-14 font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-60 cursor-pointer"
            style={{ background: "linear-gradient(135deg, var(--ec-primary), var(--ec-accent))" }}
          >
            {submitting ? "Signing in…" : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
}
