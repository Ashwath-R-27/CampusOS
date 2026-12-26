import type { CustomThemeColors, ThemePaletteId, UserPreferences } from "~/types";

export interface PaletteTokens {
  bg: string;
  surface: string;
  surfaceElevated: string;
  border: string;
  primary: string;
  accent: string;
  text: string;
  muted: string;
  present: string;
  exemption: string;
  absent: string;
}

export interface PaletteDefinition {
  id: Exclude<ThemePaletteId, "custom">;
  name: string;
  tagline: string;
  swatches: [string, string, string];
  dark: PaletteTokens;
  light: PaletteTokens;
}

export const THEME_PALETTES: PaletteDefinition[] = [
  {
    id: "cobalt-aurora",
    name: "Cobalt Aurora",
    tagline: "Electric indigo & luminous teal",
    swatches: ["#6E8BFF", "#2DD4BF", "#0B0A0F"],
    dark: {
      bg: "#090A10",
      surface: "#131520",
      surfaceElevated: "#1A1D2D",
      border: "#2A2E42",
      primary: "#6E8BFF",
      accent: "#2DD4BF",
      text: "#F4F5FA",
      muted: "#9CA3B8",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#FB7185",
    },
    light: {
      bg: "#F4F6FC",
      surface: "#FFFFFF",
      surfaceElevated: "#EEF2FB",
      border: "#D5DCEF",
      primary: "#3B5BFF",
      accent: "#0D9488",
      text: "#11162B",
      muted: "#525D7A",
      present: "#059669",
      exemption: "#D97706",
      absent: "#E11D48",
    },
  },
  {
    id: "emerald-mist",
    name: "Emerald Mist",
    tagline: "Botanical jade & warm amber",
    swatches: ["#10B981", "#F59E0B", "#07110E"],
    dark: {
      bg: "#07100D",
      surface: "#101D18",
      surfaceElevated: "#162721",
      border: "#243D34",
      primary: "#10B981",
      accent: "#F59E0B",
      text: "#ECFDF5",
      muted: "#94B3A7",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#FB7185",
    },
    light: {
      bg: "#F2FAF6",
      surface: "#FFFFFF",
      surfaceElevated: "#E5F5ED",
      border: "#C5E2D4",
      primary: "#047857",
      accent: "#D97706",
      text: "#0B241C",
      muted: "#47695D",
      present: "#059669",
      exemption: "#B45309",
      absent: "#DC2626",
    },
  },
  {
    id: "solar-terracotta",
    name: "Solar Terracotta",
    tagline: "Burnt coral & golden saffron",
    swatches: ["#FB7185", "#F59E0B", "#140B0A"],
    dark: {
      bg: "#120B0A",
      surface: "#1E1413",
      surfaceElevated: "#291B19",
      border: "#422C29",
      primary: "#FB7185",
      accent: "#F59E0B",
      text: "#FDF4F2",
      muted: "#C4A39D",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#F43F5E",
    },
    light: {
      bg: "#FDF7F5",
      surface: "#FFFFFF",
      surfaceElevated: "#FAECE8",
      border: "#E9CFC8",
      primary: "#E11D48",
      accent: "#D97706",
      text: "#271411",
      muted: "#74524B",
      present: "#059669",
      exemption: "#B45309",
      absent: "#BE123C",
    },
  },
  {
    id: "cyber-orchid",
    name: "Cyber Orchid",
    tagline: "Vibrant violet & neon cyan",
    swatches: ["#A855F7", "#22D3EE", "#0D0816"],
    dark: {
      bg: "#0C0814",
      surface: "#161024",
      surfaceElevated: "#201733",
      border: "#342652",
      primary: "#A855F7",
      accent: "#22D3EE",
      text: "#F8F5FF",
      muted: "#A99CC5",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#FB7185",
    },
    light: {
      bg: "#F8F5FF",
      surface: "#FFFFFF",
      surfaceElevated: "#EFE9FE",
      border: "#D8CBF9",
      primary: "#7E22CE",
      accent: "#0891B2",
      text: "#1B102E",
      muted: "#5D4D7B",
      present: "#059669",
      exemption: "#D97706",
      absent: "#E11D48",
    },
  },
  {
    id: "sakura-dusk",
    name: "Sakura Dusk",
    tagline: "Rose blossom & periwinkle sky",
    swatches: ["#EC4899", "#818CF8", "#120B12"],
    dark: {
      bg: "#110B12",
      surface: "#1C131E",
      surfaceElevated: "#271B2A",
      border: "#3F2B44",
      primary: "#F472B6",
      accent: "#818CF8",
      text: "#FDF4FA",
      muted: "#BDA0BA",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#FB7185",
    },
    light: {
      bg: "#FDF5FA",
      surface: "#FFFFFF",
      surfaceElevated: "#F9E9F3",
      border: "#E9CBE0",
      primary: "#DB2777",
      accent: "#4F46E5",
      text: "#271121",
      muted: "#72506A",
      present: "#059669",
      exemption: "#D97706",
      absent: "#DC2626",
    },
  },
  {
    id: "nordic-ocean",
    name: "Nordic Ocean",
    tagline: "Glacier sky & lime spark",
    swatches: ["#38BDF8", "#A3E635", "#070E17"],
    dark: {
      bg: "#070D15",
      surface: "#0F1A28",
      surfaceElevated: "#162436",
      border: "#253952",
      primary: "#38BDF8",
      accent: "#A3E635",
      text: "#F0F8FF",
      muted: "#91ACC8",
      present: "#34D399",
      exemption: "#FBBF24",
      absent: "#FB7185",
    },
    light: {
      bg: "#F2F8FD",
      surface: "#FFFFFF",
      surfaceElevated: "#E6F1FA",
      border: "#C5DCEF",
      primary: "#0284C7",
      accent: "#4D7C0F",
      text: "#0C1E30",
      muted: "#486580",
      present: "#059669",
      exemption: "#B45309",
      absent: "#E11D48",
    },
  },
];

