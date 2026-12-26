"use client";

import React, {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import {
  AnimatePresence,
  motion,
  useDragControls,
  useIsPresent,
  type PanInfo,
} from "motion/react";
import { AlertTriangle, Check, ChevronDown, X } from "lucide-react";
import {
  type AnchorRect,
  type DropdownGeometry,
  type PopupPlacement,
  computeDropdownGeometry,
  computeOriginFromAnchor,
  getOriginForPlacement,
  getPopupMotionSpec,
  shouldDismissSheetOnDrag,
} from "~/lib/popup-motion";
import { usePreferences } from "@/context/PreferencesContext";
import {
  useDialogAccessibility,
  useIsClient,
  useIsMobileViewport,
} from "@/hooks/usePopupBehavior";

// ------------------------------------------------------------------
// AnimatedDialog — Shared Modal, Desktop Popover & Mobile Bottom Sheet
// ------------------------------------------------------------------

export interface AnimatedDialogProps {
  open: boolean;
  onClose: () => void;
  ariaLabel: string;
  /** Desktop visual animation: centered modal (scale 95->100%) or anchored popover (grows from trigger) */
  desktopVariant?: "modal" | "popover";
  /** When true, switches to bottom-sheet slide-up + swipe-down on mobile viewports */
  mobileSheet?: boolean;
  /** Viewport width threshold below which mobileSheet activates (default 640px = Tailwind sm) */
  mobileBreakpoint?: number;
  /** Force sheet behavior at all viewports where the component is visible (e.g., mobile More menu) */
  alwaysSheet?: boolean;
  /** Trigger element rect so desktop popover grows from the clicked element */
  anchorRect?: AnchorRect | null;
  /** Approximate panel size for accurate popover transform-origin calculation */
  panelSizeHint?: { width: number; height: number };
  /** Show grab handle pill at top of mobile bottom sheet */
  showMobileHandle?: boolean;
  /** Backdrop tint class (default "bg-black/70") */
  backdropClassName?: string;
  /** Outer fixed wrapper classes (e.g., "min-[850px]:hidden") */
  overlayClassName?: string;
  /** Alignment & padding classes on the positioner container */
  positionerClassName?: string;
  /** Dialog surface styling classes */
  panelClassName?: string;
  /** z-index utility class (default "z-50") */
  zIndexClass?: string;
  /** Close when clicking backdrop outside the dialog (default true) */
  closeOnOutsideClick?: boolean;
  /** Lock background scroll while open (default true) */
  lockScroll?: boolean;
  children: React.ReactNode;
}

interface DialogLayerInnerProps {
  open: boolean;
  onClose: () => void;
  ariaLabel: string;
  isSheet: boolean;
  desktopVariant: "modal" | "popover";
  anchorRect?: AnchorRect | null;
  panelSizeHint?: { width: number; height: number };
  showMobileHandle: boolean;
  backdropClassName: string;
  overlayClassName: string;
  positionerClassName: string;
  panelClassName: string;
  zIndexClass: string;
  closeOnOutsideClick: boolean;
  lockScroll: boolean;
  children: React.ReactNode;
}

function DialogLayerInner({
  open,
  onClose,
  ariaLabel,
  isSheet,
  desktopVariant,
  anchorRect,
  panelSizeHint,
  showMobileHandle,
  backdropClassName,
  overlayClassName,
  positionerClassName,
  panelClassName,
  zIndexClass,
  closeOnOutsideClick,
  lockScroll,
  children,
}: DialogLayerInnerProps) {
  const { effectiveAnimation } = usePreferences();
  const isPresent = useIsPresent();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const pointerDownOnBackdropRef = useRef(false);
  const dragControls = useDragControls();

  // Only keep Escape, focus trap, focus return & scroll lock active while actually open (not while exiting)
  useDialogAccessibility({
    open: open && isPresent,
    onClose,
    containerRef: panelRef,
    lockScroll,
    closeOnEscape: true,
    trapFocus: true,
    restoreFocus: true,
  });

  const backdropSpec = useMemo(
    () => getPopupMotionSpec("backdrop", effectiveAnimation),
    [effectiveAnimation]
  );

  const panelKind = isSheet ? "sheet" : desktopVariant;
  const panelSpec = useMemo(
    () => getPopupMotionSpec(panelKind, effectiveAnimation),
    [panelKind, effectiveAnimation]
  );

  const transformOrigin = useMemo(() => {
    if (isSheet) return "bottom center";
    if (desktopVariant === "popover" && anchorRect && typeof window !== "undefined") {
      return computeOriginFromAnchor(
        anchorRect,
        window.innerWidth,
        window.innerHeight,
        panelSizeHint?.width ?? 512,
        panelSizeHint?.height ?? 460
      );
    }
    return "50% 50%";
  }, [isSheet, desktopVariant, anchorRect, panelSizeHint]);

  const handleBackdropPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    pointerDownOnBackdropRef.current = e.target === e.currentTarget;
  };

  const handleBackdropClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!closeOnOutsideClick || !isPresent) return;
    if (e.target === e.currentTarget && pointerDownOnBackdropRef.current) {
      onClose();
    }
    pointerDownOnBackdropRef.current = false;
  };

  const handleSheetPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isSheet || !isPresent || e.button > 0) return;
    const target = e.target as HTMLElement | null;
    if (!target) return;

    if (
      target.closest(
        'button, a, input, select, textarea, [role="button"], [role="option"], [role="slider"]'
      )
    ) {
      return;
    }

    if (target.closest('[data-sheet-drag-zone="true"]')) {
      dragControls.start(e);
      return;
    }

    const panel = panelRef.current;
    if (!panel) return;

    let node: HTMLElement | null = target;
    while (node && node !== panel) {
      const style = window.getComputedStyle(node);
      const canScrollY =
        (style.overflowY === "auto" || style.overflowY === "scroll") &&
        node.scrollHeight > node.clientHeight + 2;
      if (canScrollY && node.scrollTop > 0) {
        return;
      }
      node = node.parentElement;
    }

    if (panel.scrollTop > 0) return;

    const panelStyle = window.getComputedStyle(panel);
    const panelCanScrollY =
      (panelStyle.overflowY === "auto" || panelStyle.overflowY === "scroll") &&
      panel.scrollHeight > panel.clientHeight + 2;

    if (e.pointerType !== "touch" || !panelCanScrollY) {
      dragControls.start(e);
    }
  };

  const handleDragEnd = (_event: MouseEvent | TouchEvent | PointerEvent, info: PanInfo) => {
    if (!isSheet || !isPresent) return;
    if (shouldDismissSheetOnDrag(info.offset.y, info.velocity.y)) {
      onClose();
    }
  };

  return (
    <div
      data-popup-layer="dialog"
      className={`fixed inset-0 ${zIndexClass} ${overlayClassName} ${
        isPresent ? "pointer-events-auto" : "pointer-events-none"
      }`}
    >
      {/* Backdrop: fade + static light blur (opacity-only animation for 60fps on mobile) */}
      <motion.div
        aria-hidden="true"
        data-popup-backdrop="true"
        initial={backdropSpec.initial}
        animate={backdropSpec.animate}
        exit={backdropSpec.exit}
        style={{ willChange: "opacity" }}
        className={`fixed inset-0 ${backdropClassName} backdrop-blur-xs pointer-events-none`}
      />

      {/* Interactive positioner catching outside clicks */}
      <div
        onPointerDown={handleBackdropPointerDown}
        onClick={handleBackdropClick}
        className={`relative z-10 h-full w-full flex ${positionerClassName}`}
      >
        <motion.div
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-label={ariaLabel}
          tabIndex={-1}
          data-popup-panel={panelKind}
          initial={panelSpec.initial}
          animate={panelSpec.animate}
          exit={panelSpec.exit}
          drag={isSheet ? "y" : false}
          dragControls={isSheet ? dragControls : undefined}
          dragListener={false}
          dragConstraints={isSheet ? { top: 0 } : undefined}
          dragElastic={isSheet ? { top: 0.04, bottom: 0.35 } : undefined}
          dragSnapToOrigin={isSheet}
          dragMomentum={false}
          onDragEnd={isSheet ? handleDragEnd : undefined}
          onPointerDown={isSheet ? handleSheetPointerDown : undefined}
          onClick={(e) => e.stopPropagation()}
          style={{
            transformOrigin,
            willChange: "transform, opacity",
          }}
          className={`outline-none ${panelClassName}`}
        >
          {isSheet && showMobileHandle && (
            <div
              data-sheet-drag-zone="true"
              onPointerDown={(e) => dragControls.start(e)}
              className="flex items-center justify-center pt-3 pb-1 cursor-grab active:cursor-grabbing touch-none select-none shrink-0"
              aria-hidden="true"
            >
              <div className="w-10 h-1.5 rounded-full bg-[var(--ec-border)]" />
            </div>
          )}
          {children}
        </motion.div>
      </div>
    </div>
  );
}

