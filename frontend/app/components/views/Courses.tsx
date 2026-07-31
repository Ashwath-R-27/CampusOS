export default function Course(){
    return(
        <div className="text-white">
            <div className="md:p-4">
                <h1 className="font-bold text-3xl">Courses</h1>
            </div>
            <div className="p-2 grid grid-cols-1 gap-6 md:grid-cols-2">
                <CourseCard code="23Z301" name="Linear Algebra" paper="Theory" credits={4} />
                <CourseCard code="23Z302" name="Computer Organization and Architecture" paper="Theory" credits={4} />
                <CourseCard code="23Z303" name="Data Structures" paper="Theory" credits={3} />
                <CourseCard code="23Z304" name="Discrete Structures" paper="Theory" credits={4} />
                <CourseCard code="23Z305" name="Engineering Economics" paper="Theory" credits={4} />
                <CourseCard code="23Z310" name="Object Oriented Programming Laboratory" paper="Practicals" credits={2} />
                <CourseCard code="23Z311" name="Data Structures Laboratory" paper="Practicals" credits={2} />
                <CourseCard code="23Q313" name="Building Communication Skills" paper="Practicals" credits={1} />
                <CourseCard code="23TC01" name="Heritage of Tamils" paper="Mandatory Course" credits={1} />
            </div>
        </div>
    );
}

interface Courseprops{
    code: string;
    name: string;
    paper: string;
    credits: number;
}

function CourseCard({ code, name, paper, credits }:Courseprops){
    return(
        <button className="group active:border-cyan-400 active:bg-linear-to-tr from-slate-900 to-gray-800 flex hover:-translate-y-2 hover:bg-gray-300/10 transition-all duration-300 ease-in-out  flex-col gap-3 font-outfit p-4 border border-gray-400/50 rounded-2xl">
            <h3 className="font-bold text-left text-gray-400/80 group-hover:text-white">{code}</h3>
            <h2 className="font-bold text-left group-hover:text-blue-400 text-xl">{name}</h2>
            <div className="font-bold flex gap-2">
                <span className={`p-1 px-2 rounded-3xl border text-[12px] items-center ${(paper==="Theory")?`border-indigo-600 text-purple-400 bg-violet-300/10`:(paper==="Practicals")?`border-amber-600 text-orange-400 bg-yellow-300/10`:`border-emerald-600 text-teal-400 bg-emerald-300/10`}`}>{paper}</span>
                <span className="text-green-400 text-[15px] p-1">Credits: {credits}</span>
            </div>
        </button>
    );
}