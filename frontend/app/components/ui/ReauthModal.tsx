"use client";

import { useState } from "react";
import { AlertTriangle, Eye, EyeOff, KeyRound, Lock, RefreshCcw, X } from "lucide-react";
import { ApiError, reauthStudent } from "~/services";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";

interface ReauthModalProps {
  open: boolean;
  rollNumber: string;
  reason?: "sync_needed" | "password_changed";
  defaultStoreConsent?: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

export function ReauthModal({
  open,
  rollNumber,
  reason = "sync_needed",
  defaultStoreConsent = false,
  onClose,
  onSuccess,
}: ReauthModalProps) {
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [consentOverride, setConsentOverride] = useState<boolean | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const storeConsent = consentOverride ?? defaultStoreConsent;

  const handleClose = () => {
    if (submitting) return;
    setError(null);
    setConsentOverride(null);
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return;
    setError(null);
    setSubmitting(true);
    try {
      await reauthStudent(password, storeConsent);
      setPassword("");
      setConsentOverride(null);
      onSuccess();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Could not verify credentials with the portal."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const isPasswordChanged = reason === "password_changed";

  return (
    <AnimatedDialog
      open={open}
      onClose={handleClose}
      ariaLabel={
        isPasswordChanged
          ? "Update changed portal password"
          : "Confirm portal password to sync"
      }
      desktopVariant="modal"
      zIndexClass="z-[55]"
      backdropClassName="bg-black/70"
      closeOnOutsideClick={!submitting}
      panelClassName="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 space-y-4 shadow-2xl"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
            {isPasswordChanged ? (
              <KeyRound className="h-5 w-5 text-[var(--ec-exemption)]" aria-hidden="true" />
            ) : (
              <RefreshCcw className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
            )}
            {isPasswordChanged ? "Portal Password Changed" : "Confirm Portal Password"}
          </h2>
          <p className="ec-text-14 text-[var(--ec-muted)] mt-1">
            {isPasswordChanged ? (
              <>
                Your PSG Tech portal password for{" "}
                <span className="font-mono text-[var(--ec-text)]">{rollNumber}</span> appears to
                have changed. CampusOS cleared the old saved password and did not retry it. Enter
                your new password to sync.
              </>
            ) : (
              <>
                Enter your PSG Tech password for{" "}
                <span className="font-mono text-[var(--ec-text)]">{rollNumber}</span> to run this
                sync. Your saved data remains available either way.
              </>
            )}
          </p>
        </div>
        <button
          type="button"
          onClick={handleClose}
          aria-label="Close"
          className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border p-3 ec-text-14 flex items-start gap-2 text-[var(--ec-absent)]"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
          }}
        >
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="relative">
          <Lock className="h-4 w-4 text-[var(--ec-muted)] absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type={show ? "text" : "password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder={isPasswordChanged ? "New portal password" : "Portal password"}
            autoFocus
            required
            className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] pl-10 pr-12 py-3 ec-text-16 text-[var(--ec-text)] focus:border-[var(--ec-primary)] focus:outline-none"
          />
          <button
            type="button"
            onClick={() => setShow((v) => !v)}
            aria-label={show ? "Hide password" : "Show password"}
            className="absolute right-3 top-1/2 -translate-y-1/2 p-1.5 text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
          >
            {show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
          </button>
        </div>

        <label className="flex items-start gap-2.5 cursor-pointer rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/70 p-3 ec-text-12">
          <input
            type="checkbox"
            checked={storeConsent}
            onChange={(e) => setConsentOverride(e.target.checked)}
            className="mt-0.5 h-4 w-4 rounded accent-[var(--ec-accent)] shrink-0"
          />
          <span className="text-[var(--ec-muted)] leading-relaxed">
            Save this password encrypted on the server for future background &amp; one-click
            re-syncs. Logout permanently deletes it.
          </span>
        </label>

        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={handleClose}
            className="rounded-xl border border-[var(--ec-border)] px-4 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="rounded-xl bg-[var(--ec-primary)] px-5 py-2 ec-text-14 font-bold text-white hover:brightness-110 disabled:opacity-60 cursor-pointer"
          >
            {submitting ? "Verifying…" : isPasswordChanged ? "Save & Sync" : "Sync Now"}
          </button>
        </div>
      </form>
    </AnimatedDialog>
  );
}
