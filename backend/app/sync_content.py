"""Department-based sync wait-zone content powered by Gemini API with strict validation, PostgreSQL caching, and non-blocking fallback.

Privacy invariant:
  ONLY the sanitized department name is ever sent to Gemini.
  Never send student names, roll numbers, marks, courses, or passwords.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

import requests
from pydantic import BaseModel, Field, field_validator

from app.config import Settings
from app.db.database import Database

logger = logging.getLogger("campusos.sync_content")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_PLACEHOLDER_DEPARTMENTS = {
    "",
    "unknown",
    "not yet published",
    "yet to be published",
    "unmapped",
    "n/a",
    "none",
}


class MemorySymbolItem(BaseModel):
    id: str = Field(min_length=1, max_length=24)
    label: str = Field(min_length=1, max_length=14)
    emoji: str = Field(min_length=1, max_length=8)

    @field_validator("id", "label", "emoji")
    @classmethod
    def _clean_text(cls, v: str) -> str:
        cleaned = " ".join(v.split()).strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class QuizQuestionItem(BaseModel):
    q: str = Field(min_length=10, max_length=260)
    options: list[str] = Field(min_length=4, max_length=4)
    answer: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=8, max_length=260)

    @field_validator("q", "explanation")
    @classmethod
    def _clean_sentence(cls, v: str) -> str:
        cleaned = " ".join(v.split()).strip()
        if len(cleaned) < 8:
            raise ValueError("Text too short")
        return cleaned

    @field_validator("options")
    @classmethod
    def _clean_options(cls, opts: list[str]) -> list[str]:
        cleaned = [" ".join(o.split()).strip() for o in opts]
        if len(cleaned) != 4 or any(not o or len(o) > 100 for o in cleaned):
            raise ValueError("Quiz must have exactly 4 non-empty options")
        if len({o.lower() for o in cleaned}) < 4:
            raise ValueError("Quiz options must be distinct")
        return cleaned


class SyncContentPayload(BaseModel):
    memorySymbols: list[MemorySymbolItem] = Field(min_length=6, max_length=6)
    typingSnippets: list[str] = Field(min_length=3, max_length=6)
    quiz: list[QuizQuestionItem] = Field(min_length=4, max_length=8)
    tips: list[str] = Field(min_length=4, max_length=6)

    @field_validator("memorySymbols")
    @classmethod
    def _unique_symbols(cls, items: list[MemorySymbolItem]) -> list[MemorySymbolItem]:
        ids = {item.id.lower() for item in items}
        if len(ids) != 6:
            raise ValueError("memorySymbols must contain 6 unique ids")
        return items

    @field_validator("typingSnippets")
    @classmethod
    def _clean_snippets(cls, snippets: list[str]) -> list[str]:
        out: list[str] = []
        for s in snippets:
            cleaned = " ".join(s.split()).strip()
            if len(cleaned) < 25 or len(cleaned) > 150:
                raise ValueError("Typing snippet length out of bounds")
            out.append(cleaned)
        return out

    @field_validator("tips")
    @classmethod
    def _clean_tips(cls, tips: list[str]) -> list[str]:
        out: list[str] = []
        for t in tips:
            cleaned = " ".join(t.split()).strip()
            if len(cleaned) < 15 or len(cleaned) > 220:
                raise ValueError("Study tip length out of bounds")
            out.append(cleaned)
        return out


# Built-in general academic & engineering content (used when key is absent, generating, or on error)
BUILTIN_GENERAL_CONTENT: dict[str, Any] = SyncContentPayload(
    memorySymbols=[
        MemorySymbolItem(id="lab", label="LAB", emoji="🧪"),
        MemorySymbolItem(id="math", label="MATH", emoji="📐"),
        MemorySymbolItem(id="phys", label="UNIT", emoji="⚖️"),
        MemorySymbolItem(id="graph", label="PLOT", emoji="📈"),
        MemorySymbolItem(id="book", label="NOTE", emoji="📘"),
        MemorySymbolItem(id="idea", label="IDEA", emoji="💡"),
    ],
    typingSnippets=[
        "Dimensional analysis checks whether both sides of an engineering equation share identical SI units.",
        "Active recall and spaced review build stronger memory than passively rereading lecture slides.",
        "Every measurement carries uncertainty; record significant figures consistently in lab observations.",
        "Check boundary conditions first when verifying any analytical model or laboratory calculation.",
    ],
    quiz=[
        QuizQuestionItem(
            q="Which SI derived unit is equivalent to one joule per second (J/s)?",
            options=["Newton", "Watt", "Pascal", "Volt"],
            answer=1,
            explanation="Power is energy transferred per unit time: 1 W = 1 J/s.",
        ),
        QuizQuestionItem(
            q="For any invertible n x n matrix A, what must be true about its determinant det(A)?",
            options=["det(A) = 0", "det(A) != 0", "det(A) = n", "det(A) < 0"],
            answer=1,
            explanation="A square matrix has full rank and an inverse if and only if its determinant is non-zero.",
        ),
        QuizQuestionItem(
            q="In a normal distribution, roughly what percentage of observations fall within one standard deviation of the mean?",
            options=["50%", "68%", "95%", "99.7%"],
            answer=1,
            explanation="By the empirical 68-95-99.7 rule, about 68% of values lie within +/- 1 sigma.",
        ),
        QuizQuestionItem(
            q="Which study technique has the strongest evidence for long-term exam retention?",
            options=[
                "Highlighting every paragraph",
                "Rereading notes the night before",
                "Spaced active recall practice",
                "Copying slides verbatim",
            ],
            answer=2,
            explanation="Testing yourself across spaced intervals strengthens retrieval pathways far better than passive review.",
        ),
        QuizQuestionItem(
            q="What is the derivative of f(x) = e^(2x) with respect to x?",
            options=["e^(2x)", "2e^(2x)", "2xe^(2x)", "e^(2x)/2"],
            answer=1,
            explanation="By the chain rule, d/dx[e^(2x)] = e^(2x) * d/dx[2x] = 2e^(2x).",
        ),
        QuizQuestionItem(
            q="In dimensional analysis, adding two physical quantities is valid only when they have:",
            options=[
                "The same numeric magnitude",
                "The same physical dimensions",
                "Positive values only",
                "Dimensionless ratios",
            ],
            answer=1,
            explanation="Dimensional homogeneity requires summed terms in any physical equation to share identical dimensions.",
        ),
    ],
    tips=[
        "Spaced repetition beats cramming: revisit new lecture notes after 1 day, 3 days, and 7 days.",
        "Review class notes within 24 hours and write 3 summary questions you can answer without peeking.",
        "Practice previous internal test papers under timed conditions to build steady exam pacing.",
        "Keep a small attendance buffer early in the semester so illness or emergencies never add stress.",
        "Before lab sessions, sketch the procedure and expected units so measurements make immediate sense.",
    ],
).model_dump()


def sanitize_department_name(raw_name: str | None) -> str | None:
    """Normalizes a department name and rejects blank/placeholder values."""
    cleaned = " ".join((raw_name or "").replace("\xa0", " ").split()).strip()
    if not cleaned or cleaned.lower() in _PLACEHOLDER_DEPARTMENTS:
        return None
    # Strip any accidental control chars and bound length
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)[:120].strip()
    return cleaned or None


def make_department_cache_key(department_code: str | None, department_name: str) -> str:
    code = re.sub(r"[^A-Z0-9]", "", (department_code or "").upper())
    if code:
        return f"dept:{code.lower()}"
    slug = re.sub(r"[^a-z0-9]+", "-", department_name.lower()).strip("-")[:64]
    return f"name:{slug or 'general'}"


def build_gemini_prompt(department_name: str) -> str:
    """
    Constructs the Gemini JSON prompt containing ONLY the department name.
    Never accepts or embeds student PII (name, roll number, marks, passwords).
    """
    return (
        f"Generate concise, accurate university study mini-game content tailored specifically for "
        f"undergraduate students in the department of: {department_name}.\n\n"
        "Return ONLY valid JSON matching this exact schema (no markdown, no commentary):\n"
        "{\n"
        '  "memorySymbols": [\n'
        '    {"id": "short_slug", "label": "SHORT_TAG", "emoji": "⚡"}\n'
        "  ],\n"
        '  "typingSnippets": ["single-line 45-120 char concept/formula/code snippet for this department"],\n'
        '  "quiz": [\n'
        '    {"q": "concise question", "options": ["A", "B", "C", "D"], "answer": 0, "explanation": "short 1-sentence reason"}\n'
        "  ],\n"
        '  "tips": ["short actionable study tip for this department"]\n'
        "}\n\n"
        "Constraints:\n"
        "- memorySymbols: EXACTLY 6 unique items, each label <= 10 chars, relevant core concepts of this department.\n"
        "- typingSnippets: 4 single-line snippets (40-120 chars each), plain text, relevant to this department.\n"
        "- quiz: 6 multiple-choice questions with EXACTLY 4 distinct options, integer answer 0..3, factually verified.\n"
        "- tips: 5 practical study/lab tips relevant to this department (each 30-180 chars).\n"
    )


def _strip_json_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def request_gemini_department_content(
    *,
    department_name: str,
    api_key: str,
    model: str,
    timeout_seconds: int = 12,
) -> dict[str, Any]:
    """
    Calls Gemini generateContent with ONLY the department name, parses & validates JSON
    against SyncContentPayload, and returns the validated dict.
    """
    clean_dept = sanitize_department_name(department_name)
    if not clean_dept:
        raise ValueError("Department name is empty or invalid")
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ValueError("Gemini API key not configured")
    clean_model = re.sub(r"[^a-zA-Z0-9._-]", "", (model or "").strip()) or "gemini-3.5-flash-lite"

    url = f"{GEMINI_API_BASE}/{clean_model}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": build_gemini_prompt(clean_dept)}],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.4,
            "maxOutputTokens": 2048,
        },
    }
    resp = requests.post(
        url,
        headers={
            "x-goog-api-key": clean_key,
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout_seconds,
    )
    resp.raise_for_status()
    body = resp.json()

    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini returned no candidates")
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    raw_text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    if not raw_text.strip():
        raise ValueError("Gemini returned empty content")

    parsed = json.loads(_strip_json_fences(raw_text))
    validated = SyncContentPayload.model_validate(parsed)
    return validated.model_dump()


class SyncContentService:
    """Non-blocking cache + background Gemini content generator per department."""

    def __init__(self, settings: Settings, *, error_cooldown_seconds: int = 300) -> None:
        self._settings = settings
        self._cooldown = error_cooldown_seconds
        self._lock = threading.Lock()
        self._inflight: set[str] = set()
        self._failed_until: dict[str, float] = {}

    def _has_api_key(self) -> bool:
        return bool((self._settings.gemini_api_key or "").strip())

    def trigger_background_generation(
        self,
        db: Database,
        department_code: str | None,
        department_name: str | None,
    ) -> bool:
        """
        Starts a non-blocking daemon thread to generate & cache content for `department_name`
        if not already cached, not already running, and an API key is configured.
        Never blocks the caller or portal sync.
        """
        clean_name = sanitize_department_name(department_name)
        if not clean_name or not self._has_api_key():
            return False

        cache_key = make_department_cache_key(department_code, clean_name)
        cached = db.get_department_sync_content(cache_key)
        if cached and cached["departmentName"].strip().lower() == clean_name.lower():
            return False

        now = time.monotonic()
        with self._lock:
            if cache_key in self._inflight:
                return False
            if self._failed_until.get(cache_key, 0.0) > now:
                return False
            self._inflight.add(cache_key)

        def _worker() -> None:
            try:
                content = request_gemini_department_content(
                    department_name=clean_name,
                    api_key=self._settings.gemini_api_key,
                    model=self._settings.gemini_model,
                    timeout_seconds=self._settings.gemini_timeout_seconds,
                )
                db.save_department_sync_content(
                    department_key=cache_key,
                    department_name=clean_name,
                    payload=content,
                    source="gemini",
                    model=self._settings.gemini_model,
                )
            except Exception as exc:
                # Never log API keys or secrets
                logger.warning(
                    "Gemini sync content generation failed for department '%s': %s",
                    clean_name,
                    type(exc).__name__,
                )
                with self._lock:
                    self._failed_until[cache_key] = time.monotonic() + self._cooldown
            finally:
                with self._lock:
                    self._inflight.discard(cache_key)

        thread = threading.Thread(target=_worker, daemon=True, name=f"gemini-sync-{cache_key}")
        thread.start()
        return True

    def get_content_for_department(
        self,
        db: Database,
        department_code: str | None,
        department_name: str | None,
    ) -> dict[str, Any]:
        """
        Returns cached department content immediately if available; otherwise returns
        built-in general content immediately while triggering non-blocking Gemini generation.
        """
        clean_name = sanitize_department_name(department_name)
        clean_code = (department_code or "").strip().upper() or None

        if not clean_name:
            return {
                "departmentCode": clean_code,
                "departmentName": None,
                "source": "builtin",
                "cacheStatus": "fallback",
                "content": BUILTIN_GENERAL_CONTENT,
            }

        cache_key = make_department_cache_key(clean_code, clean_name)
        cached = db.get_department_sync_content(cache_key)
        if cached and cached["departmentName"].strip().lower() == clean_name.lower():
            try:
                validated = SyncContentPayload.model_validate(cached["content"]).model_dump()
                return {
                    "departmentCode": clean_code,
                    "departmentName": clean_name,
                    "source": cached["source"],
                    "cacheStatus": "hit",
                    "content": validated,
                }
            except Exception:
                # Cached entry malformed -> fall through and regenerate cleanly
                pass

        generating = False
        if self._has_api_key():
            started = self.trigger_background_generation(db, clean_code, clean_name)
            with self._lock:
                generating = started or (cache_key in self._inflight)

        return {
            "departmentCode": clean_code,
            "departmentName": clean_name,
            "source": "builtin",
            "cacheStatus": "generating" if generating else "fallback",
            "content": BUILTIN_GENERAL_CONTENT,
        }
