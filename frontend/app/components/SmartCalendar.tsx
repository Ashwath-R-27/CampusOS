import { useState, useMemo } from "react";
import {
  ChevronLeft,
  ChevronRight,
  X,
  Check,
  Clock,
  Plus,
  Trash2,
  BookOpen,
  GraduationCap,
  Download,
  Lock,
} from "lucide-react";

// ---------------------------------------------------------------------------
// TYPES
// ---------------------------------------------------------------------------
type Status = "present" | "exempt" | "absent";
type MarkColor = "emerald" | "amber" | "rose";

interface Exam {
  date: string;
  subject: string;
  title: string;
}

interface Holiday {
  date: string;
  name: string;
}

interface Assignment {
  id: string;
  date: string;
  subject: string;
  content: string;
}

interface AssignmentForm {
  date: string;
  subject: string;
  content: string;
}

interface AttendanceRecord {
  date: string;
  subject: string;
  period: number;
  status: Status;
  markedAt: string;
}

interface Session {
  subject: string;
  period: number;
}

interface StatusMeta {
  label: string;
  bg: string;
  text: string;
  border: string;
}

interface CellSummary {
  label: string;
  meta: StatusMeta | null;
}

interface DayInfo {
  dow: number;
  isWeekend: boolean;
  manualHoliday: Holiday | undefined;
  isHoliday: boolean;
  sessions: Session[];
  exams: Exam[];
  dueAssignments: Assignment[];
  locked: boolean;
}

// ---------------------------------------------------------------------------
// CONFIG — edit these to match your real data. In production these three
// blocks (timetable, exams, holidays) would come from your backend/admin
// panel. Only Assignments get an in-app add form; Exams and Holidays are
// "manually uploaded" by editing this config (or wiring it to your DB).
// ---------------------------------------------------------------------------

// Weekly timetable: subjects run on weekday 1=Mon ... 5=Fri, IN ORDER OF PERIOD.
// The same subject can appear more than once in a day (two periods) — the
// calendar automatically numbers repeats as Period 1, Period 2, etc.
const TIMETABLE: Record<number, string[]> = {
  1: ["Data Structures", "Data Structures", "Discrete Mathematics", "Physics Lab"],
  2: ["Algorithms", "Applied Physics", "Electronics"],
  3: ["Data Structures", "Engineering Mathematics", "Communication Skills"],
  4: ["Algorithms", "Algorithms", "Applied Physics", "Electronics Lab"],
  5: ["Engineering Mathematics", "Data Structures", "Department Seminar"],
};

// Exams — manually uploaded/edited here (no in-app form).
const EXAMS: Exam[] = [
  { date: "2026-07-09", subject: "Applied Physics", title: "Unit Test 1" },
  { date: "2026-08-05", subject: "Data Structures", title: "Unit Test 2" },
];

// Holidays — manually uploaded/edited here (no in-app form). Weekends are
// added automatically, so only list special-occasion holidays.
const HOLIDAYS: Holiday[] = [
  { date: "2026-08-15", name: "Independence Day" },
  { date: "2026-08-29", name: "Vinayagar Chaturthi" },
];

// Attendance is locked (view-only) for every date on or before this. Set this
// to whenever your tracker "goes live" so students can't mark historical days
// that predate the rollout. Change freely.
const ATTENDANCE_UNLOCK_AFTER = "2026-07-19";

const EXAM_COLOR = { dot: "#fb923c", bg: "bg-orange-500/15", text: "text-orange-300" };
const ASSIGNMENT_COLOR = { dot: "#a78bfa", bg: "bg-violet-500/15", text: "text-violet-300" };

const STATUS_META: Record<Status, StatusMeta> = {
  present: { label: "Present", bg: "bg-emerald-500/15", text: "text-emerald-300", border: "border-emerald-500/40" },
  exempt: { label: "Exemption", bg: "bg-amber-500/15", text: "text-amber-300", border: "border-amber-500/40" },
  absent: { label: "Absent", bg: "bg-rose-500/15", text: "text-rose-300", border: "border-rose-500/40" },
};

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const WEEKDAY_HEADERS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"];

function pad(n: number): string {
  return String(n).padStart(2, "0");
}
function dateKey(y: number, m: number, d: number): string {
  return `${y}-${pad(m + 1)}-${pad(d)}`;
}

