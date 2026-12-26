"use client";

import Link from "next/link";
import { AlertTriangle, RefreshCw } from "lucide-react";

export default function DashboardError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] flex items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-7 text-center space-y-5 shadow-2xl">
        <div
          className="mx-auto h-14 w-14 rounded-2xl border flex items-center justify-center text-[var(--ec-absent)]"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 40%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
          }}
        >
          <AlertTriangle className="h-7 w-7" aria-hidden="true" />
        </div>

        <div className="space-y-2">
          <h1 className="ec-text-28 font-extrabold text-[var(--ec-text)]">
            Dashboard hit a snag
          </h1>
          <p className="ec-text-14 text-[var(--ec-muted)]">
            We couldn&apos;t render this dashboard view right now. Your synced records are safely
            stored—try reloading or re-syncing.
          </p>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
          <button
            type="button"
            onClick={reset}
            className="inline-flex items-center gap-2 rounded-2xl bg-[var(--ec-primary)] px-5 py-2.5 ec-text-14 font-bold text-white hover:brightness-110 transition cursor-pointer"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            Reload Dashboard
          </button>
          <Link
            href="/sync"
            className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-5 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition"
          >
            Sync Portal
          </Link>
        </div>
      </div>
    </div>
  );
}
