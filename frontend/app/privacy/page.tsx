import Link from "next/link";
import { ArrowLeft, Database, KeyRound, Lock, ShieldCheck, Trash2 } from "lucide-react";

export const metadata = {
  title: "Privacy Policy · CampusOS",
  description: "How CampusOS handles your PSG Tech student portal data, privacy, and account deletion.",
};

export default function PrivacyPolicyPage() {
  return (
    <div className="min-h-screen bg-[var(--ec-bg)] text-[var(--ec-text)] px-4 py-10 sm:py-14">
      <div className="max-w-3xl mx-auto space-y-8">
        <div className="flex items-center justify-between gap-4">
          <Link
            href="/"
            className="inline-flex items-center gap-2 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3.5 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            Back to CampusOS
          </Link>
          <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
            Policy Version: 2026-12-26
          </span>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1 ec-text-12 font-mono text-[var(--ec-primary)]">
            <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            Student Data &amp; Privacy
          </div>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)]">
            CampusOS Privacy Policy
          </h1>
          <p className="ec-text-16 text-[var(--ec-muted)] leading-relaxed">
            CampusOS is an unofficial, read-only student dashboard for PSG College of Technology.
            This policy explains exactly what data we access, how it is protected, and how you can
            export or permanently delete it at any time.
          </p>
        </header>

        <div className="space-y-5">
          <section className="ec-card rounded-3xl p-6 space-y-2.5">
            <h2 className="ec-text-20 font-bold flex items-center gap-2">
              <Database className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
              1. Read-Only Portal Access &amp; Cached Academic Data
            </h2>
            <p className="ec-text-14 text-[var(--ec-muted)] leading-relaxed">
              When you sign in and sync, CampusOS performs strictly read-only requests to{" "}
              <span className="font-mono text-[var(--ec-text)]">ecampus.psgtech.ac.in</span> and{" "}
              <span className="font-mono text-[var(--ec-text)]">academicschedule.psgtech.ac.in</span>{" "}
              to cache your profile, profile photo, attendance summary, weekly timetable, enrolled
              courses, internal marks, exam schedule, hall seating, and published semester grades in
              our PostgreSQL database. Caching lets you view your dashboard quickly and even when
              the official college portal is temporarily down.
            </p>
            <p className="ec-text-14 text-[var(--ec-muted)] leading-relaxed">
              CampusOS never modifies your official college portal records, never bypasses CAPTCHAs
              or portal rate limits, and never retries a wrong password automatically.
            </p>
          </section>

          <section className="ec-card rounded-3xl p-6 space-y-2.5">
            <h2 className="ec-text-20 font-bold flex items-center gap-2">
              <KeyRound className="h-5 w-5 text-[var(--ec-accent)]" aria-hidden="true" />
              2. Passwords, Portal Sessions &amp; Encryption
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 ec-text-14 text-[var(--ec-muted)] leading-relaxed">
              <li>
                <strong className="text-[var(--ec-text)]">Default (No Password Stored):</strong>{" "}
                Your password is used once to authenticate against the college portal, then
                immediately discarded. Your isolated portal cookies are stored encrypted in
                PostgreSQL with a short expiry so you don&apos;t have to re-login repeatedly during
                a session.
              </li>
              <li>
                <strong className="text-[var(--ec-text)]">Optional Re-Sync Storage:</strong> Only
                if you explicitly check the optional encrypted re-sync box during login or re-auth,
                your password is encrypted on the server using Fernet (AES + HMAC) with an
                environment-only key so CampusOS can refresh stale data in the background and
                re-sync without asking. It is never stored in browser localStorage, never written to
                logs, automatically wiped if your college portal password changes (without retrying),
                and permanently deleted when you click Logout, Log out of all devices, or Delete My
                Account.
              </li>
              <li>
                <strong className="text-[var(--ec-text)]">Persistent Rolling Cookies:</strong> We
                use a strictly necessary rolling <span className="font-mono">HttpOnly</span>,{" "}
                <span className="font-mono">Secure</span> session cookie backed by PostgreSQL
                (up to the browser maximum of 400 days) so deployments and restarts do not sign you
                out, plus a same-site CSRF protection cookie. An expired college portal session
                never logs you out of CampusOS. We do not use advertising or third-party tracking
                cookies.
              </li>
            </ul>
          </section>

          <section className="ec-card rounded-3xl p-6 space-y-2.5">
            <h2 className="ec-text-20 font-bold flex items-center gap-2">
              <Lock className="h-5 w-5 text-[var(--ec-present)]" aria-hidden="true" />
              3. Isolation, Zero-PII Logs &amp; Optional AI Wait-Screen Content
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 ec-text-14 text-[var(--ec-muted)] leading-relaxed">
              <li>
                Every student&apos;s portal cookies, cache entries, database snapshots, and
                simulations are strictly isolated by authenticated roll number.
              </li>
              <li>
                Application logs and optional error reports scrub roll numbers, passwords, cookies,
                emails, and phone numbers.
              </li>
              <li>
                If wait-screen quiz generation is enabled on the server,{" "}
                <strong className="text-[var(--ec-text)]">only your department name</strong> (for
                example, &ldquo;Computer Science and Engineering&rdquo;) is ever sent to generate
                reusable study tips and quizzes—never your name, roll number, marks, or credentials.
              </li>
            </ul>
          </section>

          <section className="ec-card rounded-3xl p-6 space-y-2.5">
            <h2 className="ec-text-20 font-bold flex items-center gap-2">
              <Trash2 className="h-5 w-5 text-[var(--ec-absent)]" aria-hidden="true" />
              4. Your Control: Export &amp; Delete My Account
            </h2>
            <p className="ec-text-14 text-[var(--ec-muted)] leading-relaxed">
              From <strong className="text-[var(--ec-text)]">Settings → Your Data &amp; Privacy</strong>,
              you can download a complete JSON export of everything CampusOS stores for your roll
              number, <strong className="text-[var(--ec-text)]">Log out of all devices</strong> to
              revoke every active session and delete all stored encrypted passwords, or permanently{" "}
              <strong className="text-[var(--ec-text)]">Delete My Account</strong> and all
              associated snapshots, history, simulations, sessions, encrypted portal cookies, and
              encrypted credentials in one click. Deleting your CampusOS account never affects your
              official PSG Tech college records.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
