"use client";

import { CalendarOff } from "lucide-react";
import type { FestivalTheme, HolidayEntry } from "~/types";

type ActiveFestivalTheme = Exclude<FestivalTheme, "none">;

const FESTIVAL_META: Record<
  ActiveFestivalTheme,
  {
    cellGradient: string;
    borderColor: string;
    bannerGradient: string;
    accentColor: string;
    tagline: string;
  }
> = {
  diwali: {
    cellGradient:
      "linear-gradient(135deg, rgba(251,191,36,0.22) 0%, rgba(234,88,12,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(251,191,36,0.5)",
    bannerGradient:
      "linear-gradient(120deg, rgba(180,83,9,0.34) 0%, rgba(124,45,18,0.24) 48%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#FBBF24",
    tagline: "Festival of Lights",
  },
  christmas: {
    cellGradient:
      "linear-gradient(135deg, rgba(56,189,248,0.20) 0%, rgba(30,58,138,0.20) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(125,211,252,0.45)",
    bannerGradient:
      "linear-gradient(120deg, rgba(14,116,144,0.34) 0%, rgba(30,58,138,0.28) 50%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#7DD3FC",
    tagline: "Winter Holiday",
  },
  "new-year": {
    cellGradient:
      "linear-gradient(135deg, rgba(110,139,255,0.24) 0%, rgba(167,139,250,0.20) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(167,139,250,0.5)",
    bannerGradient:
      "linear-gradient(120deg, rgba(79,70,229,0.35) 0%, rgba(126,34,206,0.25) 50%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#C4B5FD",
    tagline: "Happy New Year",
  },
  pongal: {
    cellGradient:
      "linear-gradient(135deg, rgba(245,158,11,0.22) 0%, rgba(52,211,153,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(245,158,11,0.5)",
    bannerGradient:
      "linear-gradient(120deg, rgba(180,83,9,0.32) 0%, rgba(6,95,70,0.28) 52%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#FCD34D",
    tagline: "Harvest Festival",
  },
  ramzan: {
    cellGradient:
      "linear-gradient(135deg, rgba(45,212,191,0.22) 0%, rgba(16,185,129,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(45,212,191,0.48)",
    bannerGradient:
      "linear-gradient(120deg, rgba(15,118,110,0.36) 0%, rgba(6,78,59,0.26) 50%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#5EEAD4",
    tagline: "Eid Mubarak",
  },
  holi: {
    cellGradient:
      "linear-gradient(135deg, rgba(244,114,182,0.20) 0%, rgba(45,212,191,0.16) 50%, var(--ec-surface) 100%)",
    borderColor: "rgba(244,114,182,0.5)",
    bannerGradient:
      "linear-gradient(120deg, rgba(190,24,93,0.30) 0%, rgba(13,148,136,0.24) 48%, rgba(180,83,9,0.22) 85%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#F9A8D4",
    tagline: "Festival of Colors",
  },
  national: {
    cellGradient:
      "linear-gradient(135deg, rgba(255,153,51,0.22) 0%, rgba(255,255,255,0.10) 48%, rgba(19,136,8,0.20) 100%)",
    borderColor: "rgba(255,153,51,0.48)",
    bannerGradient:
      "linear-gradient(120deg, rgba(234,88,12,0.30) 0%, rgba(30,41,59,0.36) 48%, rgba(21,128,61,0.30) 100%)",
    accentColor: "#FDBA74",
    tagline: "National Day",
  },
  "tamil-new-year": {
    cellGradient:
      "linear-gradient(135deg, rgba(245,158,11,0.22) 0%, rgba(34,197,94,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(250,204,21,0.48)",
    bannerGradient:
      "linear-gradient(120deg, rgba(161,98,7,0.34) 0%, rgba(21,128,61,0.28) 52%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#FDE047",
    tagline: "New Year",
  },
  "temple-festive": {
    cellGradient:
      "linear-gradient(135deg, rgba(249,115,22,0.20) 0%, rgba(234,179,8,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(251,146,60,0.48)",
    bannerGradient:
      "linear-gradient(120deg, rgba(194,65,12,0.32) 0%, rgba(161,98,7,0.26) 52%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#FDBA74",
    tagline: "Traditional Holiday",
  },
  solemn: {
    cellGradient:
      "linear-gradient(135deg, rgba(100,116,139,0.20) 0%, rgba(51,65,85,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(148,163,184,0.42)",
    bannerGradient:
      "linear-gradient(120deg, rgba(51,65,85,0.42) 0%, rgba(30,41,59,0.36) 52%, rgba(15,23,42,0.96) 100%)",
    accentColor: "#CBD5E1",
    tagline: "Observance",
  },
  festive: {
    cellGradient:
      "linear-gradient(135deg, rgba(168,85,247,0.20) 0%, rgba(251,191,36,0.16) 55%, var(--ec-surface) 100%)",
    borderColor: "rgba(192,132,252,0.48)",
    bannerGradient:
      "linear-gradient(120deg, rgba(107,33,168,0.32) 0%, rgba(180,83,9,0.24) 55%, rgba(21,22,28,0.96) 100%)",
    accentColor: "#E9D5FF",
    tagline: "Special Holiday",
  },
};

