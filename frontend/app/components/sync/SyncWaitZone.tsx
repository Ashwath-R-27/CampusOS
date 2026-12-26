"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Brain,
  CheckCircle2,
  Gamepad2,
  GraduationCap,
  Keyboard,
  Lightbulb,
  Loader2,
  RotateCcw,
  Trophy,
  XCircle,
} from "lucide-react";
import type {
  SyncContentPayload,
  SyncContentResponse,
  SyncMemorySymbol,
  SyncQuizQuestion,
} from "~/types";

type ActivityTab = "memory" | "typing" | "quiz";

// General department-agnostic academic fallback (used only if backend response is unavailable)
const GENERAL_FALLBACK_CONTENT: SyncContentPayload = {
  memorySymbols: [
    { id: "lab", label: "LAB", emoji: "🧪" },
    { id: "math", label: "MATH", emoji: "📐" },
    { id: "phys", label: "UNIT", emoji: "⚖️" },
    { id: "graph", label: "PLOT", emoji: "📈" },
    { id: "book", label: "NOTE", emoji: "📘" },
    { id: "idea", label: "IDEA", emoji: "💡" },
  ],
  typingSnippets: [
    "Dimensional analysis checks whether both sides of an engineering equation share identical SI units.",
    "Active recall and spaced review build stronger memory than passively rereading lecture slides.",
    "Every measurement carries uncertainty; record significant figures consistently in lab observations.",
    "Check boundary conditions first when verifying any analytical model or laboratory calculation.",
  ],
  quiz: [
    {
      q: "Which SI derived unit is equivalent to one joule per second (J/s)?",
      options: ["Newton", "Watt", "Pascal", "Volt"],
      answer: 1,
      explanation: "Power is energy transferred per unit time: 1 W = 1 J/s.",
    },
    {
      q: "For any invertible n x n matrix A, what must be true about its determinant det(A)?",
      options: ["det(A) = 0", "det(A) != 0", "det(A) = n", "det(A) < 0"],
      answer: 1,
      explanation: "A square matrix is invertible if and only if its determinant is non-zero.",
    },
    {
      q: "In a normal distribution, roughly what percentage of observations fall within one standard deviation of the mean?",
      options: ["50%", "68%", "95%", "99.7%"],
      answer: 1,
      explanation: "By the empirical 68-95-99.7 rule, about 68% of values lie within +/- 1 sigma.",
    },
    {
      q: "Which study technique has the strongest evidence for long-term exam retention?",
      options: [
        "Highlighting every paragraph",
        "Rereading notes the night before",
        "Spaced active recall practice",
        "Copying slides verbatim",
      ],
      answer: 2,
      explanation: "Testing yourself across spaced intervals strengthens retrieval pathways far better than passive review.",
    },
  ],
  tips: [
    "Spaced repetition beats cramming: revisit new lecture notes after 1 day, 3 days, and 7 days.",
    "Review class notes within 24 hours and write 3 summary questions you can answer without peeking.",
    "Practice previous internal test papers under timed conditions to build steady exam pacing.",
    "Keep a small attendance buffer early in the semester so illness or emergencies never add stress.",
  ],
};

interface MemoryCard {
  uid: number;
  symbolId: string;
  label: string;
  emoji: string;
  matched: boolean;
}

function createShuffledDeck(symbols: SyncMemorySymbol[]): MemoryCard[] {
  const doubled = [...symbols, ...symbols];
  for (let i = doubled.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [doubled[i], doubled[j]] = [doubled[j], doubled[i]];
  }
  return doubled.map((s, idx) => ({
    uid: idx,
    symbolId: s.id,
    label: s.label,
    emoji: s.emoji,
    matched: false,
  }));
}

interface SyncWaitZoneProps {
  profileReady: boolean;
  syncContent: SyncContentResponse | null;
  departmentNameHint?: string | null;
}

