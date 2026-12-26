import { describe, expect, it } from "vitest";
import {
  POPUP_TIMINGS,
  SHEET_SWIPE_CLOSE_OFFSET,
  SHEET_SWIPE_CLOSE_VELOCITY,
  computeDropdownGeometry,
  computeOriginFromAnchor,
  getOriginForPlacement,
  getPopupMotionSpec,
  shouldDismissSheetOnDrag,
  type PopupVariantKind,
} from "~/lib/popup-motion";

const ALL_KINDS: PopupVariantKind[] = [
  "backdrop",
  "modal",
  "sheet",
  "popover",
  "dropdown",
  "tooltip",
  "toast",
];

const ALLOWED_ANIMATED_KEYS = new Set(["opacity", "scale", "x", "y", "transition"]);

describe("shared popup motion presets", () => {
  it("uses 200-250ms open and 150-200ms close durations in full animation mode", () => {
    for (const kind of ALL_KINDS) {
      const spec = getPopupMotionSpec(kind, "full");
      expect(spec.openDuration).toBeGreaterThanOrEqual(0.2);
      expect(spec.openDuration).toBeLessThanOrEqual(0.25);
      expect(spec.closeDuration).toBeGreaterThanOrEqual(0.15);
      expect(spec.closeDuration).toBeLessThanOrEqual(0.2);
      expect(POPUP_TIMINGS[kind].open).toBe(spec.openDuration);
      expect(POPUP_TIMINGS[kind].close).toBe(spec.closeDuration);
    }
  });

  it("only animates transform (scale/x/y) and opacity properties", () => {
    for (const level of ["full", "reduced", "off"] as const) {
      for (const kind of ALL_KINDS) {
        const spec = getPopupMotionSpec(kind, level);
        for (const phase of [spec.initial, spec.animate, spec.exit]) {
          for (const key of Object.keys(phase)) {
            expect(ALLOWED_ANIMATED_KEYS.has(key)).toBe(true);
          }
        }
      }
    }
  });

  it("scales desktop modals from 95% to 100% with fade", () => {
    const spec = getPopupMotionSpec("modal", "full");
    expect(spec.initial).toMatchObject({ opacity: 0, scale: 0.95 });
    expect(spec.animate).toMatchObject({ opacity: 1, scale: 1 });
    expect(spec.exit).toMatchObject({ opacity: 0, scale: 0.95 });
  });

  it("slides mobile sheets from bottom (100% -> 0 -> 100%)", () => {
    const spec = getPopupMotionSpec("sheet", "full");
    expect(spec.initial).toMatchObject({ y: "100%" });
    expect(spec.animate).toMatchObject({ y: 0 });
    expect(spec.exit).toMatchObject({ y: "100%" });
  });

  it("uses opacity-only fade with shorter duration in reduced motion mode", () => {
    for (const kind of ALL_KINDS) {
      const spec = getPopupMotionSpec(kind, "reduced");
      expect(spec.initial).toEqual({ opacity: 0 });
      expect(spec.animate).toMatchObject({ opacity: 1 });
      expect(spec.exit).toMatchObject({ opacity: 0 });
      expect(spec.openDuration).toBeLessThan(0.15);
      expect(spec.closeDuration).toBeLessThanOrEqual(0.12);
    }
  });

  it("disables all durations in off mode", () => {
    for (const kind of ALL_KINDS) {
      const spec = getPopupMotionSpec(kind, "off");
      expect(spec.openDuration).toBe(0);
      expect(spec.closeDuration).toBe(0);
    }
  });
});

describe("popup origin & positioning helpers", () => {
  it("computes transform-origin toward trigger cell for desktop popover", () => {
    const topLeftOrigin = computeOriginFromAnchor(
      { top: 120, left: 100, width: 80, height: 80 },
      1440,
      900,
      512,
      460
    );
    expect(topLeftOrigin).toBe("0% 0%");

    const centerOrigin = computeOriginFromAnchor(
      { top: 410, left: 680, width: 80, height: 80 },
      1440,
      900,
      512,
      460
    );
    expect(centerOrigin).toBe("50% 50%");

    expect(computeOriginFromAnchor(null, 1440, 900)).toBe("50% 50%");
  });

  it("maps placements to matching transform-origins", () => {
    expect(getOriginForPlacement("bottom")).toBe("top center");
    expect(getOriginForPlacement("top")).toBe("bottom center");
    expect(getOriginForPlacement("right")).toBe("left center");
    expect(getOriginForPlacement("left")).toBe("right center");
  });

  it("positions dropdown below when space permits and flips above near bottom edge", () => {
    const below = computeDropdownGeometry(
      { top: 200, left: 100, width: 180, height: 40 },
      1440,
      900,
      200
    );
    expect(below.placement).toBe("bottom");
    expect(below.top).toBe(246);
    expect(below.transformOrigin.endsWith("0%")).toBe(true);

    const above = computeDropdownGeometry(
      { top: 820, left: 100, width: 180, height: 40 },
      1440,
      900,
      200
    );
    expect(above.placement).toBe("top");
    expect(above.transformOrigin.endsWith("100%")).toBe(true);
  });

  it("clamps dropdown horizontally on narrow 390px mobile viewports", () => {
    const geom = computeDropdownGeometry(
      { top: 300, left: 320, width: 90, height: 36 },
      390,
      844,
      180,
      160
    );
    expect(geom.left + geom.width).toBeLessThanOrEqual(382);
    expect(geom.left).toBeGreaterThanOrEqual(8);
  });

  it("evaluates mobile sheet swipe-down dismissal threshold", () => {
    expect(shouldDismissSheetOnDrag(SHEET_SWIPE_CLOSE_OFFSET + 1, 0)).toBe(true);
    expect(shouldDismissSheetOnDrag(30, SHEET_SWIPE_CLOSE_VELOCITY + 50)).toBe(true);
    expect(shouldDismissSheetOnDrag(40, 100)).toBe(false);
    expect(shouldDismissSheetOnDrag(10, 600)).toBe(false);
  });
});
