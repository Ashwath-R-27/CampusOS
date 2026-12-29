"use client";

import { useState } from "react";
import {
  Eye,
  EyeOff,
  GraduationCap,
  Home,
  Info,
  Phone,
  UserCheck,
} from "lucide-react";
import { getProfile, resolveApiUrl } from "~/services";
import SpotlightCard from "@/components/reactbits/SpotlightCard";
import { ErrorState, LoadingState, NotPublishedState } from "@/components/ui/DataState";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

function maskValue(value: string): string {
  const s = value.trim();
  if (!s) return "—";
  if (s.includes("@")) {
    const [user, domain] = s.split("@");
    return `${user.slice(0, 2)}${"•".repeat(Math.max(4, user.length - 2))}@${domain}`;
  }
  if (/^\+?\d[\d\s-]{6,}$/.test(s)) {
    return `${"•".repeat(Math.max(4, s.length - 3))}${s.slice(-3)}`;
  }
  return "•".repeat(Math.min(18, Math.max(8, Math.floor(s.length * 0.6))));
}

const GROUP_ICONS: Record<string, React.ElementType> = {
  academic: GraduationCap,
  contact: Phone,
  personal: Home,
};

export default function YourInfoView() {
  const { session, dataVersion } = useAuth();
  const profileReq = useAsyncData(() => getProfile(), [dataVersion]);

  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [revealAll, setRevealAll] = useState(false);
  const [failedPhotoKey, setFailedPhotoKey] = useState<string | null>(null);

  const toggleAll = () => {
    setRevealAll((prev) => {
      const next = !prev;
      setRevealed({});
      return next;
    });
  };

  const toggleField = (key: string) => {
    setRevealed((prev) => ({ ...prev, [key]: !(prev[key] ?? revealAll) }));
  };

  const profile = profileReq.data;
  const profileRoll = profile?.rollNumber || session?.rollNumber || "";
  const profileHasPhoto = Boolean(profile?.hasPhoto);
  const photoKey = `${profileRoll}:${dataVersion}:${profileHasPhoto ? "1" : "0"}`;
  const hasPhoto = Boolean(profileHasPhoto && failedPhotoKey !== photoKey);
  const initials = (profile?.name || session?.name || "ST")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() ?? "")
    .join("");

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      {/* Header */}
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Account · Verified Portal Identity
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <Info className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Your Info
          </h1>
        </div>

        <button
          type="button"
          onClick={toggleAll}
          className="inline-flex items-center gap-2 rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-4 py-2.5 ec-text-14 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer self-start sm:self-auto"
        >
          {revealAll ? (
            <>
              <EyeOff className="h-4 w-4 text-[var(--ec-primary)]" aria-hidden="true" />
              Mask Sensitive Fields
            </>
          ) : (
            <>
              <Eye className="h-4 w-4 text-[var(--ec-accent)]" aria-hidden="true" />
              Reveal All Sensitive Fields
            </>
          )}
        </button>
      </header>

      {profileReq.loading ? (
        <LoadingState label="Loading your profile details..." rows={4} />
      ) : profileReq.error ? (
        <ErrorState
          title="Profile unavailable"
          message={profileReq.error}
          onRetry={profileReq.retry}
        />
      ) : !profile || profileReq.status === "not_published" ? (
        <NotPublishedState
          title="Profile not yet published"
          description="Sync your portal data to view your personal details and profile photo."
        />
      ) : (
        <>
          {/* Hero Identity Card with Authenticated Photo */}
          <SpotlightCard
            className="ec-card rounded-3xl !p-6 sm:!p-7"
          >
            <div className="relative z-10 flex flex-col sm:flex-row items-center sm:items-start gap-6">
              <div
                className="h-28 w-28 sm:h-32 sm:w-32 rounded-3xl overflow-hidden border-2 border-[var(--ec-primary)]/60 shrink-0 shadow-xl flex items-center justify-center"
                style={{
                  background: `linear-gradient(135deg, var(--ec-primary), var(--ec-accent))`,
                }}
              >
                {hasPhoto ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    key={`${profile.rollNumber}-${dataVersion}`}
                    src={resolveApiUrl(`/api/student/photo?v=${dataVersion}`)}
                    alt={`${profile.name} profile photo`}
                    onError={() => setFailedPhotoKey(photoKey)}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <span className="font-heading ec-text-36 font-extrabold text-white">
                    {initials}
                  </span>
                )}
              </div>

              <div className="flex-1 text-center sm:text-left space-y-2.5 min-w-0">
                <div className="flex flex-wrap items-center justify-center sm:justify-start gap-2">
                  <span
                    className="inline-flex items-center gap-1.5 rounded-full border px-3 py-0.5 font-mono ec-text-12 font-bold text-[var(--ec-primary)]"
                    style={{
                      borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
                      backgroundColor: "rgba(var(--ec-primary-rgb), 0.14)",
                    }}
                  >
                    <UserCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    {profile.rollNumber}
                  </span>
                  <span
                    className="inline-flex items-center rounded-full border px-3 py-0.5 font-mono ec-text-12 font-bold text-[var(--ec-accent)]"
                    style={{
                      borderColor: "rgba(var(--ec-accent-rgb), 0.45)",
                      backgroundColor: "rgba(var(--ec-accent-rgb), 0.14)",
                    }}
                  >
                    Batch {profile.batch}
                  </span>
                  {profile.semesterLabel && (
                    <span className="inline-flex items-center rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-0.5 font-mono ec-text-12 text-[var(--ec-muted)]">
                      {profile.semesterLabel}
                    </span>
                  )}
                  {profile.yearOfStudy && (
                    <span className="inline-flex items-center rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-0.5 font-mono ec-text-12 text-[var(--ec-text)]">
                      Year {profile.yearOfStudy}
                    </span>
                  )}
                </div>

                <h2 className="ec-text-28 font-extrabold text-[var(--ec-text)]">{profile.name}</h2>
                <p className="ec-text-16 text-[var(--ec-muted)]">{profile.programme}</p>
              </div>
            </div>
          </SpotlightCard>

          {/* Grouped Detail Cards */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {profile.groups.map((group) => {
              const Icon = GROUP_ICONS[group.id] ?? Info;
              return (
                <section
                  key={group.id}
                  aria-labelledby={`profile-group-${group.id}`}
                  className="ec-card ec-card-hover rounded-3xl p-5 sm:p-6 space-y-4"
                >
                  <div className="flex items-center justify-between gap-2 pb-2 border-b border-[var(--ec-border)]">
                    <h3
                      id={`profile-group-${group.id}`}
                      className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2"
                    >
                      <Icon className="h-5 w-5 text-[var(--ec-primary)]" aria-hidden="true" />
                      {group.title}
                    </h3>
                    <span className="ec-text-12 font-mono text-[var(--ec-muted)]">
                      {group.fields.length} fields
                    </span>
                  </div>

                  <dl className="space-y-3">
                    {group.fields.map((field) => {
                      const fKey = `${group.id}:${field.label}`;
                      const isShown = !field.sensitive || (revealed[fKey] ?? revealAll);
                      return (
                        <div
                          key={fKey}
                          className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3 flex items-start justify-between gap-3"
                        >
                          <div className="min-w-0 space-y-0.5">
                            <dt className="ec-text-12 font-mono uppercase tracking-wider text-[var(--ec-muted)]">
                              {field.label}
                            </dt>
                            <dd
                              className={`ec-text-14 font-semibold break-words ${
                                isShown
                                  ? "text-[var(--ec-text)]"
                                  : "font-mono text-[var(--ec-muted)] tracking-wider"
                              }`}
                            >
                              {isShown ? field.value || "Not yet published" : maskValue(field.value)}
                            </dd>
                          </div>

                          {field.sensitive && field.value && (
                            <button
                              type="button"
                              onClick={() => toggleField(fKey)}
                              aria-label={
                                isShown ? `Hide ${field.label}` : `Reveal ${field.label}`
                              }
                              className="p-2 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] hover:border-[var(--ec-primary)] transition cursor-pointer shrink-0"
                            >
                              {isShown ? (
                                <EyeOff className="h-4 w-4" aria-hidden="true" />
                              ) : (
                                <Eye className="h-4 w-4" aria-hidden="true" />
                              )}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </dl>
                </section>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
