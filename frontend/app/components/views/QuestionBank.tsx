"use client";

import { useMemo, useState } from "react";
import { Search, Download, X, ChevronRight, Zap, FileText } from "lucide-react";

// ---------------------------------------------------------------------------
// DATA — edit this to add subjects and question papers. `url` should point to
// the PDF (local /public path or an external link).
// ---------------------------------------------------------------------------
interface Paper {
  year: number;
  url: string;
  label?: string;
}

interface Subject {
  code: string;
  name: string;
  papers: Paper[];
}

const SUBJECTS: Subject[] = [
  {
    code: "23Z301",
    name: "Linear Algebra",
    papers: [
      { year: 2026, url: "#" },
      { year: 2025, url: "#" },
      { year: 2024, url: "#" },
    ],
  },
  {
    code: "23Z302",
    name: "Computer Organization and Architecture",
    papers: [
      { year: 2025, url: "#" },
      { year: 2024, url: "#" },
    ],
  },
  {
    code: "23Z303",
    name: "Data Structures",
    papers: [
      { year: 2026, url: "#" },
      { year: 2025, url: "#" },
      { year: 2024, url: "#" },
    ],
  },
  {
    code: "23Z304",
    name: "Discrete Structures",
    papers: [
      { year: 2026, url: "#" },
      { year: 2025, url: "#" },
      { year: 2024, url: "#" },
    ],
  },
  {
    code: "23Z305",
    name: "Engineering Economics",
    papers: [
      { year: 2026, url: "#" },
      { year: 2025, url: "#" },
      { year: 2024, url: "#" },
    ],
  },
];

// Neon palette — each subject cycles through these.
const NEON = [
  { hex: "#22d3ee", text: "text-cyan-300", from: "from-cyan-400", to: "to-blue-500" },
  { hex: "#f472b6", text: "text-pink-300", from: "from-pink-400", to: "to-fuchsia-500" },
  { hex: "#a3e635", text: "text-lime-300", from: "from-lime-400", to: "to-green-500" },
  { hex: "#c084fc", text: "text-violet-300", from: "from-violet-400", to: "to-purple-500" },
  { hex: "#fb923c", text: "text-orange-300", from: "from-orange-400", to: "to-amber-500" },
  { hex: "#38bdf8", text: "text-sky-300", from: "from-sky-400", to: "to-cyan-500" },
];