export function SyncWaitZone({
  profileReady,
  syncContent,
  departmentNameHint,
}: SyncWaitZoneProps) {
  const [tab, setTab] = useState<ActivityTab>("memory");
  const [tipIndex, setTipIndex] = useState(0);

  const activeContent = syncContent?.content ?? GENERAL_FALLBACK_CONTENT;
  const tips = activeContent.tips.length > 0 ? activeContent.tips : GENERAL_FALLBACK_CONTENT.tips;
  const safeTipIndex = tipIndex % tips.length;

  const packKey = `${syncContent?.departmentCode ?? "gen"}-${syncContent?.source ?? "builtin"}-${
    activeContent.memorySymbols.map((m) => m.id).join(",")
  }`;
  const displayDepartment = syncContent?.departmentName || departmentNameHint || null;

  useEffect(() => {
    if (!profileReady) return;
    const id = setInterval(() => {
      setTipIndex((i) => (i + 1) % tips.length);
    }, 8000);
    return () => clearInterval(id);
  }, [profileReady, tips.length]);

  if (!profileReady) {
    return (
      <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-6 flex flex-col items-center justify-center text-center min-h-[300px] gap-3">
        <Loader2 className="h-7 w-7 text-[var(--ec-primary)] animate-spin" aria-hidden="true" />
        <h2 className="ec-text-18 font-bold text-[var(--ec-text)]">Loading your profile first…</h2>
        <p className="ec-text-14 text-[var(--ec-muted)]">
          Matching quiz, tips, and mini-games to your department.
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-3xl border border-[var(--ec-border)] bg-[var(--ec-surface)] p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1 min-w-0">
          <h2 className="ec-text-20 font-bold text-[var(--ec-text)] flex items-center gap-2">
            <Gamepad2 className="h-5 w-5 text-[var(--ec-accent)] shrink-0" aria-hidden="true" />
            While Portal Data Syncs
          </h2>
          {displayDepartment && (
            <div className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-0.5 ec-text-12 text-[var(--ec-muted)] max-w-full">
              <GraduationCap className="h-3.5 w-3.5 text-[var(--ec-primary)] shrink-0" aria-hidden="true" />
              <span className="truncate">{displayDepartment}</span>
            </div>
          )}
        </div>

        <div
          role="tablist"
          aria-label="Sync wait-time activities"
          className="inline-flex rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] p-1 gap-1"
        >
          {(
            [
              { id: "memory", label: "Memory", Icon: Gamepad2 },
              { id: "typing", label: "Typing", Icon: Keyboard },
              { id: "quiz", label: "Quiz", Icon: Brain },
            ] as const
          ).map(({ id, label, Icon }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`px-3 py-1.5 rounded-lg ec-text-12 font-semibold inline-flex items-center gap-1.5 transition cursor-pointer ${
                tab === id
                  ? "bg-[var(--ec-primary)] text-white shadow-sm"
                  : "text-[var(--ec-muted)] hover:text-[var(--ec-text)]"
              }`}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              {label}
            </button>
          ))}
        </div>
      </div>

      {tab === "memory" && (
        <MemoryMatchGame
          key={`mem-${packKey}`}
          symbols={
            activeContent.memorySymbols.length === 6
              ? activeContent.memorySymbols
              : GENERAL_FALLBACK_CONTENT.memorySymbols
          }
        />
      )}
      {tab === "typing" && (
        <TypingSprintGame
          key={`typ-${packKey}`}
          snippets={
            activeContent.typingSnippets.length > 0
              ? activeContent.typingSnippets
              : GENERAL_FALLBACK_CONTENT.typingSnippets
          }
        />
      )}
      {tab === "quiz" && (
        <DepartmentQuickQuiz
          key={`quiz-${packKey}`}
          questions={
            activeContent.quiz.length > 0
              ? activeContent.quiz
              : GENERAL_FALLBACK_CONTENT.quiz
          }
        />
      )}

      {/* Study Tip Strip */}
      <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-4 py-3 flex items-start gap-3">
        <Lightbulb className="h-4 w-4 text-[var(--ec-exemption)] shrink-0 mt-0.5" aria-hidden="true" />
        <div className="flex-1 min-w-0">
          <span className="ec-text-12 font-bold uppercase tracking-wider text-[var(--ec-exemption)]">
            Study Tip {safeTipIndex + 1}/{tips.length}
          </span>
          <p className="ec-text-14 text-[var(--ec-text)] mt-0.5">{tips[safeTipIndex]}</p>
        </div>
        <button
          type="button"
          onClick={() => setTipIndex((i) => (i + 1) % tips.length)}
          className="ec-text-12 font-semibold text-[var(--ec-primary)] hover:underline shrink-0 cursor-pointer"
        >
          Next tip
        </button>
      </div>
    </div>
  );
}

