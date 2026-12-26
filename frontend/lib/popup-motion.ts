import type { TargetAndTransition, Transition } from "motion/react";
import type { AnimationLevel } from "~/types";

export type PopupVariantKind =
  | "backdrop"
  | "modal"
  | "sheet"
  | "popover"
  | "dropdown"
  | "tooltip"
  | "toast";

export type PopupPlacement = "top" | "bottom" | "left" | "right";

export interface AnchorRect {
  top: number;
  left: number;
  width: number;
  height: number;
}

export interface PopupMotionSpec {
  initial: TargetAndTransition;
  animate: TargetAndTransition;
  exit: TargetAndTransition;
  /** Duration in seconds for opening (used for testing & inspection) */
  openDuration: number;
  /** Duration in seconds for closing (used for testing & inspection) */
  closeDuration: number;
}

/**
 * Shared cubic-bezier curves across every CampusOS pop-up.
 * Open feels responsive and decisive (200-240ms); close exits cleanly (150-180ms).
 */
export const POPUP_EASE_OPEN: [number, number, number, number] = [0.16, 1, 0.3, 1];
export const POPUP_EASE_CLOSE: [number, number, number, number] = [0.4, 0, 0.2, 1];
export const SHEET_EASE_OPEN: [number, number, number, number] = [0.22, 1, 0.36, 1];
export const SHEET_EASE_CLOSE: [number, number, number, number] = [0.4, 0, 0.2, 1];

export const POPUP_TIMINGS: Record<
  PopupVariantKind,
  { open: number; close: number; reducedOpen: number; reducedClose: number }
> = {
  backdrop: { open: 0.22, close: 0.17, reducedOpen: 0.12, reducedClose: 0.1 },
  modal: { open: 0.22, close: 0.17, reducedOpen: 0.12, reducedClose: 0.1 },
  sheet: { open: 0.24, close: 0.18, reducedOpen: 0.12, reducedClose: 0.1 },
  popover: { open: 0.22, close: 0.16, reducedOpen: 0.12, reducedClose: 0.1 },
  dropdown: { open: 0.21, close: 0.16, reducedOpen: 0.12, reducedClose: 0.1 },
  tooltip: { open: 0.2, close: 0.15, reducedOpen: 0.11, reducedClose: 0.09 },
  toast: { open: 0.22, close: 0.16, reducedOpen: 0.12, reducedClose: 0.1 },
};

/** Swipe-down dismissal thresholds for mobile bottom sheets */
export const SHEET_SWIPE_CLOSE_OFFSET = 80; // px
export const SHEET_SWIPE_CLOSE_VELOCITY = 420; // px/s

/**
 * Shared transform-and-opacity-only animation generator for every pop-up in CampusOS.
 * Respects both Settings animation level ("full" | "reduced" | "off") and OS reduced motion.
 */
