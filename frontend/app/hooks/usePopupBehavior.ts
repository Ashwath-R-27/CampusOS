"use client";

import { useEffect, useId, useRef, useSyncExternalStore } from "react";

const FOCUSABLE_SELECTOR = [
  'a[href]:not([tabindex="-1"])',
  'area[href]:not([tabindex="-1"])',
  'button:not([disabled]):not([tabindex="-1"])',
  'input:not([disabled]):not([type="hidden"]):not([tabindex="-1"])',
  'select:not([disabled]):not([tabindex="-1"])',
  'textarea:not([disabled]):not([tabindex="-1"])',
  'iframe:not([tabindex="-1"])',
  '[tabindex]:not([tabindex="-1"])',
  '[contenteditable="true"]:not([tabindex="-1"])',
].join(", ");

// ------------------------------------------------------------------
// Global Activator Tracker (preserves trigger element even when a dialog uses autoFocus)
// ------------------------------------------------------------------

let activatorTrackingReady = false;
let recentActivators: HTMLElement[] = [];

function recordActivator(el: HTMLElement | null): void {
  if (!el || el === document.body || el === document.documentElement) return;
  recentActivators = [el, ...recentActivators.filter((x) => x !== el)].slice(0, 6);
}

function ensureActivatorTracking(): void {
  if (activatorTrackingReady || typeof document === "undefined") return;
  activatorTrackingReady = true;

  document.addEventListener(
    "focusin",
    (e) => {
      if (e.target instanceof HTMLElement) {
        recordActivator(e.target);
      }
    },
    true
  );

  document.addEventListener(
    "pointerdown",
    (e) => {
      const target = e.target instanceof HTMLElement ? e.target : null;
      const interactive = target?.closest<HTMLElement>(
        'button:not([disabled]), a[href], [role="button"], [role="combobox"], [tabindex]:not([tabindex="-1"])'
      );
      if (interactive) {
        recordActivator(interactive);
      }
    },
    true
  );
}

// ------------------------------------------------------------------
// Global Modal/Sheet Stack (ensures Escape & focus trap apply only to topmost dialog)
// ------------------------------------------------------------------

const dialogStack: string[] = [];

function pushDialog(id: string): void {
  const idx = dialogStack.indexOf(id);
  if (idx !== -1) dialogStack.splice(idx, 1);
  dialogStack.push(id);
}

function removeDialog(id: string): void {
  const idx = dialogStack.indexOf(id);
  if (idx !== -1) dialogStack.splice(idx, 1);
}

function isTopDialog(id: string): boolean {
  return dialogStack.length > 0 && dialogStack[dialogStack.length - 1] === id;
}

// ------------------------------------------------------------------
// Ref-Counted Background Scroll Lock (handles both body AND dashboard <main>)
// ------------------------------------------------------------------

interface SavedScrollState {
  bodyOverflow: string;
  bodyPaddingRight: string;
  htmlOverflow: string;
  containers: Array<{ el: HTMLElement; overflowY: string }>;
}

let scrollLockCount = 0;
let savedScrollState: SavedScrollState | null = null;

function acquireScrollLock(): void {
  if (typeof document === "undefined" || typeof window === "undefined") return;
  scrollLockCount += 1;
  if (scrollLockCount > 1) return;

  const docEl = document.documentElement;
  const body = document.body;
  const scrollbarWidth = window.innerWidth - docEl.clientWidth;

  const containers: Array<{ el: HTMLElement; overflowY: string }> = [];
  document
    .querySelectorAll<HTMLElement>("[data-ec-scroll-container]")
    .forEach((el) => {
      containers.push({ el, overflowY: el.style.overflowY });
      el.style.overflowY = "hidden";
    });

  savedScrollState = {
    bodyOverflow: body.style.overflow,
    bodyPaddingRight: body.style.paddingRight,
    htmlOverflow: docEl.style.overflow,
    containers,
  };

  body.style.overflow = "hidden";
  docEl.style.overflow = "hidden";
  if (scrollbarWidth > 0) {
    const computedRight = parseFloat(window.getComputedStyle(body).paddingRight) || 0;
    body.style.paddingRight = `${computedRight + scrollbarWidth}px`;
  }
}

function releaseScrollLock(): void {
  if (typeof document === "undefined") return;
  scrollLockCount = Math.max(0, scrollLockCount - 1);
  if (scrollLockCount > 0 || !savedScrollState) return;

  const state = savedScrollState;
  savedScrollState = null;

  document.body.style.overflow = state.bodyOverflow;
  document.body.style.paddingRight = state.bodyPaddingRight;
  document.documentElement.style.overflow = state.htmlOverflow;
  for (const item of state.containers) {
    item.el.style.overflowY = item.overflowY;
  }
}

