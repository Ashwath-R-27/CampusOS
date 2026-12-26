"use client";

import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CalendarCheck2,
  CalendarOff,
  Check,
  Edit3,
  Eye,
  EyeOff,
  Plus,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { getTodayDateKey } from "~/lib/date";
import {
  ApiError,
  adminClearLastWorkingDay,
  adminCreateHoliday,
  adminDeleteHoliday,
  adminListHolidays,
  adminListLastWorkingDays,
  adminSetLastWorkingDay,
  adminUpdateHoliday,
} from "~/services";
import type {
  AdminLastWorkingDaySetting,
  FestivalTheme,
  HolidayEffectOption,
  HolidayEntry,
} from "~/types";
import { FestivalArtwork } from "@/components/ui/FestivalEffects";
import { AnimatedSelect } from "@/components/ui/PopupPrimitives";

type FilterMode = "upcoming" | "all" | "hidden";

export function AdminHolidaysManager() {
  const [holidays, setHolidays] = useState<HolidayEntry[]>([]);
  const [effectOptions, setEffectOptions] = useState<HolidayEffectOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [filter, setFilter] = useState<FilterMode>("upcoming");
  const [newDate, setNewDate] = useState("");
  const [newName, setNewName] = useState("");
  const [newEffect, setNewEffect] = useState("auto");
  const [submitting, setSubmitting] = useState(false);

  const [editingDate, setEditingDate] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editEffect, setEditEffect] = useState("auto");

  const [lwdSettings, setLwdSettings] = useState<AdminLastWorkingDaySetting[]>([]);
  const [lwdDrafts, setLwdDrafts] = useState<Record<number, string>>({});
  const [lwdSavingYear, setLwdSavingYear] = useState<number | null>(null);
  const [lwdSavedYear, setLwdSavedYear] = useState<number | null>(null);

  const todayKey = useMemo(() => getTodayDateKey(), []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([adminListHolidays(), adminListLastWorkingDays()])
      .then(([res, lwdList]) => {
        if (cancelled) return;
        setHolidays(res.holidays ?? []);
        setEffectOptions(res.effectOptions ?? []);
        setLwdSettings(lwdList);
        const drafts: Record<number, string> = {};
        for (const item of lwdList) {
          drafts[item.yearOfStudy] = item.lastWorkingDay ?? "";
        }
        setLwdDrafts(drafts);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Failed to load academic settings.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadTick]);

  const handleSaveLwd = async (yearOfStudy: number) => {
    setError(null);
    setLwdSavingYear(yearOfStudy);
    setLwdSavedYear(null);
    try {
      const val = (lwdDrafts[yearOfStudy] ?? "").trim() || null;
      await adminSetLastWorkingDay(yearOfStudy, val);
      setLwdSavedYear(yearOfStudy);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save last working day.");
    } finally {
      setLwdSavingYear(null);
    }
  };

  const handleClearLwd = async (yearOfStudy: number) => {
    setError(null);
    setLwdSavingYear(yearOfStudy);
    try {
      await adminClearLastWorkingDay(yearOfStudy);
      setLwdDrafts((prev) => ({ ...prev, [yearOfStudy]: "" }));
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to clear last working day.");
    } finally {
      setLwdSavingYear(null);
    }
  };

  const filtered = useMemo(() => {
    return holidays.filter((h) => {
      if (filter === "hidden") return Boolean(h.isHidden);
      if (filter === "upcoming") return !h.isHidden && h.date >= todayKey;
      return true;
    });
  }, [holidays, filter, todayKey]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await adminCreateHoliday({
        date: newDate,
        name: newName.trim(),
        effectType: newEffect,
      });
      setNewDate("");
      setNewName("");
      setNewEffect("auto");
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to add holiday.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSaveEdit = async (dateIso: string) => {
    setError(null);
    try {
      await adminUpdateHoliday(dateIso, {
        name: editName.trim(),
        effectType: editEffect,
        isHidden: false,
      });
      setEditingDate(null);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update holiday.");
    }
  };

  const handleToggleHidden = async (h: HolidayEntry) => {
    setError(null);
    try {
      await adminUpdateHoliday(h.date, {
        name: h.name,
        effectType: h.festivalTheme ?? "auto",
        isHidden: !h.isHidden,
      });
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update holiday.");
    }
  };

  const handleResetOverride = async (dateIso: string) => {
    setError(null);
    try {
      await adminDeleteHoliday(dateIso);
      setReloadTick((t) => t + 1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to reset holiday override.");
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="ec-text-20 font-bold flex items-center gap-2">
          <CalendarOff className="h-5 w-5 text-[var(--ec-primary)]" />
          Holidays ({filtered.length})
        </h2>

        <div className="inline-flex rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-1">
          {(
            [
              { id: "upcoming", label: "Upcoming" },
              { id: "all", label: "All" },
              { id: "hidden", label: "Hidden" },
            ] as Array<{ id: FilterMode; label: string }>
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setFilter(t.id)}
              className={`px-3 py-1.5 rounded-lg ec-text-12 font-semibold cursor-pointer transition ${
                filter === t.id
                  ? "bg-[var(--ec-primary)] text-white"
                  : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border p-3 ec-text-14 text-[var(--ec-absent)] flex items-center gap-2"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 12%, transparent)",
          }}
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Admin Last Working Day Fallback Setting (for Bunk Calculator when portal omits it) */}
      <section className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 sm:p-5 space-y-3">
        <div>
          <h3 className="ec-text-16 font-bold flex items-center gap-2 text-[var(--ec-text)]">
            <CalendarCheck2 className="h-4 w-4 text-[var(--ec-accent)]" />
            Last Working Day (Admin Fallback)
          </h3>
          <p className="ec-text-12 text-[var(--ec-muted)] mt-0.5">
            Used by the Bunk Calculator when the college portal has not published a last working day
            for a student&apos;s year. Portal dates always take priority when published.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {lwdSettings.map((item) => {
            const draft = lwdDrafts[item.yearOfStudy] ?? "";
            const isSaving = lwdSavingYear === item.yearOfStudy;
            return (
              <div
                key={item.yearOfStudy}
                className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-3 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="ec-text-12 font-bold text-[var(--ec-text)]">{item.label}</span>
                  {lwdSavedYear === item.yearOfStudy && (
                    <span className="ec-text-12 font-mono text-[var(--ec-present)]">Saved</span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="date"
                    aria-label={`Last working day for ${item.label}`}
                    value={draft}
                    onChange={(e) =>
                      setLwdDrafts((prev) => ({ ...prev, [item.yearOfStudy]: e.target.value }))
                    }
                    className="flex-1 min-w-0 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface)] px-2.5 py-1.5 font-mono ec-text-12 text-[var(--ec-text)]"
                  />
                  <button
                    type="button"
                    disabled={isSaving}
                    onClick={() => void handleSaveLwd(item.yearOfStudy)}
                    className="rounded-lg bg-[var(--ec-primary)] px-2.5 py-1.5 ec-text-12 font-bold text-white disabled:opacity-50 cursor-pointer shrink-0"
                  >
                    {isSaving ? "…" : "Save"}
                  </button>
                  {item.lastWorkingDay && (
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={() => void handleClearLwd(item.yearOfStudy)}
                      title="Clear date"
                      className="rounded-lg border border-[var(--ec-border)] p-1.5 text-[var(--ec-absent)] hover:border-[var(--ec-absent)] disabled:opacity-50 cursor-pointer shrink-0"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Add Special-Occasion Holiday Form */}
      <form
        onSubmit={handleAdd}
        className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-4 sm:p-5 grid grid-cols-1 md:grid-cols-4 gap-3 items-end"
      >
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Date</span>
          <input
            type="date"
            required
            value={newDate}
            onChange={(e) => setNewDate(e.target.value)}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 font-mono ec-text-14"
          />
        </label>
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Occasion Name</span>
          <input
            type="text"
            required
            minLength={2}
            maxLength={120}
            placeholder="Founder's Day"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
          />
        </label>
        <label className="space-y-1 ec-text-12">
          <span className="font-semibold text-[var(--ec-muted)]">Effect</span>
          <AnimatedSelect
            value={newEffect}
            onChange={setNewEffect}
            ariaLabel="Holiday effect"
            options={effectOptions.map((opt) => ({ value: opt.id, label: opt.label }))}
            className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3 py-2 ec-text-14"
          />
        </label>
        <button
          type="submit"
          disabled={submitting}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-[var(--ec-primary)] px-4 py-2 ec-text-14 font-bold text-white disabled:opacity-50 cursor-pointer"
        >
          <Plus className="h-4 w-4" />
          {submitting ? "Saving…" : "Add Holiday"}
        </button>
      </form>

      {loading ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">Loading holidays…</p>
      ) : filtered.length === 0 ? (
        <p className="ec-text-14 text-[var(--ec-muted)]">No holidays in this filter.</p>
      ) : (
        <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] overflow-hidden">
          <div className="overflow-x-auto max-h-[65vh] custom-scrollbar">
            <table className="w-full border-collapse min-w-[740px] ec-text-14">
              <thead className="sticky top-0 bg-[var(--ec-surface-elevated)] border-b border-[var(--ec-border)] font-mono ec-text-12 text-[var(--ec-muted)]">
                <tr>
                  <th className="py-3 px-4 text-left">Date</th>
                  <th className="py-3 px-4 text-left">Holiday</th>
                  <th className="py-3 px-4 text-left">Source</th>
                  <th className="py-3 px-4 text-left">Effect</th>
                  <th className="py-3 px-4 text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((h) => {
                  const isEditing = editingDate === h.date;
                  return (
                    <tr
                      key={h.date}
                      className={`border-b last:border-b-0 border-[var(--ec-border)]/70 ${
                        h.isHidden ? "opacity-60" : ""
                      }`}
                    >
                      <td className="py-3 px-4 font-mono font-bold whitespace-nowrap">{h.date}</td>
                      <td className="py-3 px-4">
                        {isEditing ? (
                          <input
                            type="text"
                            value={editName}
                            onChange={(e) => setEditName(e.target.value)}
                            className="w-full rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-14"
                          />
                        ) : (
                          <div className="flex items-center gap-2">
                            <span className="font-semibold">{h.name}</span>
                            {h.isHidden && (
                              <span className="rounded-full bg-[var(--ec-absent)]/15 px-2 py-0.5 text-[11px] font-mono text-[var(--ec-absent)]">
                                Hidden
                              </span>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        <span
                          className="inline-block whitespace-nowrap rounded-full border px-2.5 py-0.5 ec-text-12 font-mono font-semibold"
                          style={
                            h.source === "admin"
                              ? {
                                  borderColor: "rgba(var(--ec-primary-rgb), 0.45)",
                                  color: "var(--ec-primary)",
                                  backgroundColor: "rgba(var(--ec-primary-rgb), 0.12)",
                                }
                              : h.isTentative
                                ? {
                                    borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
                                    color: "var(--ec-exemption)",
                                    backgroundColor: "color-mix(in srgb, var(--ec-exemption) 12%, transparent)",
                                  }
                                : {
                                    borderColor: "color-mix(in srgb, var(--ec-present) 45%, transparent)",
                                    color: "var(--ec-present)",
                                    backgroundColor: "color-mix(in srgb, var(--ec-present) 12%, transparent)",
                                  }
                          }
                        >
                          {h.source === "admin"
                            ? "Admin"
                            : h.isTentative
                              ? "Tentative (IN-TN)"
                              : "Portal"}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        {isEditing ? (
                          <AnimatedSelect
                            value={editEffect}
                            onChange={setEditEffect}
                            ariaLabel={`Effect for ${h.name}`}
                            options={effectOptions.map((opt) => ({
                              value: opt.id,
                              label: opt.label,
                            }))}
                            menuMinWidth={160}
                            className="rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2 py-1 ec-text-12 min-w-[120px]"
                          />
                        ) : (
                          <div className="inline-flex items-center gap-2">
                            {h.festivalTheme && h.festivalTheme !== "none" && (
                              <div className="h-7 w-7 rounded-lg bg-[var(--ec-surface-elevated)] flex items-center justify-center overflow-hidden">
                                <FestivalArtwork
                                  theme={h.festivalTheme as FestivalTheme}
                                  variant="cell"
                                />
                              </div>
                            )}
                            <span className="font-mono ec-text-12 text-[var(--ec-muted)]">
                              {h.festivalTheme ?? "none"}
                            </span>
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-right whitespace-nowrap">
                        {isEditing ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => void handleSaveEdit(h.date)}
                              className="rounded-lg bg-[var(--ec-primary)] p-1.5 text-white cursor-pointer"
                              aria-label="Save holiday"
                            >
                              <Check className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingDate(null)}
                              className="rounded-lg border border-[var(--ec-border)] p-1.5 text-[var(--ec-muted)] cursor-pointer"
                              aria-label="Cancel edit"
                            >
                              <X className="h-4 w-4" />
                            </button>
                          </div>
                        ) : (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setEditingDate(h.date);
                                setEditName(h.name);
                                setEditEffect(h.festivalTheme ?? "auto");
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold hover:border-[var(--ec-primary)] cursor-pointer"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                              Edit
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleToggleHidden(h)}
                              className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold cursor-pointer"
                              style={{
                                color: h.isHidden ? "var(--ec-present)" : "var(--ec-exemption)",
                              }}
                            >
                              {h.isHidden ? (
                                <>
                                  <Eye className="h-3.5 w-3.5" /> Restore
                                </>
                              ) : (
                                <>
                                  <EyeOff className="h-3.5 w-3.5" /> Hide
                                </>
                              )}
                            </button>
                            {h.isAdminOverride && (
                              <button
                                type="button"
                                onClick={() => void handleResetOverride(h.date)}
                                title="Remove admin override"
                                className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2 py-1 ec-text-12 text-[var(--ec-absent)] cursor-pointer"
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
