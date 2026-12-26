"use client";

import dynamic from "next/dynamic";
import { usePreferences } from "@/context/PreferencesContext";

const LazyAurora = dynamic(() => import("@/components/reactbits/Aurora"), {
  ssr: false,
  loading: () => null,
});

/**
 * Single subtle animated background across the app (React Bits Aurora),
 * lazy-loaded client-side, theme-colored, and automatically paused/disabled
 * when animation level is reduced/off so mid-range phones stay smooth.
 */
export function AmbientBackground({ intensity = 0.28 }: { intensity?: number }) {
  const { tokens, resolvedDark, effectiveAnimation } = usePreferences();

  if (effectiveAnimation !== "full") {
    return (
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-0"
        style={{
          background: `radial-gradient(ellipse 80% 45% at 50% -10%, rgba(var(--ec-primary-rgb), ${
            resolvedDark ? 0.14 : 0.08
          }), transparent 70%)`,
        }}
      />
    );
  }

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-x-0 top-0 h-[42vh] z-0 overflow-hidden"
    >
      <LazyAurora
        colorStops={[tokens.primary, tokens.accent, tokens.primary]}
        amplitude={0.85}
        blend={0.65}
        speed={0.45}
        opacity={resolvedDark ? intensity : intensity * 0.65}
        lightMode={!resolvedDark}
        mouseInteraction={false}
        dpr={1}
        className="w-full h-full"
      />
      <div
        className="absolute inset-0"
        style={{
          background: "linear-gradient(180deg, transparent 0%, var(--ec-bg) 96%)",
        }}
      />
    </div>
  );
}
