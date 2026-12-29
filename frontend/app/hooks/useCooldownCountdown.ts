"use client";

import { useEffect, useState } from "react";
import { computeRemainingCooldownSeconds } from "~/lib/sync-status";

/**
 * Tracks a live server-enforced sync cooldown countdown in seconds.
 * Computes remaining seconds from server-supplied `untilIso` (falling back to
 * `remainingSeconds` if `untilIso` is absent) and ticks every 1s via interval.
 */
export function useCooldownCountdown(
  remainingSeconds?: number | null,
  untilIso?: string | null
): number {
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [fallbackSeed, setFallbackSeed] = useState<{
    rawSeconds: number;
    deadlineMs: number;
  } | null>(() => {
    if (!untilIso && typeof remainingSeconds === "number" && remainingSeconds > 0) {
      return { rawSeconds: remainingSeconds, deadlineMs: Date.now() + remainingSeconds * 1000 };
    }
    return null;
  });

  if (!untilIso && typeof remainingSeconds === "number" && remainingSeconds > 0) {
    if (!fallbackSeed || fallbackSeed.rawSeconds !== remainingSeconds) {
      setFallbackSeed({
        rawSeconds: remainingSeconds,
        deadlineMs: nowMs + remainingSeconds * 1000,
      });
    }
  } else if (fallbackSeed !== null) {
    setFallbackSeed(null);
  }

  const secondsLeft = untilIso
    ? computeRemainingCooldownSeconds(untilIso, nowMs)
    : fallbackSeed
      ? Math.max(0, Math.ceil((fallbackSeed.deadlineMs - nowMs) / 1000))
      : 0;

  const active = secondsLeft > 0;

  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [active]);

  return secondsLeft;
}