export function getFestivalStyle(theme?: FestivalTheme | null) {
  if (!theme || theme === "none") return null;
  return FESTIVAL_META[theme] ?? FESTIVAL_META.festive;
}

/**
 * Custom lightweight SVG decoration for calendar date cells and banners.
 * Pure inline SVG + CSS keyframes (honors prefers-reduced-motion & Settings animation level).
 * Solemn days use a calm, respectful static emblem with zero bouncy animations.
 */
export function FestivalArtwork({
  theme,
  variant = "cell",
}: {
  theme: FestivalTheme;
  variant?: "cell" | "banner";
}) {
  if (theme === "none") return null;

  const sizeClass =
    variant === "banner" ? "w-14 h-14 sm:w-16 sm:h-16 shrink-0" : "w-9 h-9 sm:w-11 sm:h-11";

  switch (theme) {
    case "diwali":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <g className="festival-sparkle" style={{ transformOrigin: "16px 16px" }}>
            <path
              d="M16 7v5M16 20v5M7 16h5M20 16h5M10 10l3 3M19 19l3 3M22 10l-3 3M13 19l-3 3"
              stroke="#FDE68A"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </g>
          <g
            className="festival-sparkle"
            style={{ transformOrigin: "50px 14px", animationDelay: "0.9s" }}
          >
            <path
              d="M50 8v4M50 16v4M44 14h4M52 14h4"
              stroke="#FB923C"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </g>
          <path
            className="festival-flicker"
            style={{ transformOrigin: "32px 30px" }}
            d="M32 18c4 6 6 10 6 14a6 6 0 1 1-12 0c0-4 2-8 6-14Z"
            fill="#FBBF24"
          />
          <path d="M32 23c2 3 3 5.5 3 8a3 3 0 1 1-6 0c0-2.5 1-5 3-8Z" fill="#FEF3C7" />
          <path
            d="M14 40c2 9 10 14 18 14s16-5 18-14H14Z"
            fill="#EA580C"
            fillOpacity="0.88"
            stroke="#FDBA74"
            strokeWidth="1.5"
          />
          <path
            d="M21 44h22"
            stroke="#FDE68A"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeDasharray="3 4"
          />
        </svg>
      );

    case "christmas":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <circle cx="14" cy="14" r="2.2" fill="#E0F2FE" className="festival-snow" />
          <circle
            cx="34"
            cy="10"
            r="1.8"
            fill="#BAE6FD"
            className="festival-snow"
            style={{ animationDelay: "1.1s" }}
          />
          <circle
            cx="52"
            cy="16"
            r="2.2"
            fill="#E0F2FE"
            className="festival-snow"
            style={{ animationDelay: "2.2s" }}
          />
          <circle
            cx="24"
            cy="22"
            r="1.5"
            fill="#7DD3FC"
            className="festival-snow"
            style={{ animationDelay: "0.6s" }}
          />
          <g stroke="#7DD3FC" strokeWidth="2" strokeLinecap="round">
            <path d="M32 18v28M18 32h28M22 22l20 20M42 22L22 42" />
            <path
              d="M29 21l3 3 3-3M29 43l3-3 3 3M21 29l3 3-3 3M43 29l-3 3 3 3"
              stroke="#E0F2FE"
              strokeWidth="1.5"
            />
          </g>
        </svg>
      );

    case "new-year":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <rect x="12" y="10" width="5" height="5" rx="1" fill="#6E8BFF" className="festival-confetti" />
          <rect
            x="46"
            y="12"
            width="5"
            height="5"
            rx="1"
            fill="#2DD4BF"
            className="festival-confetti"
            style={{ animationDelay: "0.8s" }}
          />
          <circle
            cx="28"
            cy="12"
            r="2.5"
            fill="#FBBF24"
            className="festival-confetti"
            style={{ animationDelay: "1.5s" }}
          />
          <rect
            x="38"
            y="18"
            width="4"
            height="6"
            rx="1"
            fill="#F472B6"
            className="festival-confetti"
            style={{ animationDelay: "0.4s" }}
          />
          <path
            className="festival-sparkle"
            style={{ transformOrigin: "32px 36px" }}
            d="M32 20l3.2 10.8L46 34l-10.8 3.2L32 48l-3.2-10.8L18 34l10.8-3.2L32 20Z"
            fill="#A5B8FF"
            fillOpacity="0.85"
            stroke="#E0E7FF"
            strokeWidth="1.4"
          />
        </svg>
      );

    case "pongal":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <path d="M48 12l4 36M53 14l4 34" stroke="#34D399" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M47 22h5M48 32h5M49 42h5" stroke="#A7F3D0" strokeWidth="1.3" />
          <path d="M24 22c-2-3 2-6 0-9" stroke="#FEF3C7" strokeWidth="1.8" strokeLinecap="round" className="festival-steam" />
          <path
            d="M31 20c-2-3 2-6 0-9"
            stroke="#FDE68A"
            strokeWidth="1.8"
            strokeLinecap="round"
            className="festival-steam"
            style={{ animationDelay: "0.9s" }}
          />
          <path d="M18 30c2-3 6-4 10-4s8 1 10 4" stroke="#FFFBEB" strokeWidth="3" strokeLinecap="round" />
          <ellipse cx="28" cy="40" rx="13" ry="11" fill="#D97706" stroke="#FCD34D" strokeWidth="1.6" />
          <path d="M18 38h20" stroke="#FEF3C7" strokeWidth="1.5" strokeDasharray="3 3" />
          <g fill="#FDE68A">
            <circle cx="14" cy="56" r="1.5" />
            <circle cx="22" cy="56" r="1.5" />
            <circle cx="30" cy="56" r="1.5" />
            <circle cx="38" cy="56" r="1.5" />
            <circle cx="46" cy="56" r="1.5" />
          </g>
        </svg>
      );

    case "ramzan":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <path
            d="M37 14a18 18 0 1 0 13 30 14 14 0 1 1-13-30Z"
            fill="#2DD4BF"
            fillOpacity="0.9"
            stroke="#99F6E4"
            strokeWidth="1.5"
          />
          <path
            className="festival-sparkle"
            style={{ transformOrigin: "45px 22px" }}
            d="M45 16l1.4 4.2L50.5 22l-4.1 1.4L45 28l-1.4-4.6L39.5 22l4.1-1.8L45 16Z"
            fill="#FDE68A"
          />
          <circle
            cx="52"
            cy="34"
            r="1.8"
            fill="#99F6E4"
            className="festival-sparkle"
            style={{ animationDelay: "1s" }}
          />
        </svg>
      );

    case "holi":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <circle cx="22" cy="24" r="12" fill="#F472B6" fillOpacity="0.55" className="festival-splash" />
          <circle
            cx="40"
            cy="22"
            r="10"
            fill="#2DD4BF"
            fillOpacity="0.55"
            className="festival-splash"
            style={{ animationDelay: "0.7s" }}
          />
          <circle
            cx="32"
            cy="40"
            r="11"
            fill="#FBBF24"
            fillOpacity="0.55"
            className="festival-splash"
            style={{ animationDelay: "1.4s" }}
          />
          <circle cx="16" cy="42" r="5" fill="#A78BFA" fillOpacity="0.65" />
          <circle cx="48" cy="38" r="4.5" fill="#38BDF8" fillOpacity="0.65" />
          <circle cx="30" cy="14" r="3" fill="#FDE68A" fillOpacity="0.8" />
        </svg>
      );

    case "national":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          <g className="festival-wave">
            <path d="M10 18c10-4 18 4 28 0s12-2 16 0v9c-4-2-6-2-16 0s-18-4-28 0v-9Z" fill="#FF9933" />
            <path d="M10 27c10-4 18 4 28 0s12-2 16 0v10c-4-2-6-2-16 0s-18-4-28 0V27Z" fill="#F8FAFC" />
            <path d="M10 37c10-4 18 4 28 0s12-2 16 0v9c-4-2-6-2-16 0s-18-4-28 0v-9Z" fill="#138808" />
            <circle cx="32" cy="32" r="4.2" stroke="#1D4ED8" strokeWidth="1.4" />
            <path
              d="M32 27.8v8.4M27.8 32h8.4M29 29l6 6M35 29l-6 6"
              stroke="#1D4ED8"
              strokeWidth="0.9"
            />
          </g>
        </svg>
      );

    case "tamil-new-year":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          {/* Mango leaf toran */}
          <path d="M8 14q24 8 48 0" stroke="#FDE047" strokeWidth="1.6" strokeLinecap="round" />
          <g className="festival-sway" style={{ transformOrigin: "32px 14px" }}>
            <path d="M16 15c-2 5 0 10 2 11 2-1 4-6 2-11Z" fill="#22C55E" />
            <path d="M30 18c-2 5 0 10 2 11 2-1 4-6 2-11Z" fill="#16A34A" />
            <path d="M44 15c-2 5 0 10 2 11 2-1 4-6 2-11Z" fill="#22C55E" />
          </g>
          {/* Radiant rising sun */}
          <circle cx="32" cy="42" r="9" fill="#F59E0B" stroke="#FEF08A" strokeWidth="1.6" />
          <path
            d="M32 29v3M20 42h-3M47 42h-3M23 33l2 2M41 33l-2 2"
            stroke="#FDE047"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
          <g fill="#FEF08A">
            <circle cx="18" cy="55" r="1.4" />
            <circle cx="25" cy="55" r="1.4" />
            <circle cx="32" cy="55" r="1.4" />
            <circle cx="39" cy="55" r="1.4" />
            <circle cx="46" cy="55" r="1.4" />
          </g>
        </svg>
      );

    case "temple-festive":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          {/* Blooming golden-saffron lotus */}
          <path d="M32 16c5 7 6 14 0 22-6-8-5-15 0-22Z" fill="#FDBA74" stroke="#FEF3C7" strokeWidth="1.3" />
          <path d="M22 24c4 3 8 8 10 15-8-1-13-6-10-15Z" fill="#FB923C" fillOpacity="0.9" />
          <path d="M42 24c-4 3-8 8-10 15 8-1 13-6 10-15Z" fill="#FB923C" fillOpacity="0.9" />
          <path d="M14 34c6 0 12 3 18 7-8 2-15 0-18-7Z" fill="#F59E0B" fillOpacity="0.85" />
          <path d="M50 34c-6 0-12 3-18 7 8 2 15 0 18-7Z" fill="#F59E0B" fillOpacity="0.85" />
          {/* Gentle base */}
          <path d="M20 46h24" stroke="#FDE68A" strokeWidth="2" strokeLinecap="round" />
          <circle cx="32" cy="52" r="2" fill="#FDE68A" />
        </svg>
      );

    case "solemn":
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          {/* Calm, respectful static candle + quiet olive arch (no bouncy/flashy motion) */}
          <circle cx="32" cy="32" r="20" stroke="#94A3B8" strokeOpacity="0.35" strokeWidth="1.3" />
          <path
            d="M32 18c2.4 3.8 3.6 6.4 3.6 9a3.6 3.6 0 1 1-7.2 0c0-2.6 1.2-5.2 3.6-9Z"
            fill="#E2E8F0"
            fillOpacity="0.9"
          />
          <rect
            x="28"
            y="32"
            width="8"
            height="16"
            rx="2"
            fill="#64748B"
            stroke="#CBD5E1"
            strokeWidth="1.3"
          />
          <path d="M22 48h20" stroke="#94A3B8" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      );

    case "festive":
    default:
      return (
        <svg viewBox="0 0 64 64" className={sizeClass} fill="none" aria-hidden="true">
          {/* General festive bunting & warm lantern */}
          <path d="M8 14q24 10 48 0" stroke="#E9D5FF" strokeWidth="1.5" strokeLinecap="round" />
          <polygon points="14,16 22,18 17,26" fill="#F472B6" />
          <polygon points="28,19 36,19 32,27" fill="#FBBF24" />
          <polygon points="42,18 50,16 47,26" fill="#2DD4BF" />
          <g className="festival-sway" style={{ transformOrigin: "32px 26px" }}>
            <line x1="32" y1="26" x2="32" y2="32" stroke="#FDE68A" strokeWidth="1.5" />
            <rect x="24" y="32" width="16" height="18" rx="6" fill="#A855F7" fillOpacity="0.85" stroke="#FDE68A" strokeWidth="1.5" />
            <line x1="25" y1="41" x2="39" y2="41" stroke="#FDE68A" strokeWidth="1.2" />
            <line x1="32" y1="50" x2="32" y2="55" stroke="#FBBF24" strokeWidth="1.8" strokeLinecap="round" />
          </g>
        </svg>
      );
  }
}