export function AnimatedDialog({
  open,
  onClose,
  ariaLabel,
  desktopVariant = "modal",
  mobileSheet = false,
  mobileBreakpoint = 640,
  alwaysSheet = false,
  anchorRect = null,
  panelSizeHint,
  showMobileHandle = true,
  backdropClassName = "bg-black/70",
  overlayClassName = "",
  positionerClassName,
  panelClassName = "",
  zIndexClass = "z-50",
  closeOnOutsideClick = true,
  lockScroll = true,
  children,
}: AnimatedDialogProps) {
  const isClient = useIsClient();
  const isMobile = useIsMobileViewport(mobileBreakpoint);
  const isSheet = alwaysSheet || (mobileSheet && isMobile);

  const resolvedPositioner =
    positionerClassName ??
    (alwaysSheet
      ? "items-end justify-center p-0"
      : mobileSheet
        ? "items-end sm:items-center justify-center p-0 sm:p-4"
        : "items-center justify-center p-4");

  if (!isClient) return null;

  return createPortal(
    <AnimatePresence>
      {open && (
        <DialogLayerInner
          key="dialog"
          open={open}
          onClose={onClose}
          ariaLabel={ariaLabel}
          isSheet={isSheet}
          desktopVariant={desktopVariant}
          anchorRect={anchorRect}
          panelSizeHint={panelSizeHint}
          showMobileHandle={showMobileHandle}
          backdropClassName={backdropClassName}
          overlayClassName={overlayClassName}
          positionerClassName={resolvedPositioner}
          panelClassName={panelClassName}
          zIndexClass={zIndexClass}
          closeOnOutsideClick={closeOnOutsideClick}
          lockScroll={lockScroll}
        >
          {children}
        </DialogLayerInner>
      )}
    </AnimatePresence>,
    document.body
  );
}

