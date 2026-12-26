"use client";

import { AlertTriangle, CheckCircle2, ShieldAlert } from "lucide-react";
import { ACADEMIC_CONFIG } from "~/config/academic";
import { usePreferences } from "@/context/PreferencesContext";

interface AttendanceRingProps {
  percentage: number | null;
  size?: number;
  strokeWidth?: number;
  subtitle?: string;
  showStatusPill?: boolean;
  minThreshold?: number;
}

export function AttendanceRing({
  percentage,
  size = 112,
  strokeWidth = 9,
  subtitle = "Attended",
  showStatusPill = false,
  minThreshold,
}: AttendanceRingProps) {
  const { prefs } = usePreferences();
  const effectiveMin = minThreshold ?? prefs.minAttendancePercent ?? ACADEMIC_CONFIG.attendance.minAttendancePercent;
  const caution = Math.max(effectiveMin + 10, ACADEMIC_CONFIG.attendance.cautionAttendancePercent);

  const hasValue = percentage !== null && Number.isFinite(percentage);
  const clamped = hasValue ? Math.min(100, Math.max(0, percentage)) : 0;
  const center = size / 2;
  const radius = center - strokeWidth;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (clamped / 100) * circumference;

  const status = !hasValue
    ? {
        stroke: "var(--ec-muted)",
        textColor: "var(--ec-muted)",
        pillStyle: {
          borderColor: "var(--ec-border)",
          backgroundColor: "var(--ec-surface-elevated)",
          color: "var(--ec-muted)",
        },
        label: "Yet to be Published",
        Icon: AlertTriangle,
      }
    : clamped < effectiveMin
      ? {
          stroke: "var(--ec-absent)",
          textColor: "var(--ec-absent)",
          pillStyle: {
            borderColor: "color-mix(in srgb, var(--ec-absent) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-absent) 14%, transparent)",
            color: "var(--ec-absent)",
          },
          label: "Below minimum",
          Icon: ShieldAlert,
        }
      : clamped < caution
        ? {
            stroke: "var(--ec-exemption)",
            textColor: "var(--ec-exemption)",
            pillStyle: {
              borderColor: "color-mix(in srgb, var(--ec-exemption) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-exemption) 14%, transparent)",
              color: "var(--ec-exemption)",
            },
            label: "Borderline",
            Icon: AlertTriangle,
          }
        : {
            stroke: "var(--ec-present)",
            textColor: "var(--ec-present)",
            pillStyle: {
              borderColor: "color-mix(in srgb, var(--ec-present) 45%, transparent)",
              backgroundColor: "color-mix(in srgb, var(--ec-present) 14%, transparent)",
              color: "var(--ec-present)",
            },
            label: "On track",
            Icon: CheckCircle2,
          };

  const displayPct = !hasValue
    ? "—"
    : Number.isInteger(clamped)
      ? `${clamped}%`
      : `${clamped.toFixed(1)}%`;

  return (
    <div className="inline-flex flex-col items-center gap-2">
      <div
        className="relative inline-flex items-center justify-center shrink-0"
        role="img"
        aria-label={`Attendance ${displayPct}, status ${status.label}`}
      >
        <svg width={size} height={size} className="-rotate-90">
          <circle
            cx={center}
            cy={center}
            r={radius}
            stroke="var(--ec-border)"
            strokeWidth={strokeWidth}
            fill="transparent"
          />
          <circle
            cx={center}
            cy={center}
            r={radius}
            stroke={status.stroke}
            strokeWidth={strokeWidth}
            strokeDasharray={circumference}
            strokeDashoffset={offset}
            strokeLinecap="round"
            fill="transparent"
            style={{ transition: "stroke-dashoffset 0.65s cubic-bezier(0.22,1,0.36,1), stroke 0.3s ease" }}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center text-center px-1.5">
          <span
            className="font-mono font-bold tracking-tight"
            style={{
              color: status.textColor,
              fontSize: size >= 110 ? "1.15rem" : size >= 70 ? "0.9rem" : "0.72rem",
            }}
          >
            {displayPct}
          </span>
          {size >= 70 && subtitle && (
            <span className="text-[10px] font-medium uppercase tracking-wider text-[var(--ec-muted)]">
              {subtitle}
            </span>
          )}
        </div>
      </div>

      {showStatusPill && (
        <span
          className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 ec-text-12 font-semibold"
          style={status.pillStyle}
        >
          <status.Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {status.label}
        </span>
      )}
    </div>
  );
}