export function FestivalBanner({
  entry,
  compact = false,
}: {
  entry: HolidayEntry;
  compact?: boolean;
}) {
  const style = getFestivalStyle(entry.festivalTheme);

  return (
    <div
      className={`relative overflow-hidden rounded-2xl border ${compact ? "p-3.5" : "p-4 sm:p-5"}`}
      style={{
        background: style?.bannerGradient ?? "rgba(21,22,28,0.95)",
        borderColor: style?.borderColor ?? "#2A2D3A",
      }}
    >
      {/* Contrast scrim so foreground text always remains AA readable */}
      <div
        className="pointer-events-none absolute inset-0 bg-gradient-to-r from-[#0B0A09]/70 via-[#0B0A09]/45 to-transparent"
        aria-hidden="true"
      />
      <div className="relative z-10 flex items-center justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1">
            {style && (
              <span
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold border bg-[#0B0A09]/60"
                style={{
                  borderColor: style.borderColor,
                  color: style.accentColor,
                }}
              >
                {style.tagline}
              </span>
            )}
            {entry.isHoliday && (
              <span className="inline-flex items-center gap-1 rounded-full border border-[#FB7185]/45 bg-[#FB7185]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FDA4AF]">
                <CalendarOff className="h-3 w-3" aria-hidden="true" />
                Holiday
              </span>
            )}
            {entry.isTentative && (
              <span className="inline-flex items-center gap-1 rounded-full border border-[#FBBF24]/45 bg-[#FBBF24]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FDE68A]">
                Tentative
              </span>
            )}
          </div>
          <h3 className="text-base sm:text-lg font-bold text-[#F4F4F5] truncate">
            {entry.name}{" "}
            <span className="text-xs sm:text-sm font-mono font-normal text-[#D4D4D8]">
              · {entry.date}
            </span>
          </h3>
          {entry.note && <p className="text-xs sm:text-sm text-[#D4D4D8] mt-0.5">{entry.note}</p>}
        </div>
        {entry.festivalTheme && entry.festivalTheme !== "none" && entry.hasDecoration && (
          <FestivalArtwork theme={entry.festivalTheme} variant="banner" />
        )}
      </div>
    </div>
  );
}