// ------------------------------------------------------------------
// ConfirmDialog — Shared Animated Confirmation Dialog (Student & Admin)
// ------------------------------------------------------------------

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "danger" | "primary";
  loading?: boolean;
  loadingLabel?: string;
  ariaLabel?: string;
  onCancel: () => void;
  onConfirm: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  tone = "danger",
  loading = false,
  loadingLabel = "Processing…",
  ariaLabel,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const isDanger = tone === "danger";

  return (
    <AnimatedDialog
      open={open}
      onClose={loading ? () => {} : onCancel}
      ariaLabel={ariaLabel ?? title}
      desktopVariant="modal"
      backdropClassName="bg-black/75"
      closeOnOutsideClick={!loading}
      panelClassName="w-full max-w-md rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 space-y-4 shadow-2xl"
    >
      <div className="flex items-start gap-3">
        <div
          className={`h-11 w-11 rounded-2xl flex items-center justify-center shrink-0 ${
            isDanger
              ? "bg-[var(--ec-absent)]/15 text-[var(--ec-absent)]"
              : "bg-[var(--ec-primary)]/15 text-[var(--ec-primary)]"
          }`}
        >
          <AlertTriangle className="h-6 w-6" aria-hidden="true" />
        </div>
        <div className="min-w-0">
          <h3 className="ec-text-20 font-bold text-[var(--ec-text)]">{title}</h3>
          <p className="ec-text-14 text-[var(--ec-muted)] mt-1">{description}</p>
        </div>
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <button
          type="button"
          disabled={loading}
          onClick={onCancel}
          className="rounded-xl border border-[var(--ec-border)] px-4 py-2 ec-text-14 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] disabled:opacity-50 cursor-pointer"
        >
          {cancelLabel}
        </button>
        <button
          type="button"
          disabled={loading}
          onClick={onConfirm}
          className={`rounded-xl px-4 py-2 ec-text-14 font-bold text-white hover:brightness-110 disabled:opacity-60 cursor-pointer ${
            isDanger ? "bg-[var(--ec-absent)]" : "bg-[var(--ec-primary)]"
          }`}
        >
          {loading ? loadingLabel : confirmLabel}
        </button>
      </div>
    </AnimatedDialog>
  );
}

