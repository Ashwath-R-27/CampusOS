"use client";

import { useMemo, useState } from "react";
import { Search, X, BookOpen, FlaskConical, Landmark, GraduationCap, Layers, Minus } from "lucide-react";
import Image from "next/image";
import NoData from "@/images/nodata.png";

interface CourseData {
  code: string;
  name: string;
  paper: "Theory" | "Practicals" | "Mandatory Course";
  credits: number;
    staff: string;
    staff_code: string;
}

const COURSES: CourseData[] = [
  { code: "23Z301", name: "Linear Algebra", paper: "Theory", credits: 4, staff: "Dr.Muthulakshmi A", staff_code: "C578" },
  { code: "23Z302", name: "Computer Organization and Architecture", paper: "Theory", credits: 4, staff: "Dr.Arul Anand N", staff_code: "C5816" },
  { code: "23Z303", name: "Data Structures", paper: "Theory", credits: 3, staff: "Dr. Veerakumar S", staff_code: "C6594" },
  { code: "23Z304", name: "Discrete Structures", paper: "Theory", credits: 4, staff: "Dr.Bindhu R", staff_code: "C3580" },
  { code: "23Z305", name: "Engineering Economics", paper: "Theory", credits: 4, staff: "Dr.Nanda Gopal L", staff_code: "C6115" },
  { code: "23Z310", name: "Object Oriented Programming Laboratory", paper: "Practicals", credits: 2, staff: "Ms.Umarani P", staff_code: "C6598" },
  { code: "23Z311", name: "Data Structures Laboratory", paper: "Practicals", credits: 2, staff: "Dr.Veerakumar S", staff_code: "C6594" },
  { code: "23K312", name: "Environmental Science", paper: "Mandatory Course", credits: 0, staff: "Dr.Vigneswaran C", staff_code: "C5513" },
  { code: "23TC01", name: "Heritage of Tamils", paper: "Mandatory Course", credits: 1, staff: "NO", staff_code: "NO" },
  { code: "23Q313", name: "Building Communication Skills", paper: "Practicals", credits: 1, staff: "NO", staff_code: "NO" },
  { code: "23Z315", name: "Activity Point Programme", paper: "Mandatory Course", credits: 0, staff: "NO", staff_code: "NO" },
];

const FILTERS: ("All" | CourseData["paper"])[] = ["All", "Theory", "Practicals", "Mandatory Course"];

const PAPER_STYLE: Record<CourseData["paper"], { badge: string; glow: string; icon: React.ElementType }> = {
  Theory: { badge: "border-indigo-500/40 text-purple-300 bg-violet-500/10", glow: "#818cf8", icon: BookOpen },
  Practicals: { badge: "border-amber-500/40 text-orange-300 bg-amber-500/10", glow: "#fbbf24", icon: FlaskConical },
  "Mandatory Course": { badge: "border-emerald-500/40 text-teal-300 bg-emerald-500/10", glow: "#34d399", icon: Landmark },
};