export default function QuestionBank() {
  const [search, setSearch] = useState("");
  const [yearFilter, setYearFilter] = useState<number | "all">("all");
  const [activeSubject, setActiveSubject] = useState<Subject | null>(null);

  const allYears = useMemo(() => {
    const years = new Set<number>();
    SUBJECTS.forEach((s) => s.papers.forEach((p) => years.add(p.year)));
    return Array.from(years).sort((a, b) => b - a);
  }, []);

  const filteredSubjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    return SUBJECTS.filter((s) => {
      const matchesSearch = !q || s.name.toLowerCase().includes(q) || s.code.toLowerCase().includes(q);
      const matchesYear = yearFilter === "all" || s.papers.some((p) => p.year === yearFilter);
      return matchesSearch && matchesYear;
    });
  }, [search, yearFilter]);

  const activeColor = activeSubject ? NEON[SUBJECTS.indexOf(activeSubject) % NEON.length] : NEON[0];
  const activePapers = activeSubject
    ? activeSubject.papers
        .filter((p) => yearFilter === "all" || p.year === yearFilter)
        .slice()
        .sort((a, b) => b.year - a.year)
    : [];

  return (
    <div className="w-full min-h-screen bg-black text-neutral-200 p-1 sm:p-5 md:p-8 pb-28 md:pb-8 relative overflow-hidden">
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap');
        .font-display { font-family: 'Space Grotesk', sans-serif; }
        .font-data { font-family: 'JetBrains Mono', monospace; }
        .no-scrollbar::-webkit-scrollbar { display: none; }
        .no-scrollbar { -ms-overflow-style: none; scrollbar-width: none; }
        @keyframes neonPulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.55; } }
        .neon-pulse { animation: neonPulse 2.4s ease-in-out infinite; }
        @keyframes floatGlow { 0%, 100% { transform: translate(0,0); } 50% { transform: translate(20px,-16px); } }
      `}</style>

      {/* Ambient background glows */}
      <div
        className="pointer-events-none absolute -top-24 -left-24 w-72 h-72 rounded-full opacity-20 blur-3xl"
        style={{ background: "radial-gradient(circle, #22d3ee, transparent 70%)", animation: "floatGlow 9s ease-in-out infinite" }}
      />
      <div
        className="pointer-events-none absolute top-40 -right-16 w-72 h-72 rounded-full opacity-20 blur-3xl"
        style={{ background: "radial-gradient(circle, #f472b6, transparent 70%)", animation: "floatGlow 11s ease-in-out infinite reverse" }}
      />

      <div className="mx-auto relative">
        {/* Header */}
        <div className="mb-6 sm:mb-7">
          <div className="flex items-center gap-2 mb-2">
            <Zap size={14} className="text-cyan-400 neon-pulse" style={{ filter: "drop-shadow(0 0 6px #22d3ee)" }} />
            <span className="font-data text-[10px] sm:text-xs tracking-[0.2em] uppercase text-neutral-500">Question Bank</span>
          </div>
          <h1
            className="font-display text-3xl sm:text-4xl md:text-5xl font-extrabold bg-gradient-to-r from-cyan-300 via-fuchsia-300 to-violet-400 bg-clip-text text-transparent"
            style={{ filter: "drop-shadow(0 0 18px rgba(168,85,247,0.35))" }}
          >
            Previous Year Papers
          </h1>
          <p className="text-neutral-500 text-sm mt-2 font-data">
            {SUBJECTS.length} subjects · {SUBJECTS.reduce((a, s) => a + s.papers.length, 0)} papers indexed
          </p>
        </div>

        {/* Search */}
        <div className="relative mb-4 group">
          <div className="absolute -inset-0.5 rounded-2xl bg-gradient-to-r from-cyan-500/30 via-fuchsia-500/30 to-violet-500/30 opacity-0 group-focus-within:opacity-100 blur transition duration-300" />
          <div className="relative flex items-center bg-neutral-950 border border-neutral-800 group-focus-within:border-transparent rounded-2xl px-4 py-3">
            <Search size={16} className="text-neutral-500 mr-3 shrink-0" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search subject name or code..."
              className="w-full bg-transparent text-sm text-neutral-200 placeholder:text-neutral-600 focus:outline-none"
            />
          </div>
        </div>

        {/* Year chips */}
        <div className="flex gap-2 overflow-x-auto no-scrollbar mb-6 sm:mb-7">
          <NeonChip label="All years" active={yearFilter === "all"} onClick={() => setYearFilter("all")} />
          {allYears.map((y) => (
            <NeonChip key={y} label={String(y)} active={yearFilter === y} onClick={() => setYearFilter(y)} />
          ))}
        </div>

        {/* Subject grid */}
        {filteredSubjects.length === 0 ? (
          <div className="text-center py-16 text-neutral-600">
            <FileText size={28} className="mx-auto mb-3 opacity-70" />
            <p className="text-[17px]">No records found.</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {filteredSubjects.map((s) => {
              const color = NEON[SUBJECTS.indexOf(s) % NEON.length];
              const paperCount = yearFilter === "all" ? s.papers.length : s.papers.filter((p) => p.year === yearFilter).length;
              return (
                <button
                  key={s.code}
                  onClick={() => setActiveSubject(s)}
                  className="group cursor-pointer relative text-left rounded-2xl p-px overflow-hidden transition-transform hover:-translate-y-0.5"
                  style={{ background: `linear-gradient(135deg, ${color.hex}55, transparent 60%)` }}
                >
                  <div
                    className="relative bg-neutral-950 rounded-2xl p-4 h-full transition-shadow duration-300"
                    style={{ boxShadow: `0 0 0 rgba(0,0,0,0)` }}
                    onMouseEnter={(e) => (e.currentTarget.style.boxShadow = `0 0 24px ${color.hex}40, inset 0 0 20px ${color.hex}0d`)}
                    onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "0 0 0 rgba(0,0,0,0)")}
                  >
                    <div className="flex items-start justify-between gap-2 mb-3">
                      <span
                        className={`font-data text-[11px] tracking-wide px-2 py-1 rounded-md border ${color.text}`}
                        style={{ borderColor: `${color.hex}55`, backgroundColor: `${color.hex}1a` }}
                      >
                        {s.code}
                      </span>
                      <ChevronRight
                        size={16}
                        className="text-neutral-700 group-hover:translate-x-0.5 transition shrink-0"
                        style={{ color: undefined }}
                      />
                    </div>
                    <div className="font-display text-white text-base font-semibold mb-1 leading-snug">{s.name}</div>
                    <div className="text-xs text-neutral-500 font-data">
                      {paperCount} paper{paperCount !== 1 ? "s" : ""} available
                    </div>
                    <div
                      className="h-0.5 w-8 rounded-full mt-3 transition-all duration-300 group-hover:w-full"
                      style={{ background: `linear-gradient(90deg, ${color.hex}, transparent)` }}
                    />
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Subject papers modal */}
      {activeSubject && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-end sm:items-center justify-center p-0 sm:p-4"
          onClick={() => setActiveSubject(null)}
        >
          <div
            className="relative w-full max-w-md max-h-[85vh] rounded-t-2xl sm:rounded-2xl p-px overflow-hidden"
            style={{ background: `linear-gradient(135deg, ${activeColor.hex}70, transparent 60%)` }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="bg-neutral-950 rounded-t-2xl sm:rounded-2xl w-full h-full overflow-y-auto"
              style={{ boxShadow: `0 0 40px ${activeColor.hex}30` }}
            >
              <div className="flex items-center justify-between px-4 sm:px-5 py-4 border-b border-neutral-900 sticky top-0 bg-neutral-950 z-10">
                <div className="min-w-0">
                  <span
                    className={`font-data text-[10px] tracking-wide px-2 py-0.5 rounded-md border inline-block mb-1.5 ${activeColor.text}`}
                    style={{ borderColor: `${activeColor.hex}55`, backgroundColor: `${activeColor.hex}1a` }}
                  >
                    {activeSubject.code}
                  </span>
                  <div className="font-display text-base sm:text-lg font-semibold text-white truncate">{activeSubject.name}</div>
                </div>
                <button onClick={() => setActiveSubject(null)} className="text-neutral-500 hover:text-white p-2 -mr-2 shrink-0">
                  <X size={18} />
                </button>
              </div>

              <div className="p-4 sm:p-5 space-y-2.5">
                {activePapers.length === 0 ? (
                  <div className="text-center py-10 text-neutral-600 text-sm">No papers for this filter.</div>
                ) : (
                  activePapers.map((p, idx) => (
                    <a
                      key={idx}
                      href={p.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-center justify-between gap-3 bg-neutral-900/60 border border-neutral-800 rounded-xl px-3.5 py-3 transition group/paper"
                      onMouseEnter={(e) => {
                        e.currentTarget.style.borderColor = `${activeColor.hex}70`;
                        e.currentTarget.style.boxShadow = `0 0 16px ${activeColor.hex}25`;
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.borderColor = "";
                        e.currentTarget.style.boxShadow = "";
                      }}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className="w-9 h-9 rounded-lg flex items-center justify-center shrink-0"
                          style={{ backgroundColor: `${activeColor.hex}1a` }}
                        >
                          <FileText size={16} style={{ color: activeColor.hex }} />
                        </div>
                        <div className="min-w-0">
                          <div className="text-sm text-neutral-200 font-medium">{p.label || "Question Paper"}</div>
                          <div className="text-xs text-neutral-500 font-data">{p.year}</div>
                        </div>
                      </div>
                      <Download size={15} className="text-neutral-500 group-hover/paper:text-white transition shrink-0" />
                    </a>
                  ))
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function NeonChip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={`whitespace-nowrap px-4 py-1.5 rounded-full text-xs font-data tracking-wide border transition shrink-0 ${
        active
          ? "text-white border-transparent bg-gradient-to-r from-cyan-500 via-fuchsia-500 to-violet-500"
          : "border-neutral-800 text-neutral-400 hover:border-neutral-600 hover:text-white"
      }`}
      style={active ? { boxShadow: "0 0 18px rgba(168,85,247,0.45)" } : undefined}
    >
      {label}
    </button>
  );
}