// ------------------------------------------------------------------
// AnimatedSelect — Drop-In Animated Dropdown (grows from trigger)
// ------------------------------------------------------------------

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface AnimatedSelectProps {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  menuMinWidth?: number;
  disabled?: boolean;
  id?: string;
}

function DropdownMenuPortal({
  geometry,
  listboxId,
  options,
  value,
  activeIndex,
  setActiveIndex,
  onSelect,
  menuRef,
}: {
  geometry: DropdownGeometry;
  listboxId: string;
  options: SelectOption[];
  value: string;
  activeIndex: number;
  setActiveIndex: (index: number) => void;
  onSelect: (optionValue: string) => void;
  menuRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { effectiveAnimation } = usePreferences();
  const isPresent = useIsPresent();
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const spec = useMemo(
    () =>
      getPopupMotionSpec("dropdown", effectiveAnimation, {
        placement: geometry.placement,
      }),
    [effectiveAnimation, geometry.placement]
  );

  useEffect(() => {
    const activeEl = optionRefs.current[activeIndex];
    if (activeEl && typeof activeEl.scrollIntoView === "function") {
      activeEl.scrollIntoView({ block: "nearest" });
    }
  }, [activeIndex]);

  return (
    <motion.div
      ref={menuRef}
      id={listboxId}
      role="listbox"
      data-popup-panel="dropdown"
      initial={spec.initial}
      animate={spec.animate}
      exit={spec.exit}
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
      style={{
        position: "fixed",
        top: geometry.top,
        left: geometry.left,
        width: geometry.width,
        maxHeight: geometry.maxHeight,
        transformOrigin: geometry.transformOrigin,
        willChange: "transform, opacity",
      }}
      className={`z-[60] overflow-y-auto custom-scrollbar rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-1.5 shadow-2xl ${
        isPresent ? "pointer-events-auto" : "pointer-events-none"
      }`}
    >
      {options.map((opt, idx) => {
        const selected = opt.value === value;
        const highlighted = idx === activeIndex;
        return (
          <button
            key={`${opt.value}-${idx}`}
            ref={(el) => {
              optionRefs.current[idx] = el;
            }}
            type="button"
            role="option"
            aria-selected={selected}
            disabled={opt.disabled}
            onMouseEnter={() => {
              if (!opt.disabled) setActiveIndex(idx);
            }}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (!opt.disabled) onSelect(opt.value);
            }}
            className={`w-full flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-left ec-text-14 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
              selected
                ? "bg-[var(--ec-primary)]/15 text-[var(--ec-primary)] font-semibold"
                : highlighted
                  ? "bg-[var(--ec-surface-elevated)] text-[var(--ec-text)]"
                  : "text-[var(--ec-text)] hover:bg-[var(--ec-surface-elevated)]"
            }`}
          >
            <span className="truncate">{opt.label}</span>
            {selected && <Check className="h-3.5 w-3.5 shrink-0 text-[var(--ec-primary)]" aria-hidden="true" />}
          </button>
        );
      })}
    </motion.div>
  );
}

