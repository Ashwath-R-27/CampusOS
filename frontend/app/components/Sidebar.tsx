"use client";

import {
  RefreshCcw,
  Menu,
  CalendarCheck,
  Calendar,
  BookOpen,
  Database,
  CalendarClock,
  FileCheck,
  GraduationCap,
  Info,
  SlidersHorizontal,
  Power,
  Sparkles,
  CalendarDays,
} from "lucide-react";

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

interface SidebarProps {
  activeTab: TabType;
  setActiveTab: (tab: TabType) => void;
}

export default function SideBar({ activeTab, setActiveTab }: SidebarProps) {
  return (
    <aside className="ml-5 hidden min-[850px]:flex flex-col my-2 h-[calc(100vh-1rem)] w-1/5 min-w-[300px] font-medium border border-stone-400 bg-neutral-900 rounded-3xl text-white shrink-0 overflow-hidden">
      {/* Header Header */}
      <div className="p-5 flex items-center justify-between w-full">
        <h2 className="text-white font-bold">Ecampus</h2>
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="group rounded-2xl flex items-center gap-1 cursor-pointer text-[14px] font-bold hover:text-stone-300 transition-colors"
          >
            <RefreshCcw className="h-3.5 w-3.5 transition-transform group-hover:rotate-180 duration-500" />
            Sync
          </button>
          <button
            type="button"
            aria-label="Open menu"
            className="cursor-pointer group p-1 rounded-2xl"
          >
            <Menu className="h-4 w-4 stroke-[1.9] transition-transform group-hover:scale-110" />
          </button>
        </div>
      </div>

      {/* Semester Info Card */}
      <div className="m-4 rounded-2xl border border-blue-300 bg-gray-900/70 py-3 px-1">
        <div className="flex justify-between text-[12px] p-1">
          <h2>CURRENT SEMESTER</h2>
          <span className="font-bold text-blue-400">III ODD SEMESTER</span>
        </div>
        <button className="flex justify-between cursor-pointer transition-all duration-200 ease-in-out w-full hover:bg-gray-300/15 p-1 px-3 text-[14px]">
          <h2>Attendance</h2>
          <span className="text-green-600 font-bold">99%</span>
        </button>
        <button className="flex justify-between cursor-pointer transition-all duration-200 ease-in-out w-full hover:bg-gray-300/15 p-1 px-3 text-[14px]">
          <h2>Credits</h2>
          <span className="font-bold">23</span>
        </button>
      </div>

      <hr className="my-4 border-stone-700" />

      {/* Navigation Sections */}
      <div className="flex-1 overflow-y-auto min-h-0 custom-scrollbar">
        <NavSection title="STUDY">
            <NavItem tabId="attendance" activeTab={activeTab} onClick={setActiveTab} icon={CalendarCheck} label="Attendance" />
            <NavItem tabId="timetable-calendar" activeTab={activeTab} onClick={setActiveTab} icon={Calendar} label="Timetable Calender" />
            <NavItem tabId="courses" activeTab={activeTab} onClick={setActiveTab} icon={BookOpen} label="Courses" />
            <NavItem tabId="question-bank" activeTab={activeTab} onClick={setActiveTab} icon={Database} label="Question Bank" />
        </NavSection>

        <NavSection title="ASSESSMENTS">
            <NavItem tabId="exam-timetable" activeTab={activeTab} onClick={setActiveTab} icon={CalendarClock} label="Timetable" />
            <NavItem tabId="internal-marks" activeTab={activeTab} onClick={setActiveTab} icon={FileCheck} label="Internal Marks" />
            <NavItem tabId="cgpa" activeTab={activeTab} onClick={setActiveTab} icon={GraduationCap} label="CGPA and End Semester Marks" />
        </NavSection>

        <NavSection title="TOOLS">
            <NavItem tabId="lab-report" activeTab={activeTab} onClick={setActiveTab} icon={Sparkles} label="Lab Report Generator" />
        </NavSection>

        <NavSection title="EVENTS">
            <NavItem tabId="events" activeTab={activeTab} onClick={setActiveTab} icon={CalendarDays} label="Events" />
        </NavSection>

        <NavSection title="ACCOUNT">
            <NavItem tabId="info" activeTab={activeTab} onClick={setActiveTab} icon={Info} label="Your Info" />
            <NavItem tabId="settings" activeTab={activeTab} onClick={setActiveTab} icon={SlidersHorizontal} label="Settings" />
            <NavItem tabId="logout" activeTab={activeTab} onClick={() => console.log("Logout")} icon={Power} label="Logout" />
        </NavSection>
      </div>
    </aside>
  );
}

{/* Subcomponents */}

function NavSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="p-4 flex flex-col gap-1.5">
      <h2 className="text-gray-300 text-[12px] font-bold">{title}</h2>
      {children}
    </div>
  );
}

interface NavItemProps {
  tabId: TabType | "logout";
  activeTab: TabType;
  onClick: (tab: TabType) => void;
  icon: React.ElementType;
  label: string;
}

function NavItem({ tabId, activeTab, onClick, icon: Icon, label }: NavItemProps) {
  const isActive = activeTab === tabId;

  return(
    <button
        type="button"
        onClick={() => tabId !== "logout" && onClick(tabId)}
        className={`flex items-center gap-3 p-2 w-full cursor-pointer rounded-xl border transition-all duration-200 ease-in-out ${
          isActive
            ? "bg-gray-900/70 border-blue-300 text-blue-400 font-semibold"
            : "text-gray-400 border-transparent hover:text-white hover:bg-gray-400/10"
        }`}
      >
        <Icon className="h-5 w-5 shrink-0" aria-hidden="true" />
        <span className="text-left">{label}</span>
    </button>
  );
}