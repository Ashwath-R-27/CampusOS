"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { motion } from "motion/react";
import {
  AlertTriangle,
  ArrowRight,
  Clock3,
  Eye,
  EyeOff,
  GraduationCap,
  KeyRound,
  Lock,
  ShieldCheck,
  Sparkles,
  User,
} from "lucide-react";
import { ApiError, getPublicConfig, loginDemo, loginStudent } from "~/services";
import { getLoginErrorPresentation } from "~/lib/login-errors";
import { LoginInteractiveBackground } from "@/components/ui/LoginInteractiveBackground";
import ClickSpark from "@/components/reactbits/ClickSpark";
import SplitText from "@/components/reactbits/SplitText";
import SpotlightCard from "@/components/reactbits/SpotlightCard";
import { useAuth } from "@/context/AuthContext";
import { usePreferences } from "@/context/PreferencesContext";

const LAST_ROLL_STORAGE_KEY = "campusos_last_roll_number_v3";
const LEGACY_ROLL_STORAGE_KEY = "ecampus_last_roll_number_v2";
const DEFAULT_PRIVACY_VERSION = "2026-12-26";

function previewRollMeta(roll: string): { batch: string; dept: string } | null {
  const m = /^(\d{2})([A-Z]+)\d*$/.exec(roll.trim().toUpperCase());
  if (!m) return null;
  const start = 2000 + Number(m[1]);
  const batch = `${start}–${start + 4}`;
  const seeded: Record<string, string> = {
    Z: "Computer Science and Engineering",
    L: "Electronics and Communication Engineering",
  };
  const dept = seeded[m[2]] ?? "Loaded from portal profile";
  return { batch, dept };
}

const emptySubscribe = () => () => {};

function getSavedRollSnapshot(): string {
  if (typeof window === "undefined") return "";
  try {
    return (
      window.localStorage.getItem(LAST_ROLL_STORAGE_KEY) ||
      window.localStorage.getItem(LEGACY_ROLL_STORAGE_KEY) ||
      ""
    );
  } catch {
    return "";
  }
}