export function getPopupMotionSpec(
  kind: PopupVariantKind,
  animationLevel: AnimationLevel,
  options?: { placement?: PopupPlacement }
): PopupMotionSpec {
  const timing = POPUP_TIMINGS[kind];
  const placement = options?.placement ?? "bottom";

  if (animationLevel === "off") {
    const instant: Transition = { duration: 0 };
    return {
      initial: { opacity: 1, scale: 1, x: 0, y: 0 },
      animate: { opacity: 1, scale: 1, x: 0, y: 0, transition: instant },
      exit: { opacity: 0, transition: instant },
      openDuration: 0,
      closeDuration: 0,
    };
  }

  if (animationLevel === "reduced") {
    const openT: Transition = { duration: timing.reducedOpen, ease: "easeOut" };
    const closeT: Transition = { duration: timing.reducedClose, ease: "easeIn" };
    return {
      initial: { opacity: 0 },
      animate: { opacity: 1, transition: openT },
      exit: { opacity: 0, transition: closeT },
      openDuration: timing.reducedOpen,
      closeDuration: timing.reducedClose,
    };
  }

  const openEase = kind === "sheet" ? SHEET_EASE_OPEN : POPUP_EASE_OPEN;
  const closeEase = kind === "sheet" ? SHEET_EASE_CLOSE : POPUP_EASE_CLOSE;
  const openT: Transition = { duration: timing.open, ease: openEase };
  const closeT: Transition = { duration: timing.close, ease: closeEase };

  switch (kind) {
    case "backdrop":
      return {
        initial: { opacity: 0 },
        animate: { opacity: 1, transition: openT },
        exit: { opacity: 0, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };

    case "modal":
      return {
        initial: { opacity: 0, scale: 0.95 },
        animate: { opacity: 1, scale: 1, transition: openT },
        exit: { opacity: 0, scale: 0.95, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };

    case "sheet":
      return {
        initial: { y: "100%", opacity: 1 },
        animate: { y: 0, opacity: 1, transition: openT },
        exit: { y: "100%", opacity: 1, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };

    case "popover":
      return {
        initial: { opacity: 0, scale: 0.92 },
        animate: { opacity: 1, scale: 1, transition: openT },
        exit: { opacity: 0, scale: 0.94, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };

    case "dropdown": {
      const yOffset = placement === "top" ? 4 : -4;
      const yExit = placement === "top" ? 3 : -3;
      return {
        initial: { opacity: 0, scale: 0.93, y: yOffset },
        animate: { opacity: 1, scale: 1, y: 0, transition: openT },
        exit: { opacity: 0, scale: 0.95, y: yExit, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };
    }

    case "tooltip": {
      const offset =
        placement === "right"
          ? { x: -4, y: 0 }
          : placement === "left"
            ? { x: 4, y: 0 }
            : placement === "top"
              ? { x: 0, y: 4 }
              : { x: 0, y: -4 };
      return {
        initial: { opacity: 0, scale: 0.94, ...offset },
        animate: { opacity: 1, scale: 1, x: 0, y: 0, transition: openT },
        exit: { opacity: 0, scale: 0.95, ...offset, transition: closeT },
        openDuration: timing.open,
        closeDuration: timing.close,
      };
    }

    case "toast":
      return {
        initial: { opacity: 0, scale: 0.95, y: placement === "top" ? -10 : 10 },
        animate: { opacity: 1, scale: 1, y: 0, transition: openT },
        exit: {
          opacity: 0,
          scale: 0.96,
          y: placement === "top" ? -8 : 8,
          transition: closeT,
        },
        openDuration: timing.open,
        closeDuration: timing.close,
      };
  }
}

/**
 * Resolve CSS transform-origin string from a trigger's placement relative to the pop-up.
 */
export function getOriginForPlacement(placement: PopupPlacement): string {
  switch (placement) {
    case "top":
      return "bottom center";
    case "bottom":
      return "top center";
    case "left":
      return "right center";
    case "right":
      return "left center";
  }
}

/**
 * Compute a CSS transform-origin ("X% Y%") on a centered overlay panel so scaling
 * grows cleanly from the direction of the trigger element (e.g., clicked calendar date cell).
 */
export function computeOriginFromAnchor(
  anchor: AnchorRect | null | undefined,
  viewportWidth: number,
  viewportHeight: number,
  panelWidth = 512,
  panelHeight = 460
): string {
  if (!anchor || viewportWidth <= 0 || viewportHeight <= 0) {
    return "50% 50%";
  }
  const safePanelW = Math.min(panelWidth, Math.max(1, viewportWidth - 32));
  const safePanelH = Math.min(panelHeight, Math.max(1, viewportHeight - 32));
  const anchorCenterX = anchor.left + anchor.width / 2;
  const anchorCenterY = anchor.top + anchor.height / 2;
  const panelLeft = (viewportWidth - safePanelW) / 2;
  const panelTop = (viewportHeight - safePanelH) / 2;

  const pctX = Math.round(((anchorCenterX - panelLeft) / safePanelW) * 100);
  const pctY = Math.round(((anchorCenterY - panelTop) / safePanelH) * 100);
  const clampedX = Math.min(100, Math.max(0, pctX));
  const clampedY = Math.min(100, Math.max(0, pctY));
  return `${clampedX}% ${clampedY}%`;
}

export interface DropdownGeometry {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
  placement: "top" | "bottom";
  transformOrigin: string;
}

/**
 * Position a portaled dropdown listbox anchored to its trigger button,
 * flipping above the trigger when near the bottom viewport edge and clamping horizontally.
 */
export function computeDropdownGeometry(
  trigger: AnchorRect,
  viewportWidth: number,
  viewportHeight: number,
  estimatedHeight = 240,
  minWidth?: number
): DropdownGeometry {
  const margin = 8;
  const gap = 6;
  const width = Math.min(
    Math.max(trigger.width, minWidth ?? trigger.width),
    Math.max(120, viewportWidth - margin * 2)
  );
  const left = Math.min(
    Math.max(trigger.left, margin),
    Math.max(margin, viewportWidth - width - margin)
  );

  const spaceBelow = Math.max(0, viewportHeight - (trigger.top + trigger.height) - gap - margin);
  const spaceAbove = Math.max(0, trigger.top - gap - margin);
  const preferBelow =
    spaceBelow >= Math.min(estimatedHeight, 220) || spaceBelow >= spaceAbove;

  const placement: "top" | "bottom" = preferBelow ? "bottom" : "top";
  const maxHeight = Math.max(110, Math.min(280, preferBelow ? spaceBelow : spaceAbove));

  const triggerCenterX = trigger.left + trigger.width / 2;
  const originPctX = Math.min(
    90,
    Math.max(10, Math.round(((triggerCenterX - left) / Math.max(1, width)) * 100))
  );

  const top =
    placement === "bottom"
      ? trigger.top + trigger.height + gap
      : Math.max(margin, trigger.top - gap - Math.min(estimatedHeight, maxHeight));

  return {
    top,
    left,
    width,
    maxHeight,
    placement,
    transformOrigin: `${originPctX}% ${placement === "bottom" ? "0%" : "100%"}`,
  };
}

/**
 * Determine whether a bottom-sheet swipe-down gesture should dismiss the sheet.
 */
export function shouldDismissSheetOnDrag(offsetY: number, velocityY: number): boolean {
  return offsetY > SHEET_SWIPE_CLOSE_OFFSET || (offsetY > 24 && velocityY > SHEET_SWIPE_CLOSE_VELOCITY);
}
