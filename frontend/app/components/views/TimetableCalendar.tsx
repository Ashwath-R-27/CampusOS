import "@/table.css"
import AttendancsCalendar from "@/components/SmartCalendar";
import SpotlightCard from "@/components/reactbits/SpotlightCard";

export default function TimetableCalendarView() {

  const date = new Date()
  const dayName = date.toLocaleDateString('en-US', { weekday: 'long' });
  const month = date.toLocaleString('default', { month: 'short' });

  return (
    <div className="md:p-6 text-white">
      <h1 className="text-3xl font-bold mb-4">Timetable Calendar</h1>
      <div className="md:p-6 my-5">
        <h2 className="font-bold text-xl">Upcomming Classes...</h2>
        <div className="border border-slate-800/50 bg-slate-900/30 rounded-3xl my-7 p-4">
          <div className="font-bold py-3 px-7">{dayName} {month} {date.getDate()} {date.getFullYear()}</div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(280px,1fr))] gap-[15px]">
          <UpcommingClass code="23Z303" name="Data Structures" time="9:20" />
          <UpcommingClass code="23Z315" name="Activity Point Programme" time="10:30" />
          <UpcommingClass code="23Z305" name="Engineering Economics" time="11:20" />
          <UpcommingClass code="23Z301" name="Linear Algebra" time="1:40" />
          <UpcommingClass code="23Z302" name="Computer Organization and Architecture" time="2:30" />
          </div>
        </div>
      </div>
      <div className="md:p-6">
        <h2 className="font-bold text-xl">Smart Calender</h2>
        <div>
          <AttendancsCalendar />
        </div>
      </div>
      <div className="md:p-6">
        <h2 className="font-bold text-xl">Time Table</h2>
        <div className="cls-time-tbl my-6 border border-gray-300/70 rounded-[20px] overflow-hidden">
          
          {/* 2. NEW INNER CONTAINER: Allows scrolling on mobile screens */}
          <div className="overflow-x-auto w-full">
            <TimeTable />
          </div>
          </div>
      </div>
    </div>
  );
}

interface Upprops{
  code: string;
  name: string;
  time: string;
}

function UpcommingClass({ code, name, time }:Upprops){
  return(
    <SpotlightCard className="custom-spotlight-card hover:translate-y-[-5px] hover:scale-105 border border-gray-400/50 bg-transparent transition-transform duration-300" spotlightColor="rgba(30, 235, 235, 0.59)">
    <div className="flex flex-col rounded-3xl items-center justify-center">
        <h2 className="font-bold text-2xl md:text-3xl text-blue-400">{code}</h2>
        <p className="font-medium text-gray-200 text-[13px] md:text-[17px] py-2 text-center">{name}</p>
        <h3 className="font-bold text-xl md:text-xl text-green-400">{time}</h3>
    </div>
    </SpotlightCard>
  );
}

function TimeTable(){

  const columnNumbers = Array.from({ length: 8 }, (_, index) => index + 1);
  const timeduration = ["8:30 - 9:20","9:20 - 10:10","10:30 - 11:20","11:20 - 12:10","01:40 - 02:30","02:30 - 03:20","03:30 - 04:20","04:20 - 05:10"]

  return(
    <table className="w-full">
      <thead>
        <tr>
          <th>Period</th>
          {columnNumbers.map((num) => (
              <th key={num}>
                {num}
              </th>
            ))}
        </tr>
        <tr>
          <th>Time</th>
          {timeduration.map((val,key) => (
            <th key={key}>
              {val}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Monday</td>
          <td colSpan={8} rowSpan={5}>No data available</td>
        </tr>
        <tr>
          <td>Tuesday</td>
        </tr>
        <tr>
          <td>Wednesday</td>
        </tr>
        <tr>
          <td>Thursday</td>
        </tr>
        <tr>
          <td>Friday</td>
        </tr>
      </tbody>
    </table>
  );
}