export function getActiveScrollLockCount(): number {
  return scrollLockCount;
}

// ------------------------------------------------------------------
// Media query & Hydration-safe mount hooks
// ------------------------------------------------------------------

const emptySubscribe = () => () => {};

export function useIsClient(): boolean {
  useEffect(() => {
    ensureActivatorTracking();
  }, []);

  return useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
}

export function useMediaQuery(query: string, serverFallback = false): boolean {
  return useSyncExternalStore(
    (cb) => {
      if (typeof window === "undefined") return () => {};
      const mq = window.matchMedia(query);
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => (typeof window !== "undefined" ? window.matchMedia(query).matches : serverFallback),
    () => serverFallback
  );
}

export function useIsMobileViewport(breakpointPx = 640): boolean {
  return useMediaQuery(`(max-width: ${breakpointPx - 1}px)`, false);
}

// ------------------------------------------------------------------
// Focusable elements helper
// ------------------------------------------------------------------

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const nodes = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
  return nodes.filter((el) => {
    if (el.hasAttribute("disabled")) return false;
    if (el.getAttribute("aria-hidden") === "true") return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    if (el.offsetParent === null && style.position !== "fixed") return false;
    return true;
  });
}

// ------------------------------------------------------------------
// Shared Dialog Accessibility Hook
// (Escape, Focus Trap, Focus Return, Background Scroll Lock)
// ------------------------------------------------------------------

interface UseDialogAccessibilityOptions {
  open: boolean;
  onClose: () => void;
  containerRef: React.RefObject<HTMLElement | null>;
  lockScroll?: boolean;
  closeOnEscape?: boolean;
  trapFocus?: boolean;
  restoreFocus?: boolean;
}

export function useDialogAccessibility({
  open,
  onClose,
  containerRef,
  lockScroll = true,
  closeOnEscape = true,
  trapFocus = true,
  restoreFocus = true,
}: UseDialogAccessibilityOptions): void {
  const dialogId = useId();
  const onCloseRef = useRef(onClose);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    onCloseRef.current = onClose;
  });

  useEffect(() => {
    ensureActivatorTracking();
    if (!open) return;

    pushDialog(dialogId);
    if (lockScroll) acquireScrollLock();

    const container = containerRef.current;
    const activeEl = document.activeElement;
    if (
      activeEl instanceof HTMLElement &&
      activeEl !== document.body &&
      (!container || !container.contains(activeEl))
    ) {
      previousFocusRef.current = activeEl;
    } else {
      previousFocusRef.current =
        recentActivators.find(
          (el) => el.isConnected && (!container || !container.contains(el))
        ) ?? null;
    }

    // Focus inside the dialog once rendered (preserving any child autoFocus)
    const rafId = window.requestAnimationFrame(() => {
      const container = containerRef.current;
      if (!container || !isTopDialog(dialogId)) return;
      if (container.contains(document.activeElement)) return;
      const focusables = getFocusableElements(container);
      if (focusables.length > 0) {
        focusables[0].focus({ preventScroll: true });
      } else {
        container.focus({ preventScroll: true });
      }
    });

    const handleKeyDown = (e: KeyboardEvent) => {
      if (!isTopDialog(dialogId)) return;

      if (e.key === "Escape" && closeOnEscape) {
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        return;
      }

      if (e.key === "Tab" && trapFocus) {
        const container = containerRef.current;
        if (!container) return;

        const focusables = getFocusableElements(container);
        if (focusables.length === 0) {
          e.preventDefault();
          container.focus({ preventScroll: true });
          return;
        }

        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const current = document.activeElement as HTMLElement | null;

        if (e.shiftKey) {
          if (!current || current === first || !container.contains(current)) {
            e.preventDefault();
            last.focus({ preventScroll: true });
          }
        } else {
          if (!current || current === last || !container.contains(current)) {
            e.preventDefault();
            first.focus({ preventScroll: true });
          }
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown, true);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener("keydown", handleKeyDown, true);
      removeDialog(dialogId);
      if (lockScroll) releaseScrollLock();

      if (restoreFocus) {
        const prev = previousFocusRef.current;
        previousFocusRef.current = null;
        if (prev && prev.isConnected) {
          window.requestAnimationFrame(() => {
            if (prev.isConnected) {
              prev.focus({ preventScroll: true });
            }
          });
        }
      }
    };
  }, [open, dialogId, containerRef, lockScroll, closeOnEscape, trapFocus, restoreFocus]);
}