function buildMonthGrid(year: number, month: number): (number | null)[] {
  const firstDow = new Date(year, month, 1).getDay(); // 0 Sun..6 Sat
  const leading = (firstDow + 6) % 7; // Monday-start offset
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: (number | null)[] = [];
  for (let i = 0; i < leading; i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

// Turns a day's flat subject list into numbered sessions, so two periods of
// the same subject on the same day become independently-markable entries:
// [{subject:"Data Structures", period:1}, {subject:"Data Structures", period:2}, ...]
function buildSessions(dow: number): Session[] {
  const list = TIMETABLE[dow] || [];
  const counts: Record<string, number> = {};
  return list.map((subject) => {
    counts[subject] = (counts[subject] || 0) + 1;
    return { subject, period: counts[subject] };
  });
}

const today = new Date();
const TODAY_KEY = dateKey(today.getFullYear(), today.getMonth(), today.getDate());

export default function AttendanceCalendar() {
  const [year, setYear] = useState<number>(today.getFullYear());
  const [month, setMonth] = useState<number>(today.getMonth()); // defaults to the current month
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  // Every attendance click is stored as its own record — this is the data you'd
  // send to a backend for reporting.
  const [records, setRecords] = useState<AttendanceRecord[]>([]);
  const [assignments, setAssignments] = useState<Assignment[]>([
    { id: "a1", date: "2026-07-15", subject: "Data Structures", content: "Linked List Lab Report" },
    { id: "a2", date: "2026-07-23", subject: "Applied Physics", content: "Unit 2 Problem Set" },
  ]);
  const [showAssignmentPanel, setShowAssignmentPanel] = useState<boolean>(false);
  const [form, setForm] = useState<AssignmentForm>({ date: "", subject: "", content: "" });

  const monthPills = useMemo(() => {
    const arr: { y: number; m: number }[] = [];
    for (let i = -1; i <= 5; i++) {
      const d = new Date(today.getFullYear(), today.getMonth() + i, 1);
      arr.push({ y: d.getFullYear(), m: d.getMonth() });
    }
    return arr;
  }, []);

  const grid = useMemo(() => buildMonthGrid(year, month), [year, month]);

  const holidayMap = useMemo(() => {
    const map: Record<string, Holiday> = {};
    HOLIDAYS.forEach((h) => { map[h.date] = h; });
    return map;
  }, []);
  const examsByDate = useMemo(() => {
    const map: Record<string, Exam[]> = {};
    EXAMS.forEach((e) => { (map[e.date] ||= []).push(e); });
    return map;
  }, []);
  const assignmentsByDate = useMemo(() => {
    const map: Record<string, Assignment[]> = {};
    assignments.forEach((a) => { (map[a.date] ||= []).push(a); });
    return map;
  }, [assignments]);

  // Quick lookup: "date|subject|period" -> status
  const recordMap = useMemo(() => {
    const map: Record<string, Status> = {};
    records.forEach((r) => { map[`${r.date}|${r.subject}|${r.period}`] = r.status; });
    return map;
  }, [records]);

  function dayInfo(key: string): DayInfo {
    const [y, m, d] = key.split("-").map(Number);
    const dow = new Date(y, m - 1, d).getDay();
    const isWeekend = dow === 0 || dow === 6;
    const manualHoliday = holidayMap[key];
    const isHoliday = isWeekend || !!manualHoliday;
    const sessions = !isHoliday && dow >= 1 && dow <= 5 ? buildSessions(dow) : [];
    const exams = examsByDate[key] || [];
    const dueAssignments = assignmentsByDate[key] || [];
    const locked = key <= ATTENDANCE_UNLOCK_AFTER;
    return { dow, isWeekend, manualHoliday, isHoliday, sessions, exams, dueAssignments, locked };
  }

  // Monthly attendance stat (present / (present+absent), exemptions excluded)
  const monthStat = useMemo(() => {
    let present = 0, absent = 0, exempt = 0;
    records.forEach((r) => {
      const [y, m] = r.date.split("-").map(Number);
      if (y === year && m - 1 === month) {
        if (r.status === "present") present++;
        else if (r.status === "absent") absent++;
        else if (r.status === "exempt") exempt++;
      }
    });
    const denom = present + absent;
    const pct = denom === 0 ? null : Math.round((present / denom) * 100);
    return { present, absent, exempt, pct };
  }, [records, year, month]);

  function setMark(date: string, subject: string, period: number, status: Status) {
    setRecords((prev) => {
      const idx = prev.findIndex((r) => r.date === date && r.subject === subject && r.period === period);
      if (idx >= 0) {
        if (prev[idx].status === status) {
          const next = [...prev];
          next.splice(idx, 1); // tap the same status again to clear it
          return next;
        }
        const next = [...prev];
        next[idx] = { ...next[idx], status, markedAt: new Date().toISOString() };
        return next;
      }
      return [...prev, { date, subject, period, status, markedAt: new Date().toISOString() }];
    });
  }

  // Sum of "present" periods for one subject on one date — this is what
  // returns 1 if only one of two same-subject periods was attended, and 2 if
  // both were.
  function subjectPresentCount(date: string, subject: string, sessions: Session[]): number {
    return sessions
      .filter((s) => s.subject === subject)
      .reduce((acc, s) => acc + (recordMap[`${date}|${s.subject}|${s.period}`] === "present" ? 1 : 0), 0);
  }

  function cellSummary(dk: string, sessions: Session[], locked: boolean): CellSummary | null {
    if (sessions.length === 0) return null;
    if (locked) return { label: "Class", meta: null };
    let present = 0, absent = 0, exempt = 0, unmarked = 0;
    sessions.forEach((s) => {
      const st = recordMap[`${dk}|${s.subject}|${s.period}`];
      if (st === "present") present++;
      else if (st === "absent") absent++;
      else if (st === "exempt") exempt++;
      else unmarked++;
    });
    if (unmarked === sessions.length) return { label: "Mark", meta: null };
    if (absent > 0) return { label: `${absent} absent`, meta: STATUS_META.absent };
    if (unmarked > 0) return { label: `${present + exempt}/${sessions.length}`, meta: STATUS_META.present };
    if (exempt > 0 && present === 0) return { label: "Exempted", meta: STATUS_META.exempt };
    return { label: "Present", meta: STATUS_META.present };
  }

  const selected: DayInfo | null = selectedKey ? dayInfo(selectedKey) : null;
  const selectedGroups = useMemo(() => {
    if (!selected) return [] as { subject: string; periods: number[] }[];
    const order: string[] = [];
    const bySubject: Record<string, number[]> = {};
    selected.sessions.forEach((s) => {
      if (!bySubject[s.subject]) { bySubject[s.subject] = []; order.push(s.subject); }
      bySubject[s.subject].push(s.period);
    });
    return order.map((subject) => ({ subject, periods: bySubject[subject] }));
  }, [selected]);

  function addAssignment() {
    if (!form.date || !form.content) return;
    setAssignments((prev) => [...prev, { id: `a${Date.now()}`, ...form }]);
    setForm({ date: "", subject: "", content: "" });
  }

  function exportCSV() {
    const header = "date,subject,period,status,marked_at";
    const rows = records
      .slice()
      .sort((a, b) => a.date.localeCompare(b.date))
      .map((r) => `${r.date},${r.subject},${r.period},${r.status},${r.markedAt}`);
    const csv = [header, ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "attendance_records.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  const ringCircumference = 2 * Math.PI * 30;
  const ringOffset = monthStat.pct === null ? ringCircumference : ringCircumference * (1 - monthStat.pct / 100);
  const ringColor = monthStat.pct === null ? "#525252" : monthStat.pct >= 75 ? "#34d399" : "#fb7185";

  return (
    <div className="min-h-screen w-full bg-black text-neutral-200 p-3 sm:p-5 md:p-8" style={{ fontFamily: "'Inter', sans-serif" }}>
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');
        .font-display { font-family: 'Space Grotesk', sans-serif; }
        .font-data { font-family: 'JetBrains Mono', monospace; }
        .no-scrollbar::-webkit-scrollbar { display: none; }
        .no-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }
      `}</style>

      <div className="max-w-6xl mx-auto">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 sm:gap-6 mb-5 sm:mb-6">
          <div>
            <div className="flex items-center gap-2 text-neutral-500 text-[10px] sm:text-xs tracking-widest font-data uppercase mb-1">
              <GraduationCap size={14} />
              Attendance Tracker
            </div>
            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-white">
              {MONTH_NAMES[month]} <span className="text-neutral-500">{year}</span>
            </h1>
          </div>

          {/* Signature element: live monthly attendance ring */}
          <div className="flex items-center gap-3 sm:gap-4 bg-neutral-950 border border-neutral-800 rounded-2xl px-4 sm:px-5 py-3 self-start sm:self-auto">
            <svg width="64" height="64" viewBox="0 0 72 72" className="sm:w-[72px] sm:h-[72px]">
              <circle cx="36" cy="36" r="30" fill="none" stroke="#262626" strokeWidth="6" />
              <circle
                cx="36" cy="36" r="30" fill="none"
                stroke={ringColor} strokeWidth="6" strokeLinecap="round"
                strokeDasharray={ringCircumference}
                strokeDashoffset={ringOffset}
                transform="rotate(-90 36 36)"
                style={{ transition: "stroke-dashoffset 0.4s ease" }}
              />
              <text x="36" y="41" textAnchor="middle" fontSize="16" fontFamily="'JetBrains Mono', monospace" fill="#e5e5e5">
                {monthStat.pct === null ? "—" : `${monthStat.pct}%`}
              </text>
            </svg>
            <div className="font-data text-[11px] sm:text-xs leading-5">
              <div className="text-emerald-400">{monthStat.present} present</div>
              <div className="text-amber-400">{monthStat.exempt} exempt</div>
              <div className="text-rose-400">{monthStat.absent} absent</div>
            </div>
          </div>
        </div>

        {/* Month navigation pills */}
        <div className="flex items-center gap-2 mb-4">
          <button
            onClick={() => { const d = new Date(year, month - 1, 1); setYear(d.getFullYear()); setMonth(d.getMonth()); }}
            className="p-2 rounded-full border border-neutral-800 text-neutral-400 hover:text-white hover:border-neutral-600 transition shrink-0"
            aria-label="Previous month"
          >
            <ChevronLeft size={16} />
          </button>
          <div className="flex gap-2 overflow-x-auto no-scrollbar">
            {monthPills.map(({ y, m }) => {
              const active = y === year && m === month;
              return (
                <button
                  key={`${y}-${m}`}
                  onClick={() => { setYear(y); setMonth(m); }}
                  className={`whitespace-nowrap px-3.5 sm:px-4 py-2 rounded-full text-xs font-data tracking-wide border transition shrink-0 ${
                    active
                      ? "bg-blue-600 border-blue-600 text-white"
                      : "border-neutral-800 text-neutral-400 hover:border-neutral-600 hover:text-white"
                  }`}
                >
                  {MONTH_NAMES[m].slice(0, 3).toUpperCase()} {y}
                </button>
              );
            })}
          </div>
          <button
            onClick={() => { const d = new Date(year, month + 1, 1); setYear(d.getFullYear()); setMonth(d.getMonth()); }}
            className="p-2 rounded-full border border-neutral-800 text-neutral-400 hover:text-white hover:border-neutral-600 transition shrink-0"
            aria-label="Next month"
          >
            <ChevronRight size={16} />
          </button>
        </div>

        {/* Legend + action buttons */}
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 sm:gap-x-4 text-[11px] sm:text-xs font-data text-neutral-400">
            <LegendDot color="#34d399" label="Present" />
            <LegendDot color="#fbbf24" label="Exemption" />
            <LegendDot color="#fb7185" label="Absent" />
            <span className="w-px h-4 bg-neutral-800 hidden sm:inline-block" />
            <LegendDot color={EXAM_COLOR.dot} label="Exam" />
            <LegendDot color={ASSIGNMENT_COLOR.dot} label="Assignment" />
            <LegendDot color="#f87171" label="Holiday" />
          </div>
          <div className="flex gap-2">
            <button
              onClick={exportCSV}
              className="flex items-center gap-1.5 text-xs font-data px-3 py-1.5 rounded-lg border border-neutral-800 text-neutral-300 hover:border-neutral-600 hover:text-white transition"
            >
              <Download size={13} /> <span className="hidden sm:inline">Export</span>
            </button>
            <button
              onClick={() => setShowAssignmentPanel(true)}
              className="flex items-center gap-1.5 text-xs font-data px-3 py-1.5 rounded-lg border border-neutral-800 text-neutral-300 hover:border-neutral-600 hover:text-white transition"
            >
              <BookOpen size={13} /> Assignments
            </button>
          </div>
        </div>

        {/* Calendar grid */}
        <div className="border border-neutral-800 rounded-2xl overflow-hidden bg-neutral-950/50">
          <div className="grid grid-cols-7 bg-neutral-900/60 border-b border-neutral-800">
            {WEEKDAY_HEADERS.map((w) => (
              <div key={w} className="text-center text-[9px] sm:text-xs font-data tracking-widest text-neutral-500 py-2 sm:py-3">
                {w}
              </div>
            ))}
          </div>
          <div className="grid grid-cols-7">
            {grid.map((d, i) => {
              if (d === null) return <div key={i} className="border-b border-r border-neutral-900 min-h-[64px] sm:min-h-[100px] md:min-h-[130px] bg-neutral-950/30" />;
              const key = dateKey(year, month, d);
              const info = dayInfo(key);
              const summary = cellSummary(key, info.sessions, info.locked);
              const isToday = key === TODAY_KEY;
              const hasExam = info.exams.length > 0;
              const hasAssignment = info.dueAssignments.length > 0;
              const dotColor = info.locked
                ? "#525252"
                : summary?.meta === STATUS_META.present
                ? "#34d399"
                : summary?.meta === STATUS_META.absent
                ? "#fb7185"
                : summary?.meta === STATUS_META.exempt
                ? "#fbbf24"
                : "#404040";

              return (
                <button
                  key={i}
                  onClick={() => setSelectedKey(key)}
                  className={`text-left border-b border-r border-neutral-900 min-h-[64px] sm:min-h-[100px] md:min-h-[130px] p-1.5 sm:p-2.5 hover:bg-neutral-900/50 transition focus:outline-none focus:ring-1 focus:ring-inset focus:ring-blue-500 ${
                    isToday ? "bg-blue-500/5 ring-1 ring-inset ring-blue-500/50" : ""
                  }`}
                >
                  <div className="flex items-center gap-1 mb-1 sm:mb-2">
                    {isToday ? (
                      <span className="font-display text-[11px] sm:text-sm font-semibold w-5 h-5 sm:w-6 sm:h-6 flex items-center justify-center rounded-full bg-blue-600 text-white">
                        {d}
                      </span>
                    ) : (
                      <span className={`font-display text-xs sm:text-sm font-semibold ${info.isHoliday ? "text-rose-400" : info.sessions.length ? "text-emerald-400" : "text-neutral-600"}`}>
                        {d}
                      </span>
                    )}
                    {hasExam && <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: EXAM_COLOR.dot }} />}
                    {hasAssignment && <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: ASSIGNMENT_COLOR.dot }} />}
                    {info.locked && !info.isHoliday && info.sessions.length > 0 && <Lock size={9} className="text-neutral-600 ml-auto sm:hidden" />}
                  </div>

                  {info.isHoliday ? (
                    <div>
                      {/* Mobile: compact dot only. sm+: full pill with label. */}
                      <span className="sm:hidden w-2.5 h-2.5 rounded-full bg-rose-500 inline-block" />
                      <div className="hidden sm:inline-block text-[10px] font-data tracking-wide px-2 py-1 rounded-md bg-rose-500/15 text-rose-300 border border-rose-500/30">
                        HOLIDAY
                      </div>
                      <div className="hidden sm:block text-[11px] text-neutral-500 mt-1.5 truncate">
                        {info.manualHoliday ? info.manualHoliday.name : "Weekend"}
                      </div>
                    </div>
                  ) : info.sessions.length > 0 ? (
                    <div>
                      <span className="sm:hidden w-2.5 h-2.5 rounded-full inline-block" style={{ backgroundColor: dotColor }} />
                      <div
                        className={`hidden sm:inline-block text-[10px] font-data tracking-wide px-2 py-1 rounded-md border ${
                          summary?.meta ? `${summary.meta.bg} ${summary.meta.text} ${summary.meta.border}` : "border-neutral-700 text-neutral-400"
                        }`}
                      >
                        {summary?.label?.toUpperCase()}
                      </div>
                      <div className="hidden sm:block text-[11px] text-neutral-500 mt-1.5 truncate">
                        {info.sessions.length} periods
                      </div>
                    </div>
                  ) : null}
                </button>
              );
            })}
          </div>
        </div>
        <p className="text-[11px] text-neutral-600 mt-3 font-data">
          Attendance can be marked only for dates after {ATTENDANCE_UNLOCK_AFTER}. Earlier dates show events only.
        </p>
      </div>

      {/* Day detail modal */}
      {selected && selectedKey && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-end sm:items-center justify-center p-0 sm:p-4" onClick={() => setSelectedKey(null)}>
          <div
            className="bg-neutral-950 border border-neutral-800 sm:rounded-2xl rounded-t-2xl w-full max-w-md max-h-[88vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-4 sm:px-5 py-4 border-b border-neutral-800 sticky top-0 bg-neutral-950">
              <div>
                <div className="font-display text-base sm:text-lg font-semibold text-white">
                  {new Date(selectedKey + "T00:00:00").toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })}
                </div>
                <div className="text-xs text-neutral-500 font-data">{selectedKey}</div>
              </div>
              <button onClick={() => setSelectedKey(null)} className="text-neutral-500 hover:text-white p-2 -mr-2">
                <X size={18} />
              </button>
            </div>

            <div className="p-4 sm:p-5 space-y-5">
              {selected.isHoliday && (
                <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3">
                  <div className="text-rose-300 text-sm font-medium">
                    {selected.manualHoliday ? selected.manualHoliday.name : "Weekend holiday"}
                  </div>
                  <div className="text-rose-400/70 text-xs mt-0.5">
                    {selected.manualHoliday ? "Special-occasion holiday" : "Automatically marked — Saturday & Sunday"}
                  </div>
                </div>
              )}

              {!selected.isHoliday && selected.locked && selected.sessions.length > 0 && (
                <div className="flex items-start gap-2.5 rounded-xl border border-neutral-800 bg-neutral-900/60 px-4 py-3">
                  <Lock size={14} className="text-neutral-500 mt-0.5 shrink-0" />
                  <div className="text-xs text-neutral-400">
                    Attendance marking isn't open for this date yet. Only exams, assignments, and holidays are visible here.
                  </div>
                </div>
              )}

              {!selected.isHoliday && !selected.locked && selected.sessions.length > 0 && (
                <div>
                  <div className="text-xs font-data tracking-widest text-neutral-500 uppercase mb-2">Today's classes</div>
                  <div className="space-y-3">
                    {selectedGroups.map(({ subject, periods }) => {
                      const presentCount = subjectPresentCount(selectedKey, subject, selected.sessions);
                      return (
                        <div key={subject} className="bg-neutral-900/60 border border-neutral-800 rounded-xl px-3 py-2.5">
                          <div className="flex items-center justify-between mb-1.5">
                            <span className="text-sm text-neutral-200 truncate">{subject}</span>
                            {periods.length > 1 && (
                              <span className="text-[10px] font-data text-neutral-500 shrink-0">{presentCount}/{periods.length} present</span>
                            )}
                          </div>
                          <div className="space-y-1.5">
                            {periods.map((period) => {
                              const status = recordMap[`${selectedKey}|${subject}|${period}`];
                              return (
                                <div key={period} className="flex items-center justify-between gap-2">
                                  {periods.length > 1 ? (
                                    <span className="text-xs text-neutral-500 font-data">Period {period}</span>
                                  ) : (
                                    <span className="text-xs text-neutral-600 font-data">Single period</span>
                                  )}
                                  <div className="flex gap-1.5 sm:gap-2 shrink-0">
                                    <MarkButton active={status === "present"} onClick={() => setMark(selectedKey, subject, period, "present")} icon={<Check size={14} />} color="emerald" label="Present" />
                                    <MarkButton active={status === "exempt"} onClick={() => setMark(selectedKey, subject, period, "exempt")} icon={<Clock size={14} />} color="amber" label="Exemption" />
                                    <MarkButton active={status === "absent"} onClick={() => setMark(selectedKey, subject, period, "absent")} icon={<X size={14} />} color="rose" label="Absent" />
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {selected.exams.length > 0 && (
                <div>
                  <div className="text-xs font-data tracking-widest text-neutral-500 uppercase mb-2">Exams</div>
                  <div className="space-y-2">
                    {selected.exams.map((e, idx) => (
                      <div key={idx} className={`flex items-start gap-2.5 rounded-xl border px-3 py-2.5 ${EXAM_COLOR.bg} border-neutral-800`}>
                        <span className="w-2 h-2 rounded-full mt-1.5 shrink-0" style={{ backgroundColor: EXAM_COLOR.dot }} />
                        <div className="min-w-0">
                          <div className="text-sm text-neutral-200">{e.title}</div>
                          <div className="text-xs text-neutral-500">{e.subject}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {selected.dueAssignments.length > 0 && (
                <div>
                  <div className="text-xs font-data tracking-widest text-neutral-500 uppercase mb-2">Assignments due</div>
                  <div className="space-y-2">
                    {selected.dueAssignments.map((a) => (
                      <div key={a.id} className={`flex items-start gap-2.5 rounded-xl border px-3 py-2.5 ${ASSIGNMENT_COLOR.bg} border-neutral-800`}>
                        <span className="w-2 h-2 rounded-full mt-1.5 shrink-0" style={{ backgroundColor: ASSIGNMENT_COLOR.dot }} />
                        <div className="min-w-0">
                          <div className="text-sm text-neutral-200">{a.content}</div>
                          <div className="text-xs text-neutral-500">{a.subject} · Due {a.date}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Assignment panel: the only form in this app */}
      {showAssignmentPanel && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-end sm:items-center justify-center p-0 sm:p-4" onClick={() => setShowAssignmentPanel(false)}>
          <div className="bg-neutral-950 border border-neutral-800 sm:rounded-2xl rounded-t-2xl w-full max-w-lg max-h-[88vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between px-4 sm:px-5 py-4 border-b border-neutral-800 sticky top-0 bg-neutral-950">
              <div className="font-display text-base sm:text-lg font-semibold text-white">Assignments</div>
              <button onClick={() => setShowAssignmentPanel(false)} className="text-neutral-500 hover:text-white p-2 -mr-2">
                <X size={18} />
              </button>
            </div>

            <div className="p-4 sm:p-5 space-y-5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  placeholder="Content"
                  value={form.content}
                  onChange={(e) => setForm({ ...form, content: e.target.value })}
                  className="bg-neutral-900 border border-neutral-800 rounded-lg px-3 py-2.5 text-sm text-neutral-200 col-span-1 sm:col-span-2"
                />
                <input
                  placeholder="Subject"
                  value={form.subject}
                  onChange={(e) => setForm({ ...form, subject: e.target.value })}
                  className="bg-neutral-900 border border-neutral-800 rounded-lg px-3 py-2.5 text-sm text-neutral-200"
                />
                <div>
                  <label className="text-[10px] font-data text-neutral-500 block mb-1">Last date for submission</label>
                  <input
                    type="date"
                    value={form.date}
                    onChange={(e) => setForm({ ...form, date: e.target.value })}
                    className="bg-neutral-900 border border-neutral-800 rounded-lg px-3 py-2 text-sm text-neutral-200 w-full"
                  />
                </div>
              </div>
              <button onClick={addAssignment} className="w-full flex items-center justify-center gap-1.5 bg-blue-600 hover:bg-blue-500 transition text-white text-sm rounded-lg py-2.5">
                <Plus size={14} /> Add assignment
              </button>
              <div className="space-y-2">
                {assignments.slice().sort((a, b) => a.date.localeCompare(b.date)).map((a) => (
                  <div key={a.id} className="flex items-center justify-between gap-2 bg-neutral-900/60 border border-neutral-800 rounded-xl px-3 py-2.5">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: ASSIGNMENT_COLOR.dot }} />
                      <div className="min-w-0">
                        <div className="text-sm text-neutral-200 truncate">{a.content}</div>
                        <div className="text-xs text-neutral-500 font-data">Due {a.date} · {a.subject}</div>
                      </div>
                    </div>
                    <button onClick={() => setAssignments((prev) => prev.filter((x) => x.id !== a.id))} className="text-neutral-500 hover:text-rose-400 p-2 -mr-1 shrink-0">
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function LegendDot({ color, label }: { color: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: color }} />
      {label}
    </span>
  );
}

interface MarkButtonProps {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  color: MarkColor;
  label: string;
}

function MarkButton({ active, onClick, icon, color, label }: MarkButtonProps) {
  const colorMap: Record<MarkColor, string> = {
    emerald: active ? "bg-emerald-500/20 border-emerald-500 text-emerald-300" : "border-neutral-700 text-neutral-500 hover:border-emerald-500/50 hover:text-emerald-400",
    amber: active ? "bg-amber-500/20 border-amber-500 text-amber-300" : "border-neutral-700 text-neutral-500 hover:border-amber-500/50 hover:text-amber-400",
    rose: active ? "bg-rose-500/20 border-rose-500 text-rose-300" : "border-neutral-700 text-neutral-500 hover:border-rose-500/50 hover:text-rose-400",
  };
  return (
    <button onClick={onClick} title={label} aria-label={label} className={`p-2 sm:p-1.5 rounded-lg border transition ${colorMap[color]}`}>
      {icon}
    </button>
  );
}