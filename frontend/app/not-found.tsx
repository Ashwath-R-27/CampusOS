import Link from "next/link";
import { Compass, Home } from "lucide-react";

export default function NotFoundPage() {
  return (
    <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] flex items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-7 text-center space-y-5 shadow-2xl">
        <div
          className="mx-auto h-14 w-14 rounded-2xl border flex items-center justify-center text-[var(--ec-primary)]"
          style={{
            borderColor: "rgba(var(--ec-primary-rgb), 0.4)",
            backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)",
          }}
        >
          <Compass className="h-7 w-7" aria-hidden="true" />
        </div>

        <div className="space-y-2">
          <p className="font-mono ec-text-12 uppercase tracking-widest text-[var(--ec-primary)]">
            404 · Not Found
          </p>
          <h1 className="ec-text-28 font-extrabold text-[var(--ec-text)]">Page not found</h1>
          <p className="ec-text-14 text-[var(--ec-muted)]">
            The page you&apos;re looking for doesn&apos;t exist or may have moved.
          </p>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
          <Link
            href="/dashboard"
            className="inline-flex items-center gap-2 rounded-2xl bg-[var(--ec-primary)] px-5 py-2.5 ec-text-14 font-bold text-white hover:brightness-110 transition"
          >
            <Home className="h-4 w-4" aria-hidden="true" />
            Go to Dashboard
          </Link>
          <Link
            href="/"
            className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-5 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition"
          >
            Sign In
          </Link>
        </div>
      </div>
    </div>
  );
}
