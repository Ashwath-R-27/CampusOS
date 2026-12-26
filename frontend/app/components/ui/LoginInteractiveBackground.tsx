"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { usePreferences } from "@/context/PreferencesContext";

const LazyAurora = dynamic(() => import("@/components/reactbits/Aurora"), {
  ssr: false,
  loading: () => null,
});

function useCompactPointerDevice(): boolean {
  return useSyncExternalStore(
    (cb) => {
      if (typeof window === "undefined") return () => {};
      const mq = window.matchMedia("(max-width: 767px), (pointer: coarse)");
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () =>
      typeof window !== "undefined"
        ? window.matchMedia("(max-width: 767px), (pointer: coarse)").matches
        : false,
    () => false
  );
}

/**
 * Interactive login backdrop powered by React Bits Aurora + a synchronized
 * theme-colored pointer/touch glow.
 *
 * - Lazy-loaded client-side only (`ssr: false`).
 * - Reacts smoothly to both mouse and touch input.
 * - Pauses both WebGL and cursor-glow animation frames when the tab is hidden.
 * - Uses fewer layers, lower DPR, and a lighter touch halo on phones.
 * - Renders a static theme gradient when reduced motion or reduced/off animations are active.
 * - Completely non-interactive (`pointer-events-none`) so the login form stays clickable & readable.
 */
export function LoginInteractiveBackground() {
  const { tokens, resolvedDark, effectiveAnimation } = usePreferences();
  const isCompact = useCompactPointerDevice();
  const glowRef = useRef<HTMLDivElement>(null);

  const animate = effectiveAnimation === "full";

  useEffect(() => {
    const el = glowRef.current;
    if (!animate || !el || typeof window === "undefined") return undefined;

    let raf = 0;
    let active = false;
    let currentX = window.innerWidth * 0.5;
    let currentY = window.innerHeight * 0.35;
    let targetX = currentX;
    let targetY = currentY;
    let currentOpacity = 0;
    let targetOpacity = 0;
    let lastTime = 0;

    const maxOpacity = resolvedDark ? (isCompact ? 0.55 : 0.72) : isCompact ? 0.38 : 0.52;

    const applyStyle = () => {
      el.style.transform = `translate3d(${currentX.toFixed(1)}px, ${currentY.toFixed(1)}px, 0) translate(-50%, -50%)`;
      el.style.opacity = currentOpacity.toFixed(3);
    };

    const tick = (now: number) => {
      raf = 0;
      if (document.hidden) {
        lastTime = 0;
        return;
      }
      const dt = lastTime ? Math.min(0.05, Math.max(0.004, (now - lastTime) / 1000)) : 1 / 60;
      lastTime = now;

      const posEase = 1 - Math.exp(-dt / 0.14);
      const opEase = 1 - Math.exp(-dt / (active ? 0.18 : 0.45));

      currentX += (targetX - currentX) * posEase;
      currentY += (targetY - currentY) * posEase;
      currentOpacity += (targetOpacity - currentOpacity) * opEase;

      applyStyle();

      const dx = Math.abs(targetX - currentX);
      const dy = Math.abs(targetY - currentY);
      const dop = Math.abs(targetOpacity - currentOpacity);
      if (dx > 0.4 || dy > 0.4 || dop > 0.004) {
        raf = requestAnimationFrame(tick);
      } else {
        currentX = targetX;
        currentY = targetY;
        currentOpacity = targetOpacity;
        applyStyle();
        lastTime = 0;
      }
    };

    const wake = () => {
      if (!raf && !document.hidden) {
        raf = requestAnimationFrame(tick);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!active) {
        currentX = e.clientX;
        currentY = e.clientY;
      }
      targetX = e.clientX;
      targetY = e.clientY;
      active = true;
      targetOpacity = maxOpacity;
      wake();
    };

    const onPointerDown = (e: PointerEvent) => {
      currentX = e.clientX;
      currentY = e.clientY;
      targetX = e.clientX;
      targetY = e.clientY;
      active = true;
      targetOpacity = maxOpacity;
      wake();
    };

    const onPointerUp = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") {
        active = false;
        targetOpacity = 0;
        wake();
      }
    };

    const onPointerLeave = () => {
      active = false;
      targetOpacity = 0;
      wake();
    };

    const onVisibilityChange = () => {
      if (document.hidden) {
        if (raf) {
          cancelAnimationFrame(raf);
          raf = 0;
        }
        lastTime = 0;
      } else if (active || currentOpacity > 0.005) {
        lastTime = 0;
        wake();
      }
    };

    applyStyle();
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerdown", onPointerDown, { passive: true });
    window.addEventListener("pointerup", onPointerUp, { passive: true });
    window.addEventListener("pointercancel", onPointerUp, { passive: true });
    document.documentElement.addEventListener("pointerleave", onPointerLeave);
    document.addEventListener("visibilitychange", onVisibilityChange);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
      document.documentElement.removeEventListener("pointerleave", onPointerLeave);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [animate, isCompact, resolvedDark]);

  if (!animate) {
    return (
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-0 overflow-hidden"
        style={{
          background: `radial-gradient(ellipse 85% 55% at 22% 10%, rgba(var(--ec-primary-rgb), ${
            resolvedDark ? 0.2 : 0.11
          }), transparent 65%), radial-gradient(ellipse 70% 50% at 82% 85%, rgba(var(--ec-accent-rgb), ${
            resolvedDark ? 0.14 : 0.09
          }), transparent 65%)`,
        }}
      />
    );
  }

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden"
    >
      {/* Lazy-loaded React Bits Aurora (interactive with mouse & touch, pauses when tab is hidden) */}
      <div className="absolute inset-0">
        <LazyAurora
          colorStops={[tokens.primary, tokens.accent, tokens.primary]}
          amplitude={isCompact ? 0.72 : 1.05}
          blend={isCompact ? 0.58 : 0.65}
          speed={isCompact ? 0.36 : 0.52}
          height={isCompact ? 0.48 : 0.58}
          scale={isCompact ? 0.9 : 1.05}
          glow={isCompact ? 0.45 : 0.72}
          layers={isCompact ? 1 : 2}
          mouseInteraction={true}
          intro={true}
          opacity={resolvedDark ? (isCompact ? 0.42 : 0.56) : isCompact ? 0.3 : 0.42}
          lightMode={!resolvedDark}
          dpr={isCompact ? 0.85 : 1.25}
          className="w-full h-full"
        />
      </div>

      {/* Synchronized pointer / touch cursor glow using theme primary & accent colors */}
      <div
        ref={glowRef}
        className="absolute top-0 left-0 rounded-full will-change-transform"
        style={{
          width: isCompact ? "300px" : "540px",
          height: isCompact ? "300px" : "540px",
          opacity: 0,
          background: isCompact
            ? `radial-gradient(circle, rgba(var(--ec-primary-rgb), ${
                resolvedDark ? 0.24 : 0.16
              }) 0%, rgba(var(--ec-accent-rgb), ${
                resolvedDark ? 0.12 : 0.08
              }) 42%, transparent 72%)`
            : `radial-gradient(circle, rgba(var(--ec-primary-rgb), ${
                resolvedDark ? 0.26 : 0.18
              }) 0%, rgba(var(--ec-accent-rgb), ${
                resolvedDark ? 0.16 : 0.1
              }) 38%, transparent 72%)`,
          filter: isCompact ? "blur(18px)" : "blur(28px)",
        }}
      />

      {/* Soft readability vignette so hero copy and login form remain crisp in light & dark themes */}
      <div
        className="absolute inset-0"
        style={{
          background: resolvedDark
            ? "radial-gradient(ellipse 95% 85% at 50% 52%, transparent 18%, color-mix(in srgb, var(--ec-bg) 82%, transparent) 100%), linear-gradient(180deg, transparent 0%, color-mix(in srgb, var(--ec-bg) 78%, transparent) 78%, var(--ec-bg) 100%)"
            : "radial-gradient(ellipse 95% 85% at 50% 52%, transparent 15%, color-mix(in srgb, var(--ec-bg) 76%, transparent) 100%), linear-gradient(180deg, transparent 0%, color-mix(in srgb, var(--ec-bg) 72%, transparent) 80%, var(--ec-bg) 100%)",
        }}
      />
    </div>
  );
}
