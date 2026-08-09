"use client";

import { useState } from "react";
import { CalendarCheck, Calendar, LayoutGrid, X, BookOpen, Database, CalendarClock, FileCheck, GraduationCap, InfoIcon, Settings, CalendarDays, Sparkles } from "lucide-react";

export type TabType =
  | "attendance"
  | "timetable-calendar"
  | "courses"
  | "question-bank"
  | "exam-timetable"
  | "lab-report"
  | "internal-marks"
  | "cgpa"
  | "events"
  | "info"
  | "settings";

interface NavbarProps {
  activeTab: TabType;
  setActiveTab: (tab: TabType) => void;
}

export default function NavBar({ activeTab, setActiveTab }: NavbarProps) {
  const [showModules, setShowModules] = useState(false);

  // Call this from inside your module buttons' onClick so the sheet
  // always closes after a selection, e.g.:
  // onClick={() => selectModule("cgpa")}
  function selectModule(tab: TabType) {
    setActiveTab(tab);
    setShowModules(false);
  }

  return (
    <>
      {/* Bottom nav bar */}
      <div className="min-[850px]:hidden fixed bottom-[calc(env(safe-area-inset-bottom,0px)+12px)] left-1/2 -translate-x-1/2 w-[calc(100%-2rem)] max-w-[420px] z-40 bg-neutral-950/90 border border-zinc-200/50 dark:border-zinc-800/80 rounded-[26px] p-1 shadow-[0_12px_35px_-8px_rgba(0,0,0,0.12)] dark:shadow-[0_12px_35px_-8px_rgba(0,0,0,0.55)] flex items-center justify-around mobile-bottom-nav-bar">
        <Bottombtns tabId="attendance" activeTab={activeTab} onClick={setActiveTab} icon={CalendarCheck} label="Attendance" />
        <Bottombtns tabId="timetable-calendar" activeTab={activeTab} onClick={setActiveTab} icon={Calendar} label="Timetable" />
        <button
          type="button"
          onClick={() => setShowModules(true)}
          className="py-1 px-4 w-[30%] rounded-3xl border transition-all duration-300 ease-in-out grid place-items-center text-gray-400 hover:bg-gray-500/20 border-transparent"
        >
          <LayoutGrid className="h-6 w-6 shrink-0" aria-hidden="true" />
          <span className="text-[11px]">Modules</span>
        </button>
      </div>

      {/* Backdrop */}
      <div
        className={`min-[850px]:hidden fixed inset-0 z-45 bg-black/60 transition-opacity duration-300 ${
          showModules ? "opacity-100 pointer-events-auto" : "opacity-0 pointer-events-none"
        }`}
        onClick={() => setShowModules(false)}
      />

      {/* Sliding sheet — Instagram-style, slides fully up from off-screen */}
      <div
        className={`min-[850px]:hidden fixed left-0 right-0 bottom-0 z-46 bg-neutral-950 border-t border-zinc-800 rounded-t-[28px] pt-3 pb-[calc(env(safe-area-inset-bottom,0px)+16px)] px-4 transition-transform duration-300 ease-out ${
          showModules ? "translate-y-0" : "translate-y-full"
        }`}
      >
        {/* Drag handle */}
        <div className="w-10 h-1.5 bg-zinc-700 rounded-full mx-auto mb-3" />

        <div className="flex items-center justify-between mb-4">
          <span className="text-sm font-semibold text-white">Modules</span>
          <button onClick={() => setShowModules(false)} className="text-gray-400 p-1">
            <X className="h-5 w-5" />
          </button>
        </div>
        <div className="max-h-[40vh] overflow-y-auto scrollbar-none">
          <div className="p-1">
            <h2 className="text-gray-300 font-bold text-[12px]">STUDY</h2>
            <div className="p-2 py-4 grid gap-6 grid-cols-2">
                <Modulebtns tabId="attendance" parent="Study" activeTab={activeTab} onClick={setActiveTab} icon={CalendarCheck} label="Attendance" />
                <Modulebtns tabId="timetable-calendar" parent="Study" activeTab={activeTab} onClick={setActiveTab} icon={Calendar} label="Smart Calendar" />
                <Modulebtns tabId="courses" parent="Study" activeTab={activeTab} onClick={setActiveTab} icon={BookOpen} label="Courses" />
                <Modulebtns tabId="question-bank" parent="Study" activeTab={activeTab} onClick={setActiveTab} icon={Database} label="Question Bank" />
            </div>
          </div>
          <div className="p-1">
            <h2 className="text-gray-300 font-bold text-[12px]">ASSESSMENTS</h2>
            <div className="p-2 py-4 grid gap-6 grid-cols-2">
                <Modulebtns tabId="exam-timetable" parent="Assessment" activeTab={activeTab} onClick={setActiveTab} icon={CalendarClock} label="Timetable" />
                <Modulebtns tabId="internal-marks" parent="Assessment" activeTab={activeTab} onClick={setActiveTab} icon={FileCheck} label="Internal Marks" />
                <Modulebtns tabId="cgpa" parent="Assessment" activeTab={activeTab} onClick={setActiveTab} icon={GraduationCap} label="CGPA" />
            </div>
          </div>
          <div className="p-1">
            <h2 className="text-gray-300 font-bold text-[12px]">TOOLS</h2>
            <div className="p-2 py-4 grid gap-6 grid-cols-2">
                <Modulebtns tabId="lab-report" parent="Tools" activeTab={activeTab} onClick={setActiveTab} icon={Sparkles} label="Lab Report Generator" />
            </div>
          </div>
          <div className="p-1">
            <h2 className="text-gray-300 font-bold text-[12px]">EVENTS</h2>
            <div className="p-2 py-4 grid gap-6 grid-cols-2">
                <Modulebtns tabId="events" parent="Events" activeTab={activeTab} onClick={setActiveTab} icon={CalendarDays} label="Events" />
            </div>
          </div>
          <div className="p-1">
            <h2 className="text-gray-300 font-bold text-[12px]">ACCOUNT</h2>
            <div className="p-2 py-4 grid gap-6 grid-cols-2">
                <Modulebtns tabId="info" parent="Account" activeTab={activeTab} onClick={setActiveTab} icon={InfoIcon} label="Your Info" />
                <Modulebtns tabId="settings" parent="Account" activeTab={activeTab} onClick={setActiveTab} icon={Settings} label="Settings" />
            </div>
          </div>
        </div>
      </div>
    </>
  );
}