export const DEFAULT_USER_PREFERENCES: UserPreferences = {
  palette: "cobalt-aurora",
  customColors: {
    primary: "#6E8BFF",
    accent: "#2DD4BF",
    background: "#090A10",
    surface: "#131520",
  },
  themeMode: "dark",
  fontSize: "standard",
  animationLevel: "full",
  sidebarDefaultCollapsed: false,
  mobileDockTabs: ["overview", "timetable-calendar", "internal-marks", "cgpa"],
  defaultLandingTab: "overview",
  minAttendancePercent: 75,
  minEsePassMark: 45,
  lastWorkingDayOverride: "",
  includeExemptions: true,
};

// --- Color math & WCAG contrast checking ---

export function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  const full =
    clean.length === 3
      ? clean
          .split("")
          .map((c) => c + c)
          .join("")
      : clean.padEnd(6, "0").slice(0, 6);
  const num = parseInt(full, 16);
  if (Number.isNaN(num)) return [110, 139, 255];
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

export function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function getContrastRatio(hexA: string, hexB: string): number {
  const l1 = relativeLuminance(hexA);
  const l2 = relativeLuminance(hexB);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return Math.round(((lighter + 0.05) / (darker + 0.05)) * 100) / 100;
}

function adjustHex(hex: string, delta: number): string {
  const [r, g, b] = hexToRgb(hex);
  const clamp = (n: number) => Math.max(0, Math.min(255, Math.round(n + delta)));
  return (
    "#" +
    [clamp(r), clamp(g), clamp(b)]
      .map((n) => n.toString(16).padStart(2, "0"))
      .join("")
  );
}

export function buildTokensFromCustom(custom: CustomThemeColors): PaletteTokens {
  const isDarkBg = relativeLuminance(custom.background) < 0.35;
  return {
    bg: custom.background,
    surface: custom.surface,
    surfaceElevated: adjustHex(custom.surface, isDarkBg ? 12 : -10),
    border: adjustHex(custom.surface, isDarkBg ? 32 : -28),
    primary: custom.primary,
    accent: custom.accent,
    text: isDarkBg ? "#F4F5FA" : "#11162B",
    muted: isDarkBg ? "#9CA3B8" : "#4E5974",
    present: isDarkBg ? "#34D399" : "#059669",
    exemption: isDarkBg ? "#FBBF24" : "#D97706",
    absent: isDarkBg ? "#FB7185" : "#E11D48",
  };
}

export function resolvePaletteTokens(
  prefs: UserPreferences,
  resolvedDark: boolean
): PaletteTokens {
  if (prefs.palette === "custom") {
    return buildTokensFromCustom(prefs.customColors);
  }
  const found =
    THEME_PALETTES.find((p) => p.id === prefs.palette) ?? THEME_PALETTES[0];
  return resolvedDark ? found.dark : found.light;
}
