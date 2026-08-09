"use client";

import { useState } from "react";
import SideBar, { TabType } from "@/components/Sidebar";
import NavBar from "@/components/Bottombar";
import AttendanceView from "@/components/views/Attendance";
import TimetableCalendarView from "@/components/views/TimetableCalendar";
import Course from "@/components/views/Courses";
import QuestionBank from "@/components/views/QuestionBank";

export default function DashboardPage() {
  const [activeTab, setActiveTab] = useState<TabType>("attendance");

  // View lookup map
  const renderView = () => {
    switch (activeTab) {
      case "attendance":
        return <AttendanceView />;
      case "timetable-calendar":
        return <TimetableCalendarView />;
      case "courses":
        return <Course />;
      case "question-bank":
        return <QuestionBank />;
      default:
        return <AttendanceView />;
    }
  };

  return (
    <div className="page flex h-screen overflow-hidden bg-stone-950">
      {/* Sidebar with state management */}
      <SideBar activeTab={activeTab} setActiveTab={setActiveTab} />

      {/* Main content dynamically renders active view */}
      <main className="pb-25 md:pb-0 flex-1 font-['Outfit'] overflow-y-auto p-6">
        {renderView()}
        <NavBar activeTab={activeTab} setActiveTab={setActiveTab} />
      </main>
    </div>
  );
}