export default function Course() {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("All");
  const [selectedCourse, setSelectedCourse] = useState<CourseData | null>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return COURSES.filter((c) => {
      const matchesFilter = filter === "All" || c.paper === filter;
      const matchesSearch = !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase().includes(q);
      return matchesFilter && matchesSearch;
    });
  }, [search, filter]);

  const totalCredits = useMemo(() => COURSES.reduce((sum, c) => sum + c.credits, 0), []);

  return (
    <div className="min-h-screen w-full bg-black text-white p-1 md:p-8 font-outfit">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 mb-6">
        <div>
          <div className="flex items-center gap-2 text-gray-500 text-xs tracking-widest uppercase mb-1">
            <Layers size={13} />
            This semester
          </div>
          <h1 className="font-bold text-3xl md:text-4xl">Courses</h1>
        </div>
        <div className="flex items-center gap-2 bg-gray-900/60 border border-gray-800 rounded-2xl px-4 py-2.5 self-start">
          <GraduationCap size={18} className="text-emerald-400" />
          <div className="text-sm">
            <span className="text-white font-bold">{totalCredits}</span>
            <span className="text-gray-500"> total credits · {COURSES.length} courses</span>
          </div>
        </div>
      </div>

      {/* Search */}
      <div className="relative mb-4">
        <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-500" />
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search course name or code..."
          className="w-full bg-gray-900/50 border border-gray-800 focus:border-blue-500/50 rounded-2xl pl-10 pr-4 py-3 text-sm text-white placeholder:text-gray-600 focus:outline-none transition"
        />
      </div>

      {/* Filter chips */}
      <div className="flex gap-2 overflow-x-auto mb-6" style={{ scrollbarWidth: "none" }}>
        {FILTERS.map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`whitespace-nowrap px-4 py-1.5 rounded-full text-xs font-semibold border transition shrink-0 ${
              filter === f
                ? "bg-blue-600 border-blue-600 text-white"
                : "border-gray-800 text-gray-400 hover:border-gray-600 hover:text-white"
            }`}
          >
            {f}
          </button>
        ))}
      </div>

      {/* Course grid */}
      {filtered.length === 0 ? (
        <div className="text-center py-20 text-gray-600">
          <BookOpen size={28} className="mx-auto mb-3 opacity-80" />
          <p className="text-sm font-medium">No courses found.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          {filtered.map((c) => (
            <CourseCard key={c.code} course={c} onClick={() => setSelectedCourse(c)} />
          ))}
        </div>
      )}

      {/* Course detail popup */}
      {selectedCourse && (
        <div
          className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setSelectedCourse(null)}
        >
          <div
            className="bg-gray-950 border border-gray-800 rounded-2xl w-full max-w-lg max-h-[85vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-5 py-4 border-b border-gray-800 sticky top-0 bg-gray-950">
              <div className="min-w-0">
                <span
                  className={`text-[11px] font-bold px-2 py-0.5 rounded-full border inline-block mb-1.5 ${PAPER_STYLE[selectedCourse.paper].badge}`}
                >
                  {selectedCourse.code}
                </span>
                <div className="font-bold text-lg text-white truncate">{selectedCourse.name}</div>
              </div>
              <button onClick={() => setSelectedCourse(null)} className="text-gray-500 hover:text-white p-2 -mr-2 shrink-0">
                <X size={18} />
              </button>
            </div>

            {/* ------------------------------------------------------------ */}
            {/* COURSE DETAIL CONTENT GOES HERE.                              */}
            {/* `selectedCourse` gives you { code, name, paper, credits } —   */}
            {/* build out syllabus, resources, staff, etc. in this space.     */}
            {/* ------------------------------------------------------------ */}
            <div className=" grid place-items-center p-5 text-sm text-gray-400">
                { selectedCourse.staff_code === "NO" ? (
                    <div className="text-center">
                        <h2 className="font-bold text-white text-xl md:text-2xl font-['Courier']">NO DATA</h2>
                        <Image src={NoData} alt="No Data" className="mx-auto w-70 h-auto opacity-80" />
                    </div>) : (
                <>
                <h2 className="font-bold text-white pb-4 text-sm">HANDLING FACULTY</h2>
                <div className="rounded-[50%] p-2 text-center">
                    <img src={`https://www.psgtech.edu/educms/upload/faculty/${selectedCourse.staff_code}`} className="w-25 h-30 rounded-[50%]"/>
                </div>
                <div>
                    <span className="font-bold text-sm">{selectedCourse.staff}</span>
                </div>
                <form className="pt-4" action="/courseplan" method="POST">
                    <input type="hidden" name="course_code" value={selectedCourse.code} />
                    <button
                        type="submit"
                        className="group relative cursor-pointer rounded-3xl border border-cyan-500/40 bg-cyan-500/10 px-5 py-2 font-bold text-cyan-300 transition-all duration-300 hover:text-white hover:border-cyan-400 hover:-translate-y-0.5 active:translate-y-0"
                        style={{ boxShadow: "0 0 0 rgba(34,211,238,0)" }}
                        onMouseEnter={(e) => (e.currentTarget.style.boxShadow = "0 0 22px rgba(34,211,238,0.55), 0 0 6px rgba(34,211,238,0.4)")}
                        onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "0 0 0 rgba(34,211,238,0)")}
                        >
                        <span className="relative z-10">View Course Plan</span>
                        <span className="absolute inset-0 rounded-3xl bg-gradient-to-r from-cyan-400/0 via-cyan-400/20 to-cyan-400/0 opacity-0 group-hover:opacity-100 transition-opacity duration-300" />
                    </button>
                </form>
                </>
                )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function CourseCard({ course, onClick }: { course: CourseData; onClick: () => void }) {
  const { code, name, paper, credits } = course;
  const style = PAPER_STYLE[paper];
  const Icon = style.icon;

  return (
    <button
      onClick={onClick}
      className="group cursor-pointer relative text-left rounded-2xl p-px overflow-hidden transition-transform duration-300 hover:-translate-y-1"
      style={{ background: `linear-gradient(135deg, ${style.glow}40, transparent 65%)` }}
    >
      <div
        className="relative bg-gray-950 rounded-2xl p-5 h-full flex flex-col gap-3 transition-shadow duration-300"
        onMouseEnter={(e) => (e.currentTarget.style.boxShadow = `0 8px 30px -8px ${style.glow}35`)}
        onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "none")}
      >
        <div className="flex items-center justify-between">
          <h3 className="font-bold text-gray-500 text-sm tracking-wide group-hover:text-gray-300 transition">{code}</h3>
          <div
            className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0 transition-colors"
            style={{ backgroundColor: `${style.glow}1a` }}
          >
            <Icon size={15} style={{ color: style.glow }} />
          </div>
        </div>

        <h2 className="font-bold text-left text-xl leading-snug text-white group-hover:text-blue-400 transition-colors">
          {name}
        </h2>

        <div className="flex items-center gap-2 mt-auto pt-1">
          <span className={`px-2.5 py-1 rounded-full border text-[11px] font-bold ${style.badge}`}>{paper}</span>
          <span className="text-emerald-400 text-[13px] font-semibold">Credits: {credits}</span>
        </div>

        <div
          className="h-0.5 w-8 rounded-full transition-all duration-300 group-hover:w-full"
          style={{ background: `linear-gradient(90deg, ${style.glow}, transparent)` }}
        />
      </div>
    </button>
  );
}