export function AnimatedSelect({
  value,
  onChange,
  options,
  placeholder = "Select…",
  ariaLabel,
  className = "",
  menuMinWidth,
  disabled = false,
  id,
}: AnimatedSelectProps) {
  const isClient = useIsClient();
  const { effectiveAnimation } = usePreferences();
  const listboxId = useId();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const [open, setOpen] = useState(false);
  const [geometry, setGeometry] = useState<DropdownGeometry | null>(null);
  const [activeIndex, setActiveIndex] = useState(-1);

  const selectedOption = useMemo(
    () => options.find((o) => o.value === value),
    [options, value]
  );

  const computePos = useCallback(() => {
    const el = triggerRef.current;
    if (!el || typeof window === "undefined") return;
    const rect = el.getBoundingClientRect();
    const estimatedHeight = Math.min(280, options.length * 40 + 16);
    setGeometry(
      computeDropdownGeometry(
        { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
        window.innerWidth,
        window.innerHeight,
        estimatedHeight,
        menuMinWidth
      )
    );
  }, [options.length, menuMinWidth]);

  const closeMenu = useCallback((returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) {
      window.requestAnimationFrame(() => {
        triggerRef.current?.focus({ preventScroll: true });
      });
    }
  }, []);

  const openMenu = useCallback(() => {
    if (disabled) return;
    computePos();
    const selIdx = options.findIndex((o) => o.value === value && !o.disabled);
    const firstEnabled = options.findIndex((o) => !o.disabled);
    setActiveIndex(selIdx >= 0 ? selIdx : firstEnabled);
    setOpen(true);
  }, [disabled, computePos, options, value]);

  const handleToggle = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.preventDefault();
    if (open) {
      closeMenu(false);
    } else {
      openMenu();
    }
  };

  const handleSelect = useCallback(
    (nextVal: string) => {
      onChange(nextVal);
      closeMenu(true);
    },
    [onChange, closeMenu]
  );

  // Reposition on viewport resize/scroll while open
  useLayoutEffect(() => {
    if (!open) return;
    computePos();
    const onResizeOrScroll = (e: Event) => {
      if (e.type === "scroll" && menuRef.current && e.target instanceof Node && menuRef.current.contains(e.target)) {
        return;
      }
      computePos();
    };
    window.addEventListener("resize", onResizeOrScroll);
    window.addEventListener("scroll", onResizeOrScroll, true);
    return () => {
      window.removeEventListener("resize", onResizeOrScroll);
      window.removeEventListener("scroll", onResizeOrScroll, true);
    };
  }, [open, computePos]);

  // Outside click & Escape / Keyboard navigation while open
  useEffect(() => {
    if (!open) return;

    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      closeMenu(false);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
        return;
      }
      if (e.key === "Tab") {
        closeMenu(false);
        return;
      }
      const enabledIndices = options
        .map((o, idx) => (o.disabled ? -1 : idx))
        .filter((i) => i >= 0);
      if (enabledIndices.length === 0) return;

      if (e.key === "ArrowDown") {
        e.preventDefault();
        const curPos = enabledIndices.indexOf(activeIndex);
        setActiveIndex(enabledIndices[(curPos + 1) % enabledIndices.length]);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        const curPos = enabledIndices.indexOf(activeIndex);
        setActiveIndex(
          enabledIndices[curPos <= 0 ? enabledIndices.length - 1 : curPos - 1]
        );
      } else if (e.key === "Home") {
        e.preventDefault();
        setActiveIndex(enabledIndices[0]);
      } else if (e.key === "End") {
        e.preventDefault();
        setActiveIndex(enabledIndices[enabledIndices.length - 1]);
      } else if (e.key === "Enter" || e.key === " ") {
        if (activeIndex >= 0 && options[activeIndex] && !options[activeIndex].disabled) {
          e.preventDefault();
          handleSelect(options[activeIndex].value);
        }
      }
    };

    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [open, options, activeIndex, closeMenu, handleSelect]);

  const handleTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (open) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openMenu();
    }
  };

  return (
    <>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={handleToggle}
        onKeyDown={handleTriggerKeyDown}
        className={`inline-flex items-center justify-between gap-2 text-left cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${className}`}
      >
        <span className="truncate">{selectedOption ? selectedOption.label : placeholder}</span>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-[var(--ec-muted)] ${
            effectiveAnimation === "off"
              ? ""
              : "transition-transform duration-200 ease-out"
          } ${open ? "rotate-180 text-[var(--ec-primary)]" : ""}`}
          aria-hidden="true"
        />
      </button>

      {isClient &&
        createPortal(
          <AnimatePresence>
            {open && geometry && (
              <DropdownMenuPortal
                key="dropdown-menu"
                geometry={geometry}
                listboxId={listboxId}
                options={options}
                value={value}
                activeIndex={activeIndex}
                setActiveIndex={setActiveIndex}
                onSelect={handleSelect}
                menuRef={menuRef}
              />
            )}
          </AnimatePresence>,
          document.body
        )}
    </>
  );
}

// ------------------------------------------------------------------
// AnimatedTooltip — Floating Tooltip growing from trigger edge
// ------------------------------------------------------------------

export interface AnimatedTooltipProps {
  open: boolean;
  label: string;
  top: number;
  left: number;
  placement?: PopupPlacement;
}

export function AnimatedTooltip({
  open,
  label,
  top,
  left,
  placement = "right",
}: AnimatedTooltipProps) {
  const isClient = useIsClient();
  const { effectiveAnimation } = usePreferences();

  const spec = useMemo(
    () => getPopupMotionSpec("tooltip", effectiveAnimation, { placement }),
    [effectiveAnimation, placement]
  );

  const translateClass =
    placement === "right" || placement === "left"
      ? "-translate-y-1/2"
      : "-translate-x-1/2";

  if (!isClient) return null;

  return createPortal(
    <AnimatePresence>
      {open && label && (
        <div
          key="floating-tooltip"
          style={{ top, left }}
          className={`fixed z-[60] ${translateClass} pointer-events-none`}
        >
          <motion.div
            role="tooltip"
            data-popup-panel="tooltip"
            initial={spec.initial}
            animate={spec.animate}
            exit={spec.exit}
            style={{
              transformOrigin: getOriginForPlacement(placement),
              willChange: "transform, opacity",
            }}
            className="whitespace-nowrap rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface)] px-3 py-1.5 ec-text-12 font-semibold text-[var(--ec-text)] shadow-xl"
          >
            {label}
          </motion.div>
        </div>
      )}
    </AnimatePresence>,
    document.body
  );
}

// ------------------------------------------------------------------
// AnimatedToast — Shared Toast Primitive (ready for app-wide notifications)
// ------------------------------------------------------------------

export interface AnimatedToastProps {
  open: boolean;
  message: string;
  tone?: "info" | "success" | "warning" | "error";
  placement?: "top" | "bottom";
  onClose?: () => void;
}

export function AnimatedToast({
  open,
  message,
  tone = "info",
  placement = "bottom",
  onClose,
}: AnimatedToastProps) {
  const isClient = useIsClient();
  const { effectiveAnimation } = usePreferences();

  const spec = useMemo(
    () => getPopupMotionSpec("toast", effectiveAnimation, { placement }),
    [effectiveAnimation, placement]
  );

  const toneColor =
    tone === "success"
      ? "var(--ec-present)"
      : tone === "warning"
        ? "var(--ec-exemption)"
        : tone === "error"
          ? "var(--ec-absent)"
          : "var(--ec-primary)";

  if (!isClient) return null;

  return createPortal(
    <AnimatePresence>
      {open && message && (
        <div
          key="toast-container"
          className={`fixed left-1/2 -translate-x-1/2 z-[70] pointer-events-none px-4 w-full max-w-md ${
            placement === "top" ? "top-5" : "bottom-6"
          }`}
        >
          <motion.div
            role="status"
            aria-live="polite"
            data-popup-panel="toast"
            initial={spec.initial}
            animate={spec.animate}
            exit={spec.exit}
            style={{
              borderColor: `color-mix(in srgb, ${toneColor} 45%, var(--ec-border))`,
              willChange: "transform, opacity",
            }}
            className="pointer-events-auto flex items-center justify-between gap-3 rounded-2xl border bg-[var(--ec-surface)]/95 backdrop-blur-md px-4 py-3 shadow-2xl ec-text-14 text-[var(--ec-text)]"
          >
            <span className="flex items-center gap-2.5 min-w-0">
              <span
                className="h-2 w-2 rounded-full shrink-0"
                style={{ backgroundColor: toneColor }}
                aria-hidden="true"
              />
              <span className="truncate font-medium">{message}</span>
            </span>
            {onClose && (
              <button
                type="button"
                onClick={onClose}
                aria-label="Dismiss notification"
                className="p-1 rounded-lg text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer shrink-0"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </motion.div>
        </div>
      )}
    </AnimatePresence>,
    document.body
  );
}