function MemoryMatchGame({ symbols }: { symbols: SyncMemorySymbol[] }) {
  const [deck, setDeck] = useState<MemoryCard[]>(() => createShuffledDeck(symbols));
  const [flipped, setFlipped] = useState<number[]>([]);
  const [moves, setMoves] = useState(0);
  const [locked, setLocked] = useState(false);

  const matchedCount = useMemo(() => deck.filter((c) => c.matched).length / 2, [deck]);
  const won = matchedCount === symbols.length;

  const reset = useCallback(() => {
    setDeck(createShuffledDeck(symbols));
    setFlipped([]);
    setMoves(0);
    setLocked(false);
  }, [symbols]);

  const handleFlip = (uid: number) => {
    if (locked) return;
    const card = deck.find((c) => c.uid === uid);
    if (!card || card.matched || flipped.includes(uid)) return;

    const nextFlipped = [...flipped, uid];
    setFlipped(nextFlipped);

    if (nextFlipped.length === 2) {
      setMoves((m) => m + 1);
      const [firstId, secondId] = nextFlipped;
      const first = deck.find((c) => c.uid === firstId)!;
      const second = deck.find((c) => c.uid === secondId)!;

      if (first.symbolId === second.symbolId) {
        setDeck((prev) =>
          prev.map((c) => (c.uid === firstId || c.uid === secondId ? { ...c, matched: true } : c))
        );
        setFlipped([]);
      } else {
        setLocked(true);
        setTimeout(() => {
          setFlipped([]);
          setLocked(false);
        }, 620);
      }
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between ec-text-14">
        <div className="flex items-center gap-3 font-mono text-[var(--ec-muted)]">
          <span>
            Pairs:{" "}
            <strong className="text-[var(--ec-text)]">
              {matchedCount}/{symbols.length}
            </strong>
          </span>
          <span>
            Moves: <strong className="text-[var(--ec-text)]">{moves}</strong>
          </span>
        </div>
        <button
          type="button"
          onClick={reset}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          Shuffle
        </button>
      </div>

      {won && (
        <div
          className="rounded-xl border px-3.5 py-2 ec-text-14 font-semibold flex items-center gap-2 text-[var(--ec-present)]"
          style={{
            borderColor: "color-mix(in srgb, var(--ec-present) 45%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--ec-present) 14%, transparent)",
          }}
        >
          <Trophy className="h-4 w-4 shrink-0" aria-hidden="true" />
          Matched all pairs in {moves} moves!
        </div>
      )}

      <div className="grid grid-cols-4 gap-2.5">
        {deck.map((card) => {
          const isOpen = card.matched || flipped.includes(card.uid);
          return (
            <button
              key={card.uid}
              type="button"
              onClick={() => handleFlip(card.uid)}
              aria-label={isOpen ? card.label : "Hidden memory card"}
              className={`h-16 sm:h-20 rounded-2xl border flex flex-col items-center justify-center gap-0.5 transition-all duration-200 cursor-pointer select-none ${
                card.matched
                  ? "border-[var(--ec-present)] bg-[var(--ec-present)]/15"
                  : isOpen
                    ? "border-[var(--ec-primary)] bg-[var(--ec-primary)]/15 scale-[1.02]"
                    : "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] hover:border-[var(--ec-primary)]/60"
              }`}
            >
              {isOpen ? (
                <>
                  <span className="text-xl leading-none">{card.emoji}</span>
                  <span className="font-mono text-[11px] font-bold text-[var(--ec-text)] px-1 truncate max-w-full">
                    {card.label}
                  </span>
                </>
              ) : (
                <span className="font-mono ec-text-14 font-bold text-[var(--ec-muted)]">?</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function TypingSprintGame({ snippets }: { snippets: string[] }) {
  const [snippetIdx, setSnippetIdx] = useState(0);
  const [typed, setTyped] = useState("");
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [lastTickAt, setLastTickAt] = useState<number | null>(null);

  const target = snippets[snippetIdx % snippets.length];

  const handleChange = (val: string) => {
    const now = Date.now();
    if (!startedAt && val.length > 0) setStartedAt(now);
    setLastTickAt(now);
    setTyped(val);
  };

  const nextSnippet = () => {
    setSnippetIdx((i) => (i + 1) % snippets.length);
    setTyped("");
    setStartedAt(null);
    setLastTickAt(null);
  };

  const correctChars = useMemo(() => {
    let ok = 0;
    for (let i = 0; i < typed.length; i++) {
      if (typed[i] === target[i]) ok++;
    }
    return ok;
  }, [typed, target]);

  const accuracy = typed.length > 0 ? Math.round((correctChars / typed.length) * 100) : 100;
  const elapsedMin =
    startedAt && lastTickAt ? Math.max(0.02, (lastTickAt - startedAt) / 60000) : 0;
  const wpm = elapsedMin > 0 ? Math.round(correctChars / 5 / elapsedMin) : 0;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between ec-text-14">
        <div className="flex items-center gap-4 font-mono text-[var(--ec-muted)]">
          <span>
            WPM: <strong className="text-[var(--ec-primary)]">{wpm}</strong>
          </span>
          <span>
            Accuracy: <strong className="text-[var(--ec-accent)]">{accuracy}%</strong>
          </span>
        </div>
        <button
          type="button"
          onClick={nextSnippet}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-2.5 py-1 ec-text-12 font-semibold text-[var(--ec-muted)] hover:text-[var(--ec-text)] cursor-pointer"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
          New snippet
        </button>
      </div>

      <div className="rounded-2xl border border-[var(--ec-border)] bg-[var(--ec-bg)] p-3.5 font-mono ec-text-14 leading-relaxed break-words">
        {target.split("").map((ch, idx) => {
          const entered = typed[idx];
          const color =
            entered === undefined
              ? "text-[var(--ec-muted)]"
              : entered === ch
                ? "text-[var(--ec-present)]"
                : "text-[var(--ec-absent)] bg-[var(--ec-absent)]/20 rounded-xs";
          return (
            <span key={idx} className={color}>
              {ch}
            </span>
          );
        })}
      </div>

      <input
        type="text"
        value={typed}
        onChange={(e) => handleChange(e.target.value)}
        placeholder="Start typing the snippet above..."
        aria-label="Typing sprint input"
        className="w-full rounded-xl border border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] px-3.5 py-2.5 font-mono ec-text-14 text-[var(--ec-text)] placeholder:text-[var(--ec-muted)] focus:border-[var(--ec-primary)] focus:outline-none"
      />
    </div>
  );
}

function DepartmentQuickQuiz({ questions }: { questions: SyncQuizQuestion[] }) {
  const [idx, setIdx] = useState(0);
  const [picked, setPicked] = useState<number | null>(null);
  const [score, setScore] = useState(0);
  const [answered, setAnswered] = useState(0);

  const q = questions[idx % questions.length];

  const choose = (optIdx: number) => {
    if (picked !== null) return;
    setPicked(optIdx);
    setAnswered((a) => a + 1);
    if (optIdx === q.answer) setScore((s) => s + 1);
  };

  const next = () => {
    setIdx((i) => (i + 1) % questions.length);
    setPicked(null);
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between ec-text-12 font-mono text-[var(--ec-muted)]">
        <span>
          Question {(idx % questions.length) + 1} of {questions.length}
        </span>
        <span>
          Score: <strong className="text-[var(--ec-accent)]">{score}/{answered}</strong>
        </span>
      </div>

      <p className="ec-text-16 font-semibold text-[var(--ec-text)]">{q.q}</p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {q.options.map((opt, i) => {
          const isRight = i === q.answer;
          const isChosen = picked === i;
          let cls =
            "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-text)] hover:border-[var(--ec-primary)]";
          if (picked !== null) {
            if (isRight) {
              cls = "border-[var(--ec-present)] bg-[var(--ec-present)]/15 text-[var(--ec-present)]";
            } else if (isChosen) {
              cls = "border-[var(--ec-absent)] bg-[var(--ec-absent)]/15 text-[var(--ec-absent)]";
            } else {
              cls = "border-[var(--ec-border)] bg-[var(--ec-surface-elevated)] text-[var(--ec-muted)] opacity-60";
            }
          }
          return (
            <button
              key={opt}
              type="button"
              onClick={() => choose(i)}
              disabled={picked !== null}
              className={`rounded-xl border px-3.5 py-2.5 text-left ec-text-14 font-medium flex items-center justify-between gap-2 transition cursor-pointer ${cls}`}
            >
              <span>{opt}</span>
              {picked !== null && isRight && <CheckCircle2 className="h-4 w-4 shrink-0" />}
              {picked !== null && isChosen && !isRight && <XCircle className="h-4 w-4 shrink-0" />}
            </button>
          );
        })}
      </div>

      {picked !== null && (
        <div className="rounded-xl border border-[var(--ec-border)] bg-[var(--ec-bg)] px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <p className="ec-text-14 text-[var(--ec-muted)]">{q.explanation}</p>
          <button
            type="button"
            onClick={next}
            className="rounded-lg bg-[var(--ec-primary)] px-3.5 py-1.5 ec-text-12 font-bold text-white shrink-0 cursor-pointer self-end sm:self-auto"
          >
            Next question
          </button>
        </div>
      )}
    </div>
  );
}