export default function LoginPage() {
  const router = useRouter();
  const { session, loading: authLoading, refreshSession } = useAuth();
  const { tokens, effectiveAnimation } = usePreferences();

  const savedRoll = useSyncExternalStore(emptySubscribe, getSavedRollSnapshot, () => "");
  const [rollOverride, setRollOverride] = useState<string | null>(null);
  const rollNumber = rollOverride ?? savedRoll;
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(true);
  const [storeConsent, setStoreConsent] = useState(false);
  const [privacyAccepted, setPrivacyAccepted] = useState(false);
  const [privacyVersion, setPrivacyVersion] = useState(DEFAULT_PRIVACY_VERSION);
  const [demoMode, setDemoMode] = useState(false);
  const [demoSubmitting, setDemoSubmitting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [waitSeconds, setWaitSeconds] = useState(0);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);

  useEffect(() => {
    if (!authLoading && session?.authenticated) {
      router.replace(session.hasSyncedData ? "/dashboard" : "/sync");
    }
  }, [authLoading, session, router]);

  // Load privacy version, CSRF cookie, and any active portal pause status
  useEffect(() => {
    let cancelled = false;
    getPublicConfig()
      .then((cfg) => {
        if (cancelled) return;
        if (cfg.privacyPolicyVersion) setPrivacyVersion(cfg.privacyPolicyVersion);
        setDemoMode(Boolean(cfg.demoMode));
        if (cfg.portalThrottledForSeconds > 0) {
          setWaitSeconds(cfg.portalThrottledForSeconds);
          setError({
            code: "portal_throttled",
            message:
              cfg.portalThrottleReason ||
              `The college portal is busy right now. Paused automatically — please wait ${cfg.portalThrottledForSeconds}s.`,
          });
        }
      })
      .catch(() => {
        // Non-fatal; defaults apply
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const isWaiting = waitSeconds > 0;

  // Live countdown ticker when rate-limited or portal-throttled
  useEffect(() => {
    if (!isWaiting) return;
    const id = window.setInterval(() => {
      setWaitSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [isWaiting]);

  const rollMeta = useMemo(() => previewRollMeta(rollNumber), [rollNumber]);
  const errorInfo = useMemo(
    () => (error ? getLoginErrorPresentation(error.code, error.message) : null),
    [error]
  );

  const finishAuthenticatedLogin = async (cleanedRoll: string) => {
    try {
      if (rememberMe) {
        window.localStorage.setItem(LAST_ROLL_STORAGE_KEY, cleanedRoll);
      } else {
        window.localStorage.removeItem(LAST_ROLL_STORAGE_KEY);
      }
    } catch {
      // Ignore storage errors
    }
    setPassword("");
    await refreshSession();
    router.push("/sync");
  };

  const handleTryDemo = async () => {
    setError(null);
    setDemoSubmitting(true);
    try {
      await loginDemo();
      await refreshSession();
      router.push("/dashboard");
    } catch (err) {
      setDemoSubmitting(false);
      if (err instanceof ApiError) {
        setError({ code: err.code, message: err.message });
      } else {
        setError({
          code: "network",
          message: "Could not start Demo Mode right now. Please try again.",
        });
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const cleanedRoll = rollNumber.trim().toUpperCase();
    if (!cleanedRoll || !password) {
      setError({ code: "validation", message: "Please enter both your roll number and password." });
      return;
    }
    if (!privacyAccepted) {
      setError({
        code: "consent_required",
        message: "Please review and accept the Privacy Policy before signing in.",
      });
      return;
    }

    setSubmitting(true);
    try {
      await loginStudent({
        rollNumber: cleanedRoll,
        password,
        rememberMe,
        storeCredentialForResync: rememberMe && storeConsent,
        acceptedPrivacyVersion: privacyVersion,
      });

      await finishAuthenticatedLogin(cleanedRoll);
      setSubmitting(false);
    } catch (err) {
      setSubmitting(false);
      if (err instanceof ApiError) {
        if (err.retryAfter && err.retryAfter > 0) {
          setWaitSeconds(err.retryAfter);
        }
        setError({ code: err.code, message: err.message });
      } else {
        setError({
          code: "network",
          message: "Could not reach CampusOS right now. Please check your connection and try again.",
        });
      }
    }
  };

  return (
    <ClickSpark
      sparkColor={[tokens.primary, tokens.accent]}
      sparkSize={10}
      sparkRadius={18}
      sparkCount={7}
      disabled={effectiveAnimation !== "full"}
    >
      <div className="relative min-h-screen w-full bg-[var(--ec-bg)] text-[var(--ec-text)] flex items-center justify-center px-4 py-10 overflow-hidden">
        <LoginInteractiveBackground />

        {/* Subtle geometric mesh grid */}
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-0 z-0 opacity-[0.06]"
          style={{
            backgroundImage:
              "linear-gradient(to right, var(--ec-border) 1px, transparent 1px), linear-gradient(to bottom, var(--ec-border) 1px, transparent 1px)",
            backgroundSize: "48px 48px",
          }}
        />

        <div className="relative z-10 w-full max-w-5xl grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
          {/* Left Hero Column */}
          <motion.section
            initial={effectiveAnimation === "off" ? false : { opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
            className="lg:col-span-6 space-y-4"
          >
            <div className="inline-flex items-center gap-2 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface)]/90 px-3.5 py-1.5 ec-text-12 font-mono text-[var(--ec-muted)]">
              <GraduationCap className="h-4 w-4 text-[var(--ec-primary)]" aria-hidden="true" />
              PSG College of Technology
            </div>

            <div>
              {effectiveAnimation === "full" ? (
                <SplitText
                  text="CampusOS"
                  tag="h1"
                  splitType="words"
                  delay={60}
                  duration={0.65}
                  trigger="load"
                  className="ec-text-36 sm:text-[48px] font-extrabold leading-tight text-[var(--ec-text)]"
                />
              ) : (
                <h1 className="ec-text-36 sm:text-[48px] font-extrabold leading-tight text-[var(--ec-text)]">
                  CampusOS
                </h1>
              )}
            </div>
          </motion.section>

          {/* Right Login Card */}
          <motion.div
            initial={effectiveAnimation === "off" ? false : { opacity: 0, y: 24, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ duration: 0.55, delay: 0.08 }}
            className="lg:col-span-6"
          >
            <SpotlightCard className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)]/95 backdrop-blur-xl !p-6 sm:!p-8 shadow-2xl">
              <div className="relative z-10 space-y-6">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="ec-text-28 font-extrabold text-[var(--ec-text)]">Student Sign In</h2>
                  <div
                    className="h-12 w-12 rounded-2xl flex items-center justify-center font-heading font-extrabold text-white shadow-lg shrink-0"
                    style={{
                      background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
                    }}
                  >
                    CO
                  </div>
                </div>

                {errorInfo && (
                  <div
                    role="alert"
                    className="rounded-2xl border p-3.5 flex items-start gap-2.5 ec-text-14"
                    style={{
                      borderColor:
                        errorInfo.tone === "warning"
                          ? "color-mix(in srgb, var(--ec-exemption) 45%, transparent)"
                          : "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
                      backgroundColor:
                        errorInfo.tone === "warning"
                          ? "color-mix(in srgb, var(--ec-exemption) 11%, transparent)"
                          : "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
                    }}
                  >
                    {waitSeconds > 0 || error?.code === "portal_slow" || error?.code === "portal_timeout" ? (
                      <Clock3
                        className="h-5 w-5 text-[var(--ec-exemption)] shrink-0 mt-0.5"
                        aria-hidden="true"
                      />
                    ) : (
                      <AlertTriangle
                        className={`h-5 w-5 shrink-0 mt-0.5 ${
                          errorInfo.tone === "warning"
                            ? "text-[var(--ec-exemption)]"
                            : "text-[var(--ec-absent)]"
                        }`}
                        aria-hidden="true"
                      />
                    )}
                    <div className="space-y-1">
                      <p className="font-bold text-[var(--ec-text)]">{errorInfo.title}</p>
                      <p className="ec-text-12 text-[var(--ec-text)]/90">{errorInfo.message}</p>
                      {waitSeconds > 0 && (
                        <p className="ec-text-12 font-mono text-[var(--ec-exemption)]">
                          Wait time remaining: {waitSeconds}s
                        </p>
                      )}
                      {errorInfo.hint && (
                        <p className="ec-text-12 text-[var(--ec-muted)]">{errorInfo.hint}</p>
                      )}
                    </div>
                  </div>
                )}

                <form onSubmit={handleSubmit} className="space-y-4">
                  {/* Roll Number */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="login-roll"
                      className="block ec-text-14 font-semibold text-[var(--ec-text)]"
                    >
                      Roll Number
                    </label>
                    <div className="relative">
                      <User
                        className="h-4 w-4 text-[var(--ec-muted)] absolute left-3.5 top-1/2 -translate-y-1/2"
                        aria-hidden="true"
                      />
                      <input
                        id="login-roll"
                        name="rollNumber"
                        type="text"
                        autoComplete="username"
                        value={rollNumber}
                        onChange={(e) =>
                          setRollOverride(e.target.value.toUpperCase().replace(/\s+/g, ""))
                        }
                        placeholder="e.g. 25Z000"
                        maxLength={14}
                        required
                        className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] pl-10 pr-4 py-3 font-mono ec-text-16 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none transition"
                      />
                    </div>
                    {rollMeta && (
                      <div className="flex flex-wrap items-center gap-2 pt-0.5 ec-text-12">
                        <span
                          className="rounded-full border px-2.5 py-0.5 font-mono font-semibold text-[var(--ec-primary)]"
                          style={{
                            borderColor: "rgba(var(--ec-primary-rgb), 0.4)",
                            backgroundColor: "rgba(var(--ec-primary-rgb), 0.12)",
                          }}
                        >
                          Batch {rollMeta.batch}
                        </span>
                        <span className="text-[var(--ec-muted)]">{rollMeta.dept}</span>
                      </div>
                    )}
                  </div>

                  {/* Password */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="login-password"
                      className="block ec-text-14 font-semibold text-[var(--ec-text)]"
                    >
                      Portal Password
                    </label>
                    <div className="relative">
                      <Lock
                        className="h-4 w-4 text-[var(--ec-muted)] absolute left-3.5 top-1/2 -translate-y-1/2"
                        aria-hidden="true"
                      />
                      <input
                        id="login-password"
                        name="password"
                        type={showPassword ? "text" : "password"}
                        autoComplete="current-password"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Enter your Studzone password"
                        required
                        className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] pl-10 pr-12 py-3 ec-text-16 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none transition"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((v) => !v)}
                        aria-label={showPassword ? "Hide password" : "Show password"}
                        className="absolute right-3 top-1/2 -translate-y-1/2 p-1.5 rounded-lg text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
                      >
                        {showPassword ? (
                          <EyeOff className="h-4 w-4" aria-hidden="true" />
                        ) : (
                          <Eye className="h-4 w-4" aria-hidden="true" />
                        )}
                      </button>
                    </div>
                  </div>

                  {/* Remember Me, Optional Encrypted Re-Sync & Required Privacy Consent */}
                  <div className="space-y-2.5 pt-1">
                    <label className="flex items-start gap-2.5 cursor-pointer ec-text-14">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        onChange={(e) => {
                          setRememberMe(e.target.checked);
                          if (!e.target.checked) setStoreConsent(false);
                        }}
                        className="mt-1 h-4 w-4 rounded accent-[var(--ec-primary)]"
                      />
                      <span className="text-[var(--ec-text)]">
                        Remember me{" "}
                        <span className="text-[var(--ec-muted)] ec-text-12">
                          (persistent HttpOnly session cookie for 30 days)
                        </span>
                      </span>
                    </label>

                    {rememberMe && (
                      <label className="flex items-start gap-2.5 cursor-pointer rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/70 p-3 ec-text-12">
                        <input
                          type="checkbox"
                          checked={storeConsent}
                          onChange={(e) => setStoreConsent(e.target.checked)}
                          className="mt-0.5 h-4 w-4 rounded accent-[var(--ec-accent)] shrink-0"
                        />
                        <span className="text-[var(--ec-muted)] leading-relaxed">
                          <strong className="text-[var(--ec-text)] inline-flex items-center gap-1">
                            <KeyRound className="h-3.5 w-3.5 text-[var(--ec-accent)]" />
                            Optional one-click re-sync consent:
                          </strong>{" "}
                          Keep my password encrypted on the server (never in browser storage) so I
                          can sync later without retyping. Logout permanently deletes it.
                        </span>
                      </label>
                    )}

                    <label className="flex items-start gap-2.5 cursor-pointer rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/50 p-3 ec-text-12">
                      <input
                        id="privacy-consent"
                        type="checkbox"
                        checked={privacyAccepted}
                        onChange={(e) => setPrivacyAccepted(e.target.checked)}
                        required
                        className="mt-0.5 h-4 w-4 rounded accent-[var(--ec-primary)] shrink-0"
                      />
                      <span className="text-[var(--ec-muted)] leading-relaxed">
                        <strong className="text-[var(--ec-text)] inline-flex items-center gap-1">
                          <ShieldCheck className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
                          Privacy Consent:
                        </strong>{" "}
                        I consent to read-only caching of my PSG Tech academic data as described in
                        the{" "}
                        <Link
                          href="/privacy"
                          className="text-[var(--ec-primary)] font-semibold hover:underline"
                        >
                          Privacy Policy
                        </Link>
                        . I can export or delete my account at any time.
                      </span>
                    </label>
                  </div>

                  <button
                    type="submit"
                    disabled={submitting || demoSubmitting || waitSeconds > 0}
                    className="w-full rounded-2xl py-3.5 px-5 ec-text-16 font-bold text-white shadow-lg flex items-center justify-center gap-2 transition hover:brightness-110 active:scale-[0.99] disabled:opacity-60 cursor-pointer"
                    style={{
                      background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
                    }}
                  >
                    {submitting ? (
                      <>
                        <span className="h-4 w-4 rounded-full border-2 border-white/40 border-t-white animate-spin" />
                        Signing in…
                      </>
                    ) : waitSeconds > 0 ? (
                      <>Please wait {waitSeconds}s…</>
                    ) : (
                      <>
                        Sign In &amp; Sync Portal
                        <ArrowRight className="h-5 w-5" aria-hidden="true" />
                      </>
                    )}
                  </button>
                </form>

                {demoMode && (
                  <div className="space-y-3 pt-1">
                    <div className="relative flex items-center justify-center">
                      <div className="w-full border-t border-[var(--ec-border)]" />
                      <span className="bg-[var(--ec-surface)] px-3 ec-text-12 font-mono text-[var(--ec-muted)] shrink-0">
                        or preview without portal login
                      </span>
                      <div className="w-full border-t border-[var(--ec-border)]" />
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleTryDemo()}
                      disabled={submitting || demoSubmitting}
                      className="w-full rounded-2xl border border-[var(--ec-exemption)]/55 bg-[var(--ec-exemption)]/12 py-3 px-5 ec-text-14 font-bold text-[var(--ec-text)] flex items-center justify-center gap-2 transition hover:bg-[var(--ec-exemption)]/20 active:scale-[0.99] disabled:opacity-60 cursor-pointer"
                    >
                      {demoSubmitting ? (
                        <>
                          <span className="h-4 w-4 rounded-full border-2 border-[var(--ec-exemption)]/40 border-t-[var(--ec-exemption)] animate-spin" />
                          Loading Demo…
                        </>
                      ) : (
                        <>
                          <Sparkles className="h-4 w-4 text-[var(--ec-exemption)]" aria-hidden="true" />
                          Try Demo
                        </>
                      )}
                    </button>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1 ec-text-12 text-[var(--ec-muted)] text-center">
                  <span>
                    Read-only connection to <span className="font-mono">ecampus.psgtech.ac.in</span>
                  </span>
                  <span aria-hidden="true">·</span>
                  <Link href="/privacy" className="text-[var(--ec-primary)] hover:underline">
                    Privacy Policy
                  </Link>
                </div>
              </div>
            </SpotlightCard>
          </motion.div>
        </div>
      </div>
    </ClickSpark>
  );
}
