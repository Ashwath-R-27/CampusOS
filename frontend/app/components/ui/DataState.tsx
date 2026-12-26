"use client";

import { AlertTriangle, Clock3, Inbox, RefreshCw } from "lucide-react";

export function LoadingState({
  label = "Loading data...",
  rows = 3,
}: {
  label?: string;
  rows?: number;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-5 space-y-3"
    >
      <div className="flex items-center gap-2 ec-text-14 text-[var(--ec-muted)]">
        <span
          className="h-2 w-2 rounded-full bg-[var(--ec-primary)] animate-pulse"
          aria-hidden="true"
        />
        <span>{label}</span>
      </div>
      <div className="space-y-2.5">
        {Array.from({ length: rows }).map((_, i) => (
          <div
            key={i}
            className="h-10 rounded-xl bg-[var(--ec-surface-elevated)] animate-pulse"
            style={{ width: i === rows - 1 ? "72%" : "100%" }}
          />
        ))}
      </div>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  icon: Icon = Inbox,
  action,
}: {
  title: string;
  description: string;
  icon?: React.ElementType;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 sm:p-8 text-center flex flex-col items-center justify-center gap-2.5">
      <div className="h-11 w-11 rounded-2xl bg-[var(--ec-surface-elevated)] border border-[var(--ec-border)] flex items-center justify-center text-[var(--ec-muted)]">
        <Icon className="h-5 w-5" aria-hidden="true" />
      </div>
      <h3 className="ec-text-16 font-semibold text-[var(--ec-text)]">{title}</h3>
      <p className="ec-text-14 text-[var(--ec-muted)] max-w-md">{description}</p>
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}

export function NotPublishedState({
  title = "Yet to be Published",
  description = "This data is not currently available on the portal.",
  action,
}: {
  title?: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div
      className="rounded-2xl border border-[var(--ec-border)] p-6 sm:p-8 text-center flex flex-col items-center justify-center gap-2.5"
      style={{
        background:
          "linear-gradient(135deg, var(--ec-surface) 0%, var(--ec-surface) 60%, rgba(var(--ec-primary-rgb), 0.12) 100%)",
      }}
    >
      <div
        className="h-11 w-11 rounded-2xl border flex items-center justify-center text-[var(--ec-primary)]"
        style={{
          backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)",
          borderColor: "rgba(var(--ec-primary-rgb), 0.35)",
        }}
      >
        <Clock3 className="h-5 w-5" aria-hidden="true" />
      </div>
      <span
        className="inline-flex items-center gap-1.5 rounded-full border px-3 py-0.5 ec-text-12 font-semibold text-[var(--ec-primary)]"
        style={{
          backgroundColor: "rgba(var(--ec-primary-rgb), 0.1)",
          borderColor: "rgba(var(--ec-primary-rgb), 0.35)",
        }}
      >
        Yet to be Published
      </span>
      {title && title !== "Yet to be Published" && (
        <h3 className="ec-text-16 font-semibold text-[var(--ec-text)]">{title}</h3>
      )}
      {description && <p className="ec-text-14 text-[var(--ec-muted)] max-w-md">{description}</p>}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  title = "Unable to load section",
  message = "Please check your connection and try again.",
  onRetry,
}: {
  title?: string;
  message?: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="rounded-2xl border p-5 sm:p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
      style={{
        borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
        backgroundColor: "color-mix(in srgb, var(--ec-absent) 10%, transparent)",
      }}
    >
      <div className="flex items-start gap-3">
        <div
          className="h-10 w-10 rounded-xl border flex items-center justify-center text-[var(--ec-absent)] shrink-0"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 15%, transparent)",
          }}
        >
          <AlertTriangle className="h-5 w-5" aria-hidden="true" />
        </div>
        <div>
          <h3 className="ec-text-16 font-semibold text-[var(--ec-text)]">{title}</h3>
          <p className="ec-text-14 text-[var(--ec-muted)] mt-0.5">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer shrink-0"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}
