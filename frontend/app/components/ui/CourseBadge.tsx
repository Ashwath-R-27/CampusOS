"use client";

import { getCourseColor } from "~/config/academic";

interface CourseBadgeProps {
  code: string;
  size?: "xs" | "sm" | "md";
  showDot?: boolean;
  className?: string;
}

export function CourseBadge({
  code,
  size = "sm",
  showDot = true,
  className = "",
}: CourseBadgeProps) {
  const color = getCourseColor(code);
  const sizeClass =
    size === "xs"
      ? "px-1.5 py-0.5 text-[10px] gap-1"
      : size === "md"
        ? "px-2.5 py-1 text-xs gap-1.5"
        : "px-2 py-0.5 text-[11px] gap-1.5";

  return (
    <span
      className={`inline-flex items-center rounded-md border font-mono font-semibold tracking-wide shrink-0 ${sizeClass} ${className}`}
      style={{
        backgroundColor: color.badgeBg,
        borderColor: color.badgeBorder,
        color: color.badgeText,
      }}
    >
      {showDot && (
        <span
          className="h-1.5 w-1.5 rounded-full shrink-0"
          style={{ backgroundColor: color.hex }}
          aria-hidden="true"
        />
      )}
      {code}
    </span>
  );
}
