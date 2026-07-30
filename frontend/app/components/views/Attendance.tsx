// components/views/AttendanceView.tsx
"use client";
import "../../dashboard/table.css"
export default function AttendanceView() {
  return (
    <div className="md:p-6 text-white flex flex-col">
      <h1 className="text-3xl font-bold mb-4">Attendance Overview</h1>
      <p className="italic font-medium text-amber-500">Monitor your class attendance and predict your future attendance percentage.</p>
      <div className="p-4 rounded-2xl border border-stone-400 mt-10 w-[50%] flex gap-2 items-center">
        <AttendanceCircle percentage={85} />
        <h2 className="font-bold text-xl">Overall Attendance Percentage</h2>
      </div>
      <div className="atted-tbl mt-10">
        <table className="w-full">
          <thead>
            <tr><th>CODE</th><th>COURSE</th><th>TOTAL</th><th>PRESENT</th><th>ABSENT</th><th>%</th><th>%(MED)</th><th>PREDICTOR</th></tr>
          </thead>
          <tbody>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
            <tr><td>23Z201</td><td>Transforms and its applications</td><td>14</td><td>14</td><td>0</td><td>99</td><td></td><td></td></tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}


interface AttendanceCircleProps {
  percentage: number; // e.g., 82
  size?: number;      // diameter in pixels
  strokeWidth?: number;
}

export function AttendanceCircle({
  percentage,
  size = 120,
  strokeWidth = 10,
}: AttendanceCircleProps) {
  const validPercentage = Math.min(100, Math.max(0, percentage));

  // Circle dimensions math
  const center = size / 2;
  const radius = center - strokeWidth;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (validPercentage / 100) * circumference;

  // Updated color logic based on thresholds:
  // Below 75% -> Red
  // Below 85% -> Yellow/Amber
  // 85% and above -> Green
  const getColorScheme = (val: number) => {
    if (val < 75) {
      return { 
        stroke: "stroke-rose-500", 
        text: "text-rose-600 dark:text-rose-400" 
      };
    }
    if (val < 85) {
      return { 
        stroke: "stroke-amber-500", 
        text: "text-amber-600 dark:text-amber-400" 
      };
    }
    return { 
      stroke: "stroke-emerald-500", 
      text: "text-emerald-600 dark:text-emerald-400" 
    };
  };

  const { stroke, text } = getColorScheme(validPercentage);

  return (
    <div className="relative inline-flex items-center justify-center">
      <svg
        width={size}
        height={size}
        className="transform -rotate-90 transition-all duration-500 ease-out"
      >
        {/* Background Track Circle */}
        <circle
          cx={center}
          cy={center}
          r={radius}
          className="stroke-slate-200 dark:stroke-slate-800"
          strokeWidth={strokeWidth}
          fill="transparent"
        />

        {/* Dynamic Progress Fill Circle */}
        <circle
          cx={center}
          cy={center}
          r={radius}
          className={`${stroke} transition-all duration-700 ease-in-out`}
          strokeWidth={strokeWidth}
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          strokeLinecap="round"
          fill="transparent"
        />
      </svg>

      {/* Percentage Label inside Center */}
      <div className="absolute flex flex-col items-center justify-center text-center">
        <span className={`text-xl font-bold tracking-tight ${text}`}>
          {validPercentage}%
        </span>
        <span className="text-[10px] font-medium text-slate-500 dark:text-slate-400 uppercase tracking-wider">
          Attended
        </span>
      </div>
    </div>
  );
}