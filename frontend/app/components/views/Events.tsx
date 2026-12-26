"use client";

import { useMemo, useState } from "react";
import {
  CalendarDays,
  Clock,
  ExternalLink,
  MapPin,
  Search,
  Users,
  X,
} from "lucide-react";
import { diffDays, formatFriendlyDate, getTodayDateKey } from "~/lib/date";
import { getStudentEvents } from "~/services";
import type { CampusEvent } from "~/types";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/DataState";
import { AnimatedDialog } from "@/components/ui/PopupPrimitives";
import { useAuth } from "@/context/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";

type TimeFilter = "upcoming" | "all" | "past";

function formatTime12h(hhmm: string): string {
  const [hStr, mStr] = hhmm.split(":");
  const h = Number(hStr);
  if (!Number.isFinite(h)) return hhmm;
  const period = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${mStr ?? "00"} ${period}`;
}

function formatAudienceSummary(ev: CampusEvent): string {
  if (ev.openToAll) return "Open to all";
  const parts: string[] = [];
  if (ev.departments.length > 0) parts.push(`Dept: ${ev.departments.join(", ")}`);
  if (ev.years.length > 0) parts.push(`Year ${ev.years.join(", ")}`);
  return parts.join(" · ") || "Restricted";
}

export default function EventsView() {
  const { dataVersion } = useAuth();
  const eventsReq = useAsyncData(() => getStudentEvents(), [dataVersion]);
  const todayKey = useMemo(() => getTodayDateKey(), []);

  const [filter, setFilter] = useState<TimeFilter>("upcoming");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<CampusEvent | null>(null);

  const allEvents = useMemo(() => eventsReq.data ?? [], [eventsReq.data]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return allEvents.filter((ev) => {
      const matchesTime =
        filter === "all" ||
        (filter === "upcoming" ? ev.eventDate >= todayKey : ev.eventDate < todayKey);
      const matchesQuery =
        !q ||
        ev.title.toLowerCase().includes(q) ||
        ev.description.toLowerCase().includes(q) ||
        (ev.venue ?? "").toLowerCase().includes(q);
      return matchesTime && matchesQuery;
    });
  }, [allEvents, filter, search, todayKey]);

  return (
    <div className="max-w-[1440px] mx-auto space-y-6 text-[var(--ec-text)]">
      <header className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <p className="ec-text-12 font-mono uppercase tracking-widest text-[var(--ec-muted)] mb-1">
            Campus
          </p>
          <h1 className="ec-text-36 font-extrabold text-[var(--ec-text)] flex items-center gap-2.5">
            <CalendarDays className="h-8 w-8 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
            Events
          </h1>
        </div>

        <div
          role="tablist"
          aria-label="Filter events"
          className="inline-flex rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-1 self-start sm:self-auto"
        >
          {(
            [
              { id: "upcoming", label: "Upcoming" },
              { id: "all", label: "All" },
              { id: "past", label: "Past" },
            ] as Array<{ id: TimeFilter; label: string }>
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={filter === t.id}
              onClick={() => setFilter(t.id)}
              className={`px-4 py-2 rounded-xl ec-text-14 font-semibold transition cursor-pointer ${
                filter === t.id
                  ? "bg-[var(--ec-primary)] text-white"
                  : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </header>

      <div className="relative">
        <Search className="h-4 w-4 absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--ec-muted)]" />
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search events..."
          className="w-full rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] pl-10 pr-4 py-3 ec-text-14 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none"
        />
      </div>

      {eventsReq.loading ? (
        <LoadingState label="Loading events..." rows={4} />
      ) : eventsReq.error ? (
        <ErrorState
          title="Unable to load events"
          message={eventsReq.error}
          onRetry={eventsReq.retry}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          title={filter === "upcoming" ? "No upcoming events" : "No events found"}
          description="Events published for your department and year will appear here."
          icon={CalendarDays}
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
          {filtered.map((ev) => {
            const days = diffDays(todayKey, ev.eventDate);
            const isPast = days < 0;
            return (
              <article
                key={ev.id}
                className="ec-card ec-card-hover rounded-3xl overflow-hidden flex flex-col justify-between"
              >
                <div>
                  {ev.hasPoster && ev.posterUrl && (
                    <button
                      type="button"
                      onClick={() => setSelected(ev)}
                      className="block w-full aspect-[16/9] bg-[var(--ec-surface-elevated)] overflow-hidden cursor-pointer"
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={ev.posterUrl}
                        alt={ev.title}
                        className="h-full w-full object-cover transition-transform duration-300 hover:scale-[1.02]"
                      />
                    </button>
                  )}

                  <div className="p-5 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-0.5 ec-text-12 font-mono text-[var(--ec-muted)]">
                        <Users className="h-3 w-3 text-[var(--ec-primary)]" aria-hidden="true" />
                        {formatAudienceSummary(ev)}
                      </span>
                      <span
                        className="rounded-full px-2.5 py-0.5 ec-text-12 font-mono font-bold"
                        style={{
                          color: isPast ? "var(--ec-muted)" : "var(--ec-accent)",
                          backgroundColor: isPast
                            ? "var(--ec-surface-elevated)"
                            : "rgba(var(--ec-accent-rgb), 0.14)",
                        }}
                      >
                        {isPast
                          ? "Past"
                          : days === 0
                            ? "Today"
                            : days === 1
                              ? "Tomorrow"
                              : `In ${days}d`}
                      </span>
                    </div>

                    <button
                      type="button"
                      onClick={() => setSelected(ev)}
                      className="text-left block w-full cursor-pointer"
                    >
                      <h2 className="ec-text-20 font-bold text-[var(--ec-text)] hover:text-[var(--ec-primary)] transition leading-snug">
                        {ev.title}
                      </h2>
                    </button>

                    <div className="space-y-1 ec-text-12 font-mono text-[var(--ec-muted)]">
                      <div className="flex items-center gap-1.5">
                        <Clock className="h-3.5 w-3.5 text-[var(--ec-primary)] shrink-0" />
                        <span>
                          {formatFriendlyDate(ev.eventDate)} · {formatTime12h(ev.eventTime)}
                        </span>
                      </div>
                      {ev.venue && (
                        <div className="flex items-center gap-1.5">
                          <MapPin className="h-3.5 w-3.5 text-[var(--ec-accent)] shrink-0" />
                          <span className="truncate">{ev.venue}</span>
                        </div>
                      )}
                    </div>

                    <p className="ec-text-14 text-[var(--ec-muted)] line-clamp-3 whitespace-pre-line">
                      {ev.description}
                    </p>
                  </div>
                </div>

                <div className="px-5 pb-5 pt-2 flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setSelected(ev)}
                    className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2 ec-text-12 font-semibold text-[var(--ec-text)] hover:border-[var(--ec-primary)] cursor-pointer"
                  >
                    Details
                  </button>

                  {ev.registrationUrl && ev.registrationUrl.startsWith("https://") && (
                    <a
                      href={ev.registrationUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-12 font-bold text-white hover:brightness-110 transition"
                    >
                      Register
                      <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    </a>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Event Detail Modal / Mobile Bottom Sheet */}
      <AnimatedDialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        ariaLabel={selected?.title ?? "Event details"}
        desktopVariant="modal"
        mobileSheet
        backdropClassName="bg-black/75"
        panelClassName="w-full max-w-2xl max-h-[90vh] overflow-y-auto custom-scrollbar rounded-t-3xl sm:rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] shadow-2xl"
      >
        {selected && (
          <>
            {selected.hasPoster && selected.posterUrl && (
              <div
                data-sheet-drag-zone="true"
                className="w-full max-h-[360px] bg-[var(--ec-bg)] overflow-hidden"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={selected.posterUrl}
                  alt={selected.title}
                  className="w-full max-h-[360px] object-contain"
                />
              </div>
            )}

            <div className="p-6 pb-[calc(env(safe-area-inset-bottom,0px)+24px)] sm:pb-6 space-y-4">
              <div
                data-sheet-drag-zone="true"
                className="flex items-start justify-between gap-3"
              >
                <div className="space-y-1">
                  <span className="inline-flex items-center gap-1 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-0.5 ec-text-12 font-mono text-[var(--ec-muted)]">
                    <Users className="h-3 w-3 text-[var(--ec-primary)]" />
                    {formatAudienceSummary(selected)}
                  </span>
                  <h2 className="ec-text-28 font-extrabold text-[var(--ec-text)]">
                    {selected.title}
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={() => setSelected(null)}
                  aria-label="Close"
                  className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer shrink-0"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="flex flex-wrap gap-3 ec-text-14 font-mono text-[var(--ec-muted)]">
                <span className="inline-flex items-center gap-1.5">
                  <Clock className="h-4 w-4 text-[var(--ec-primary)]" />
                  {formatFriendlyDate(selected.eventDate)} · {formatTime12h(selected.eventTime)}
                </span>
                {selected.venue && (
                  <span className="inline-flex items-center gap-1.5">
                    <MapPin className="h-4 w-4 text-[var(--ec-accent)]" />
                    {selected.venue}
                  </span>
                )}
              </div>

              <p className="ec-text-16 text-[var(--ec-text)] whitespace-pre-line leading-relaxed">
                {selected.description}
              </p>

              {selected.registrationUrl && selected.registrationUrl.startsWith("https://") && (
                <div className="pt-2">
                  <a
                    href={selected.registrationUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-2 rounded-2xl bg-[var(--ec-primary)] px-5 py-3 ec-text-14 font-bold text-white hover:brightness-110 transition"
                  >
                    Open Registration Link
                    <ExternalLink className="h-4 w-4" aria-hidden="true" />
                  </a>
                </div>
              )}
            </div>
          </>
        )}
      </AnimatedDialog>
    </div>
  );
}
