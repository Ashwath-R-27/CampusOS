"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarDays,
  Clock,
  Edit3,
  ExternalLink,
  Eye,
  Image as ImageIcon,
  MapPin,
  Plus,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { formatFriendlyDate, getTodayDateKey } from "~/lib/date";
import {
  ApiError,
  adminCreateEvent,
  adminDeleteEvent,
  adminListDepartments,
  adminListEvents,
  adminUpdateEvent,
} from "~/services";
import type { CampusEvent, DepartmentRecord } from "~/types";
import { AnimatedDialog, ConfirmDialog } from "@/components/ui/PopupPrimitives";

const YEARS = [1, 2, 3, 4] as const;

interface EventDraft {
  id: number | null;
  title: string;
  description: string;
  eventDate: string;
  eventTime: string;
  venue: string;
  registrationUrl: string;
  openToAll: boolean;
  departments: string[];
  years: number[];
  existingPosterUrl: string | null;
  removePoster: boolean;
  posterFile: File | null;
  localPosterPreview: string | null;
}

const EMPTY_DRAFT: EventDraft = {
  id: null,
  title: "",
  description: "",
  eventDate: "",
  eventTime: "10:00",
  venue: "",
  registrationUrl: "",
  openToAll: true,
  departments: [],
  years: [],
  existingPosterUrl: null,
  removePoster: false,
  posterFile: null,
  localPosterPreview: null,
};

function formatAudience(openToAll: boolean, departments: string[], years: number[]): string {
  if (openToAll) return "Open to all";
  const parts: string[] = [];
  if (departments.length > 0) parts.push(`Dept: ${departments.join(", ")}`);
  if (years.length > 0) parts.push(`Year ${years.join(", ")}`);
  return parts.join(" · ") || "No audience selected";
}