interface B_btnProps {
  tabId: TabType;
  activeTab: TabType;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
}

function Bottombtns({ tabId, activeTab, onClick, icon: Icon, label }: B_btnProps) {
  const isActive = activeTab === tabId;

  return (
    <button
      type="button"
      onClick={() => onClick(tabId)}
      className={`py-1 px-4 w-[30%] rounded-3xl border transition-all duration-300 ease-in-out grid place-items-center ${
        isActive
          ? "font-bold bg-gray-950/95 text-cyan-400 border-cyan-500 scale-[1.02] shadow-[0_0_15px_rgba(6,182,212,0.4)]"
          : "text-gray-400 hover:bg-gray-500/20 border-transparent scale-[0.90]"
      }`}
    >
      <Icon
        className={`h-6 w-6 shrink-0 transition-all duration-300 ${
          isActive ? "drop-shadow-[0_0_8px_rgba(34,211,238,0.9)] text-cyan-300" : ""
        }`}
        aria-hidden="true"
      />
      <span
        className={`text-[11px] transition-all duration-300 ${
          isActive ? "drop-shadow-[0_0_6px_rgba(34,211,238,0.9)] text-cyan-300" : ""
        }`}
      >
        {label}
      </span>
    </button>
  );
}

interface ModulebtnProps {
  tabId: TabType;
  activeTab: TabType;
  parent: string;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
}

function Modulebtns({ tabId, activeTab, parent, onClick, icon: Icon, label }: ModulebtnProps) {
  const isActive = activeTab === tabId;

  return (
    <button
      type="button"
      onClick={() => onClick(tabId)}
      className={`py-4 font-bold px-4 rounded-3xl border transition-all duration-300 ease-in-out flex gap-3 items-center ${
        isActive
          ? "font-bold bg-gray-950/95 text-cyan-400 border-cyan-500 shadow-[0_0_15px_rgba(6,182,212,0.4)]"
          : (parent==="Study")?"text-yellow-300 bg-amber-200/20 border-yellow-500/50"
          : (parent==="Assessment")?"text-purple-400 bg-violet-500/15 border-indigo-500/50"
          : (parent==="Tools")?"bg-gradient-to-tr from-[#22c55e] via-[#0e7490] to-[#3b82f6] text-white border-transparent"
          :"text-teal-500 bg-green-200/10 border-emerald-600/50"
      }`}
    >
      <Icon
        className={`h-6 w-6 shrink-0 transition-all duration-300 ${
          isActive ? "drop-shadow-[0_0_8px_rgba(34,211,238,0.9)] text-cyan-300" : ""
        }`}
        aria-hidden="true"
      />
      <span
        className={`text-[11px] transition-all duration-300 ${
          isActive ? "drop-shadow-[0_0_6px_rgba(34,211,238,0.9)] text-cyan-300" : ""
        }`}
      >
        {label}
      </span>
    </button>
  );
}