export function AdminEventsManager() {
  const [events, setEvents] = useState<CampusEvent[]>([]);
  const [departments, setDepartments] = useState<DepartmentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [editorOpen, setEditorOpen] = useState(false);
  const [draft, setDraft] = useState<EventDraft>(EMPTY_DRAFT);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CampusEvent | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [previewEvent, setPreviewEvent] = useState<{
    title: string;
    description: string;
    eventDate: string;
    eventTime: string;
    venue: string | null;
    registrationUrl: string | null;
    posterSrc: string | null;
    openToAll: boolean;
    departments: string[];
    years: number[];
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([adminListEvents(), adminListDepartments()])
      .then(([evList, deptList]) => {
        if (cancelled) return;
        setEvents(evList);
        setDepartments(deptList);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Failed to load events.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadTick]);

  const reloadData = () => setReloadTick((t) => t + 1);

  useEffect(() => {
    return () => {
      if (draft.localPosterPreview) URL.revokeObjectURL(draft.localPosterPreview);
    };
  }, [draft.localPosterPreview]);

  const openCreate = () => {
    setFormError(null);
    setDraft({ ...EMPTY_DRAFT });
    setEditorOpen(true);
  };

  const openEdit = (ev: CampusEvent) => {
    setFormError(null);
    setDraft({
      id: ev.id,
      title: ev.title,
      description: ev.description,
      eventDate: ev.eventDate,
      eventTime: ev.eventTime,
      venue: ev.venue ?? "",
      registrationUrl: ev.registrationUrl ?? "",
      openToAll: ev.openToAll,
      departments: [...ev.departments],
      years: [...ev.years],
      existingPosterUrl: ev.posterUrl,
      removePoster: false,
      posterFile: null,
      localPosterPreview: null,
    });
    setEditorOpen(true);
  };

  const toggleDept = (code: string) => {
    setDraft((prev) => ({
      ...prev,
      departments: prev.departments.includes(code)
        ? prev.departments.filter((c) => c !== code)
        : [...prev.departments, code],
    }));
  };

  const toggleYear = (yr: number) => {
    setDraft((prev) => ({
      ...prev,
      years: prev.years.includes(yr)
        ? prev.years.filter((y) => y !== yr)
        : [...prev.years, yr].sort(),
    }));
  };

  const handleFileChange = (file: File | null) => {
    if (draft.localPosterPreview) URL.revokeObjectURL(draft.localPosterPreview);
    if (!file) {
      setDraft((prev) => ({ ...prev, posterFile: null, localPosterPreview: null }));
      return;
    }
    const url = URL.createObjectURL(file);
    setDraft((prev) => ({
      ...prev,
      posterFile: file,
      localPosterPreview: url,
      removePoster: false,
    }));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (draft.registrationUrl.trim() && !draft.registrationUrl.trim().startsWith("https://")) {
      setFormError("Registration link must start with https://");
      return;
    }
    if (!draft.openToAll && draft.departments.length === 0 && draft.years.length === 0) {
      setFormError("Select Open to all, or at least one department or year.");
      return;
    }

    const fd = new FormData();
    fd.append("title", draft.title.trim());
    fd.append("description", draft.description.trim());
    fd.append("eventDate", draft.eventDate);
    fd.append("eventTime", draft.eventTime);
    fd.append("venue", draft.venue.trim());
    fd.append("registrationUrl", draft.registrationUrl.trim());
    fd.append("openToAll", draft.openToAll ? "true" : "false");
    fd.append("departments", JSON.stringify(draft.openToAll ? [] : draft.departments));
    fd.append("years", JSON.stringify(draft.openToAll ? [] : draft.years));
    if (draft.id !== null) {
      fd.append("removePoster", draft.removePoster ? "true" : "false");
    }
    if (draft.posterFile) {
      fd.append("poster", draft.posterFile);
    }

    setSaving(true);
    try {
      if (draft.id === null) {
        await adminCreateEvent(fd);
      } else {
        await adminUpdateEvent(draft.id, fd);
      }
      setEditorOpen(false);
      reloadData();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to save event.");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = (ev: CampusEvent) => {
    setDeleteTarget(ev);
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await adminDeleteEvent(deleteTarget.id);
      setDeleteTarget(null);
      reloadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete event.");
      setDeleteTarget(null);
    } finally {
      setDeleting(false);
    }
  };

  const openDraftPreview = () => {
    setPreviewEvent({
      title: draft.title.trim() || "Untitled Event",
      description: draft.description.trim() || "No description yet.",
      eventDate: draft.eventDate || getTodayDateKey(),
      eventTime: draft.eventTime || "10:00",
      venue: draft.venue.trim() || null,
      registrationUrl: draft.registrationUrl.trim() || null,
      posterSrc: draft.localPosterPreview ?? (!draft.removePoster ? draft.existingPosterUrl : null),
      openToAll: draft.openToAll,
      departments: draft.openToAll ? [] : draft.departments,
      years: draft.openToAll ? [] : draft.years,
    });
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
          <CalendarDays className="h-5 w-5 text-[var(--ec-primary)]" />
          Events ({events.length})
        </h2>
        <button
          type="button"
          onClick={openCreate}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white hover:brightness-110 cursor-pointer"
        >
          <Plus className="h-4 w-4" />
          New Event
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-2xl border p-3.5 flex items-center gap-2 ec-text-14 text-[var(--ec-absent)]"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
          }}
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Create / Edit Form */}
      {editorOpen && (
        <form
          onSubmit={handleSave}
          className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-5 sm:p-6 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="ec-text-20 font-bold">
              {draft.id === null ? "Create Event" : "Edit Event"}
            </h3>
            <button
              type="button"
              onClick={() => setEditorOpen(false)}
              aria-label="Close editor"
              className="p-2 rounded-xl border border-[var(--ec-border)] text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {formError && (
            <div
              role="alert"
              className="rounded-xl border p-3 ec-text-14 text-[var(--ec-absent)] flex items-center gap-2"
              style={{
                borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
                backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
              }}
            >
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{formError}</span>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="space-y-1.5 ec-text-14 md:col-span-2">
              <span className="font-semibold">Title</span>
              <input
                type="text"
                required
                minLength={2}
                maxLength={160}
                value={draft.title}
                onChange={(e) => setDraft({ ...draft, title: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
              />
            </label>

            <label className="space-y-1.5 ec-text-14 md:col-span-2">
              <span className="font-semibold">Description</span>
              <textarea
                required
                rows={4}
                maxLength={4000}
                value={draft.description}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold">Date</span>
              <input
                type="date"
                required
                value={draft.eventDate}
                onChange={(e) => setDraft({ ...draft, eventDate: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-14"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold">Time</span>
              <input
                type="time"
                required
                value={draft.eventTime}
                onChange={(e) => setDraft({ ...draft, eventTime: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-14"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold">Venue (optional)</span>
              <input
                type="text"
                maxLength={200}
                value={draft.venue}
                onChange={(e) => setDraft({ ...draft, venue: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 ec-text-14"
              />
            </label>

            <label className="space-y-1.5 ec-text-14">
              <span className="font-semibold">Registration Link (https:// only, optional)</span>
              <input
                type="url"
                placeholder="https://..."
                value={draft.registrationUrl}
                onChange={(e) => setDraft({ ...draft, registrationUrl: e.target.value })}
                className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-14"
              />
            </label>
          </div>

          {/* Poster Upload */}
          <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="ec-text-14 font-semibold flex items-center gap-1.5">
                <ImageIcon className="h-4 w-4 text-[var(--ec-primary)]" />
                Poster (JPG, PNG, WebP · max 5 MB)
              </span>
              {(draft.localPosterPreview || (draft.existingPosterUrl && !draft.removePoster)) && (
                <button
                  type="button"
                  onClick={() => {
                    handleFileChange(null);
                    setDraft((prev) => ({ ...prev, removePoster: true }));
                  }}
                  className="ec-text-12 font-semibold text-[var(--ec-absent)] hover:underline cursor-pointer"
                >
                  Remove poster
                </button>
              )}
            </div>
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
              className="block w-full ec-text-12 text-[var(--ec-muted)] file:mr-3 file:rounded-lg file:border-0 file:bg-[var(--ec-primary)] file:px-3 file:py-1.5 file:text-white file:font-semibold file:cursor-pointer"
            />
            {(draft.localPosterPreview || (draft.existingPosterUrl && !draft.removePoster)) && (
              <div className="max-w-xs rounded-xl overflow-hidden border border-[var(--ec-border)] bg-[var(--ec-bg)]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={draft.localPosterPreview ?? draft.existingPosterUrl ?? ""}
                  alt="Poster preview"
                  className="w-full max-h-40 object-cover"
                />
              </div>
            )}
          </div>

          {/* Audience */}
          <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="ec-text-14 font-semibold flex items-center gap-1.5">
                <Users className="h-4 w-4 text-[var(--ec-accent)]" />
                Audience
              </span>
              <label className="inline-flex items-center gap-2 ec-text-14 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draft.openToAll}
                  onChange={(e) => setDraft({ ...draft, openToAll: e.target.checked })}
                  className="h-4 w-4 accent-[var(--ec-primary)]"
                />
                <span className="font-semibold">Open to all</span>
              </label>
            </div>

            {!draft.openToAll && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-[var(--ec-border)]">
                <div className="space-y-2">
                  <span className="ec-text-12 font-mono uppercase text-[var(--ec-muted)]">
                    Departments
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {departments.map((d) => {
                      const active = draft.departments.includes(d.code);
                      return (
                        <button
                          key={d.code}
                          type="button"
                          onClick={() => toggleDept(d.code)}
                          className={`px-3 py-1.5 rounded-xl border ec-text-12 font-semibold transition cursor-pointer ${
                            active
                              ? "bg-[var(--ec-primary)] border-[var(--ec-primary)] text-white"
                              : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-text)]"
                          }`}
                        >
                          <span className="font-mono">{d.code}</span> · {d.name}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-2">
                  <span className="ec-text-12 font-mono uppercase text-[var(--ec-muted)]">
                    Years of Study
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {YEARS.map((yr) => {
                      const active = draft.years.includes(yr);
                      return (
                        <button
                          key={yr}
                          type="button"
                          onClick={() => toggleYear(yr)}
                          className={`px-3.5 py-1.5 rounded-xl border ec-text-12 font-semibold transition cursor-pointer ${
                            active
                              ? "bg-[var(--ec-accent)] border-[var(--ec-accent)] text-[#090A10]"
                              : "border-[var(--ec-border)] bg-[var(--ec-surface)] text-[var(--ec-text)]"
                          }`}
                        >
                          Year {yr}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="flex flex-wrap justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={openDraftPreview}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-2 ec-text-14 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
            >
              <Eye className="h-4 w-4" />
              Preview
            </button>
            <button
              type="button"
              onClick={() => setEditorOpen(false)}
              className="rounded-xl border border-[var(--ec-border)] px-4 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-xl bg-[var(--ec-primary)] px-5 py-2 ec-text-14 font-bold text-white disabled:opacity-60 cursor-pointer"
            >
              {saving ? "Saving…" : draft.id === null ? "Publish Event" : "Save Changes"}
            </button>
          </div>
        </form>
      )}

      {/* Events List */}
      {loading ? (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 ec-text-14 text-[var(--ec-muted)]">
          Loading events…
        </div>
      ) : events.length === 0 ? (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-8 text-center ec-text-14 text-[var(--ec-muted)]">
          No events created yet.
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {events.map((ev) => (
            <article
              key={ev.id}
              className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden flex flex-col justify-between"
            >
              <div className="flex flex-col sm:flex-row">
                {ev.hasPoster && ev.posterUrl && (
                  <div className="sm:w-36 h-36 sm:h-auto shrink-0 bg-[var(--ec-bg)]">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={ev.posterUrl}
                      alt={ev.title}
                      className="h-full w-full object-cover"
                    />
                  </div>
                )}
                <div className="p-4 flex-1 min-w-0 space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-0.5 ec-text-12 font-mono text-[var(--ec-muted)]">
                      {formatAudience(ev.openToAll, ev.departments, ev.years)}
                    </span>
                  </div>
                  <h3 className="ec-text-16 font-bold text-[var(--ec-text)] truncate">{ev.title}</h3>
                  <div className="ec-text-12 font-mono text-[var(--ec-muted)] space-y-0.5">
                    <div className="flex items-center gap-1.5">
                      <Clock className="h-3.5 w-3.5 text-[var(--ec-primary)]" />
                      {ev.eventDate} · {ev.eventTime}
                    </div>
                    {ev.venue && (
                      <div className="flex items-center gap-1.5">
                        <MapPin className="h-3.5 w-3.5 text-[var(--ec-accent)]" />
                        <span className="truncate">{ev.venue}</span>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              <div className="px-4 py-3 border-t border-[var(--ec-border)] bg-[var(--ec-surface-elevated)]/60 flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() =>
                    setPreviewEvent({
                      title: ev.title,
                      description: ev.description,
                      eventDate: ev.eventDate,
                      eventTime: ev.eventTime,
                      venue: ev.venue,
                      registrationUrl: ev.registrationUrl,
                      posterSrc: ev.posterUrl,
                      openToAll: ev.openToAll,
                      departments: ev.departments,
                      years: ev.years,
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
                >
                  <Eye className="h-3.5 w-3.5" />
                  Preview
                </button>
                <button
                  type="button"
                  onClick={() => openEdit(ev)}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => handleDelete(ev)}
                  className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-12 font-semibold text-[var(--ec-absent)] hover:border-[var(--ec-absent)] cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Delete Event Confirmation Dialog */}
      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete Event?"
        description={
          deleteTarget
            ? `Delete "${deleteTarget.title}"? This cannot be undone.`
            : "Delete this event?"
        }
        confirmLabel="Delete Event"
        cancelLabel="Cancel"
        loading={deleting}
        loadingLabel="Deleting…"
        tone="danger"
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => void handleConfirmDelete()}
      />

      {/* Preview Modal */}
      <AnimatedDialog
        open={previewEvent !== null}
        onClose={() => setPreviewEvent(null)}
        ariaLabel="Student event preview"
        desktopVariant="modal"
        backdropClassName="bg-black/75"
        panelClassName="w-full max-w-lg max-h-[90vh] overflow-y-auto custom-scrollbar rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] shadow-2xl"
      >
        {previewEvent && (
          <>
            {previewEvent.posterSrc && (
              <div className="w-full max-h-64 bg-[var(--ec-bg)] overflow-hidden">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={previewEvent.posterSrc}
                  alt={previewEvent.title}
                  className="w-full max-h-64 object-contain"
                />
              </div>
            )}
            <div className="p-6 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <span className="rounded-full border border-[var(--ec-accent)]/45 bg-[var(--ec-accent)]/12 px-2.5 py-0.5 ec-text-12 font-bold text-[var(--ec-accent)]">
                  Preview · {formatAudience(previewEvent.openToAll, previewEvent.departments, previewEvent.years)}
                </span>
                <button
                  type="button"
                  onClick={() => setPreviewEvent(null)}
                  aria-label="Close preview"
                  className="p-1.5 rounded-lg border border-[var(--ec-border)] text-[var(--ec-muted)] cursor-pointer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <h3 className="ec-text-28 font-extrabold">{previewEvent.title}</h3>
              <div className="flex flex-wrap gap-3 ec-text-12 font-mono text-[var(--ec-muted)]">
                <span>
                  {formatFriendlyDate(previewEvent.eventDate)} · {previewEvent.eventTime}
                </span>
                {previewEvent.venue && <span>· {previewEvent.venue}</span>}
              </div>
              <p className="ec-text-14 text-[var(--ec-text)] whitespace-pre-line">
                {previewEvent.description}
              </p>
              {previewEvent.registrationUrl && previewEvent.registrationUrl.startsWith("https://") && (
                <a
                  href={previewEvent.registrationUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-12 font-bold text-white"
                >
                  Register <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>
          </>
        )}
      </AnimatedDialog>
    </div>
  );
}
