"""Isolated FAKE PSG Tech Ecampus portal (Studzone1 + Studzone2 + Academic Schedule) for load testing.

NEVER run load tests against the real https://ecampus.psgtech.ac.in portal.
This app mimics the exact HTML forms, session cookies, per-student personalized pages,
latency jitter, wrong-password rejection, and optional HTTP 429 throttling of the real portal.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import random
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

# Valid 1x1 transparent PNG
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
TINY_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def expected_present_for_roll(roll_number: str) -> int:
    """Deterministic per-student attendance present hours (30..47) for strict isolation checks."""
    digest = hashlib.sha256(roll_number.strip().upper().encode("utf-8")).digest()
    return 30 + (digest[0] % 18)


def valid_password_for_roll(roll_number: str) -> str:
    return f"pass-{roll_number.strip().upper()}"


def personalize_html(html: str, roll_number: str) -> str:
    roll = roll_number.strip().upper()
    out = (
        html.replace("00X000", roll)
        .replace("DEMO STUDENT", f"STUDENT {roll}")
        .replace("demo.student@example.edu", f"{roll.lower()}@loadtest.local")
    )
    # Personalize first attendance row so even attendance numbers differ per student
    present = expected_present_for_roll(roll)
    absent = 48 - present
    pct = f"{(present / 48.0) * 100:.2f}"
    exemp_pct = f"{min(100.0, ((present + 2) / 48.0) * 100):.2f}"
    old_row = "<td>23Z301</td><td>48</td><td>2</td><td>5</td><td>41</td><td>85.42</td><td>89.58</td><td>89.58</td>"
    new_row = (
        f"<td>23Z301</td><td>48</td><td>2</td><td>{absent}</td>"
        f"<td>{present}</td><td>{pct}</td><td>{exemp_pct}</td><td>{exemp_pct}</td>"
    )
    return out.replace(old_row, new_row)


SZ1_LOGIN_HTML = """<!doctype html><html><body>
<form action="/studzone" method="post">
  <input type="hidden" name="__RequestVerificationToken" value="fake-csrf-token" />
  <input type="text" name="rollno" />
  <input type="password" name="password" />
  <input type="checkbox" name="chkterms" value="on" />
  <button type="submit">Login</button>
</form>
{error}
</body></html>"""

SZ2_LOGIN_HTML = """<!doctype html><html><body>
<form action="/studzone2/" method="post">
  <input type="hidden" name="__VIEWSTATE" value="FAKE_VIEWSTATE" />
  <input type="hidden" name="__EVENTVALIDATION" value="FAKE_EVENTVALIDATION" />
  <input type="text" name="txtusercheck" />
  <input type="password" name="txtpwdcheck" />
  <input type="submit" name="abcd3" value="Login" />
</form>
{error}
</body></html>"""


class FaultConfigPayload(BaseModel):
    slow_rate: float = 0.0
    slow_delay_ms: int = 0
    timeout_rate: float = 0.0
    timeout_delay_ms: int = 3500
    error_5xx_rate: float = 0.0
    drop_conn_rate: float = 0.0
    expire_session_rate: float = 0.0
    broken_page_rate: float = 0.0
    stale_viewstate_rate: float = 0.0
    seed: int | None = None


class ExpirePathRule(BaseModel):
    path: str
    roll: str | None = None
    remaining: int = 1
    ora_500: bool = False


class PasswordOverridePayload(BaseModel):
    roll: str
    password: str | None = None


class ExamTimetableModePayload(BaseModel):
    mode: str = "published"


def create_fake_portal_app() -> FastAPI:
    app = FastAPI(title="CampusOS Fake Portal (Load Test Only)")

    min_ms = max(0, int(os.environ.get("FAKE_PORTAL_MIN_LATENCY_MS", "5")))
    max_ms = max(min_ms, int(os.environ.get("FAKE_PORTAL_MAX_LATENCY_MS", "15")))

    fixtures = {
        "sz1_profile": _load_fixture("sz1_profile.html"),
        "sz2_profile": _load_fixture("sz2_profile.html"),
        "sz1_attendance": _load_fixture("sz1_attendance_populated.html"),
        "sz1_timetable": _load_fixture("sz1_timetable.html"),
        "sz1_courseplan": _load_fixture("sz1_courseplan.html"),
        "sz1_ca_timetable": _load_fixture("sz1_ca_timetable.html"),
        "sz1_ca_marks": _load_fixture("sz1_ca_marks.html"),
        "sz1_ca_marks_oe": _load_fixture("sz1_ca_marks_oe_empty.html"),
        "sz2_grades": _load_fixture("sz2_grades.html"),
        "sz2_menu": _load_fixture("sz2_menu.html"),
        "sz2_exam_timetable": _load_fixture("sz2_exam_timetable.html"),
        "sz2_exam_timetable_unpublished": _load_fixture("sz2_exam_timetable_unpublished.html"),
        "sz2_exam_timetable_notice": _load_fixture("sz2_exam_timetable_notice.html"),
        "sz2_login_redirect": _load_fixture("sz2_login_redirect.html"),
        "sz2_server_error": _load_fixture("sz2_server_error.html"),
        "sz2_seating": _load_fixture("sz2_seating_populated.html"),
        "sz2_exam_result": _load_fixture("sz2_exam_result.html"),
        "academic_schedule": _load_fixture("academic_schedule.json"),
    }

    sz1_sessions: dict[str, str] = {}
    sz2_sessions: dict[str, str] = {}
    sz2_menu_visited: set[str] = set()
    exam_tt_state: dict[str, Any] = {
        "mode": "published",
        "lastReferer": None,
        "noticePostCount": 0,
    }
    password_overrides: dict[str, str] = {}
    expire_path_rules: list[dict[str, Any]] = []
    active_per_student_portal: dict[tuple[str, str], int] = {}
    metrics: dict[str, Any] = {
        "activeRequests": 0,
        "peakActiveRequests": 0,
        "activeSz1": 0,
        "peakSz1": 0,
        "activeSz2": 0,
        "peakSz2": 0,
        "peakPerStudentPortalConcurrency": 0,
        "totalRequests": 0,
        "sz1LoginPosts": 0,
        "sz2LoginPosts": 0,
        "sz1LoginPostsByRoll": {},
        "sz2LoginPostsByRoll": {},
        "pathHitsByRoll": {},
        "datasetRequests": 0,
        "throttledResponses": 0,
        "throttleUntil": 0.0,
        "throttleRetryAfter": 15,
        "forceDown": False,
        "extraDelayMs": 0,
        "faultsInjected": {
            "slow": 0,
            "timeout": 0,
            "error_5xx": 0,
            "dropped_conn": 0,
            "expired_session": 0,
            "broken_page": 0,
            "stale_viewstate": 0,
        },
    }
    fault_config: dict[str, Any] = {
        "slow_rate": 0.0,
        "slow_delay_ms": 0,
        "timeout_rate": 0.0,
        "timeout_delay_ms": 3500,
        "error_5xx_rate": 0.0,
        "drop_conn_rate": 0.0,
        "expire_session_rate": 0.0,
        "broken_page_rate": 0.0,
        "stale_viewstate_rate": 0.0,
        "seed": None,
    }
    fault_rng = random.Random()
    stale_viewstate_fired: set[str] = set()

    @app.middleware("http")
    async def track_and_delay(request: Request, call_next):
        path = request.url.path
        if path in (
            "/health",
            "/metrics",
            "/metrics/reset",
            "/control/throttle",
            "/control/mode",
            "/control/faults",
            "/control/expire-sessions",
            "/control/expire-on-path",
            "/control/password-override",
            "/control/exam-timetable-mode",
        ):
            return await call_next(request)

        is_sz2 = path.startswith("/studzone2")
        is_sz1 = path.startswith("/studzone") and not is_sz2
        is_dataset_req = (
            path
            not in (
                "/studzone",
                "/studzone/",
                "/studzone/Login/StudLogin",
                "/studzone2",
                "/studzone2/",
                "/studzone2/AttWfLoginPage.aspx",
            )
            and request.method.upper() == "GET"
        )

        # Track per-(student, portal) concurrency on authenticated dataset requests
        student_portal_key: tuple[str, str] | None = None
        if is_dataset_req and (is_sz1 or is_sz2):
            cur_roll = (
                sz1_sessions.get(request.cookies.get("SZ1_SESSION") or "")
                if is_sz1
                else sz2_sessions.get(request.cookies.get("SZ2_SESSION") or "")
            )
            if cur_roll:
                student_portal_key = (cur_roll, "sz1" if is_sz1 else "sz2")
                cur_c = active_per_student_portal.get(student_portal_key, 0) + 1
                active_per_student_portal[student_portal_key] = cur_c
                if cur_c > metrics["peakPerStudentPortalConcurrency"]:
                    metrics["peakPerStudentPortalConcurrency"] = cur_c
                metrics["pathHitsByRoll"].setdefault(cur_roll, {})
                metrics["pathHitsByRoll"][cur_roll][path] = (
                    metrics["pathHitsByRoll"][cur_roll].get(path, 0) + 1
                )

        metrics["activeRequests"] += 1
        metrics["totalRequests"] += 1
        if metrics["activeRequests"] > metrics["peakActiveRequests"]:
            metrics["peakActiveRequests"] = metrics["activeRequests"]
        if is_sz1:
            metrics["activeSz1"] += 1
            if metrics["activeSz1"] > metrics["peakSz1"]:
                metrics["peakSz1"] = metrics["activeSz1"]
        elif is_sz2:
            metrics["activeSz2"] += 1
            if metrics["activeSz2"] > metrics["peakSz2"]:
                metrics["peakSz2"] = metrics["activeSz2"]
        try:
            now = time.time()
            if metrics["forceDown"]:
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Fake portal outage simulated."},
                )
            if metrics["extraDelayMs"] > 0:
                await asyncio.sleep(metrics["extraDelayMs"] / 1000.0)
            if metrics["throttleUntil"] > now:
                metrics["throttledResponses"] += 1
                rem = max(5, int(metrics["throttleUntil"] - now))
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Fake portal rate limit simulated."},
                    headers={"Retry-After": str(rem)},
                )

            # Deterministic per-path session expiry rules (for targeted mid-sync expiry tests)
            if is_dataset_req and (is_sz1 or is_sz2) and expire_path_rules:
                tok1 = request.cookies.get("SZ1_SESSION")
                tok2 = request.cookies.get("SZ2_SESSION")
                cur_roll = sz1_sessions.get(tok1) if (is_sz1 and tok1) else (sz2_sessions.get(tok2) if (is_sz2 and tok2) else None)
                if cur_roll:
                    for rule in expire_path_rules:
                        if (
                            rule["remaining"] > 0
                            and rule["path"] == path
                            and (rule["roll"] is None or rule["roll"] == cur_roll)
                        ):
                            rule["remaining"] -= 1
                            metrics["faultsInjected"]["expired_session"] += 1
                            if is_sz1 and tok1:
                                sz1_sessions.pop(tok1, None)
                                return RedirectResponse(
                                    url=f"/studzone/Login/StudLogin?ReturnUrl={path}",
                                    status_code=302,
                                )
                            if is_sz2 and tok2:
                                sz2_sessions.pop(tok2, None)
                                if rule.get("ora_500"):
                                    return HTMLResponse(
                                        status_code=500,
                                        content='<html><head><title>ORA-01403: no data found&lt;br&gt;ORA-06512: at "SRSC.ATTCPRSSTUDDETAILS1", line 49</title></head><body>Server Error in \'/studzone2\' Application. ORA-01403: no data found at SRSC.ATTCPRSSTUDDETAILS1</body></html>',
                                    )
                                return RedirectResponse(
                                    url="/studzone2/AttWfLoginPage.aspx",
                                    status_code=302,
                                )
                            break

            # Chaos fault injection on dataset GETs (controlled exclusively by /control/faults)
            if is_dataset_req:
                # 1a. Slow response simulation (succeeds slowly)
                if fault_config["slow_rate"] > 0 and fault_rng.random() < fault_config["slow_rate"]:
                    metrics["faultsInjected"]["slow"] += 1
                    await asyncio.sleep(max(0.05, fault_config["slow_delay_ms"] / 1000.0))

                # 1b. Hard timeout simulation (exceeds client timeout)
                if fault_config["timeout_rate"] > 0 and fault_rng.random() < fault_config["timeout_rate"]:
                    metrics["faultsInjected"]["timeout"] += 1
                    await asyncio.sleep(max(0.5, fault_config["timeout_delay_ms"] / 1000.0))

                # 2. Dropped TCP connection / incomplete chunked transfer simulation
                if fault_config["drop_conn_rate"] > 0 and fault_rng.random() < fault_config["drop_conn_rate"]:
                    metrics["faultsInjected"]["dropped_conn"] += 1

                    async def _abrupt_drop():
                        yield b"<html><body><table><tr><td>partial"
                        raise RuntimeError("Simulated mid-stream TCP connection drop")

                    return StreamingResponse(_abrupt_drop(), media_type="text/html")

                # 3. Temporary 500/502/503/504 server error simulation
                if fault_config["error_5xx_rate"] > 0 and fault_rng.random() < fault_config["error_5xx_rate"]:
                    metrics["faultsInjected"]["error_5xx"] += 1
                    code = fault_rng.choice((500, 502, 503, 504))
                    return HTMLResponse(
                        status_code=code,
                        content=f"<html><body><h1>HTTP Error {code}</h1></body></html>",
                    )

                # 4. Mid-sync expired session simulation (invalidates cookie on portal side)
                if (
                    (is_sz1 or is_sz2)
                    and fault_config["expire_session_rate"] > 0
                    and fault_rng.random() < fault_config["expire_session_rate"]
                ):
                    tok1 = request.cookies.get("SZ1_SESSION")
                    tok2 = request.cookies.get("SZ2_SESSION")
                    if is_sz1 and tok1 and tok1 in sz1_sessions:
                        sz1_sessions.pop(tok1, None)
                        metrics["faultsInjected"]["expired_session"] += 1
                    elif is_sz2 and tok2 and tok2 in sz2_sessions:
                        sz2_sessions.pop(tok2, None)
                        metrics["faultsInjected"]["expired_session"] += 1

                # 5. Broken / partial / error / changed HTML page served as HTTP 200
                if fault_config["broken_page_rate"] > 0 and fault_rng.random() < fault_config["broken_page_rate"]:
                    metrics["faultsInjected"]["broken_page"] += 1
                    if path == "/api/calendar/":
                        return Response(content=b'{"not_a_list": true}', media_type="application/json")
                    broken_kind = fault_rng.choice(("ysod", "truncated", "empty", "changed"))
                    if broken_kind == "ysod":
                        return HTMLResponse(
                            "<html><title>Runtime Error</title><body><h1>Server Error in '/studzone' Application.</h1><p>Object reference not set to an instance of an object.</p></body></html>"
                        )
                    if broken_kind == "truncated":
                        return HTMLResponse(
                            "<html><body><table id='example'><tbody><tr><td>23Z301</td><td>48</td"
                        )
                    if broken_kind == "empty":
                        return HTMLResponse("")
                    return HTMLResponse(
                        "<html><body><h1>Portal Maintenance v9</h1><p>Unexpected layout redesign without expected tables.</p></body></html>"
                    )

            if max_ms > 0:
                delay = random.uniform(min_ms, max_ms) / 1000.0
                await asyncio.sleep(delay)
            return await call_next(request)
        finally:
            if student_portal_key is not None:
                rem_c = max(0, active_per_student_portal.get(student_portal_key, 1) - 1)
                active_per_student_portal[student_portal_key] = rem_c
            metrics["activeRequests"] -= 1
            if is_sz1:
                metrics["activeSz1"] -= 1
            elif is_sz2:
                metrics["activeSz2"] -= 1

    def _require_sz1_roll(request: Request) -> str | None:
        tok = request.cookies.get("SZ1_SESSION")
        return sz1_sessions.get(tok) if tok else None

    def _require_sz2_roll(request: Request) -> str | None:
        tok = request.cookies.get("SZ2_SESSION")
        return sz2_sessions.get(tok) if tok else None

    @app.get("/health")
    async def health():
        return {"ok": True, "service": "fake_portal"}

    @app.get("/metrics")
    async def get_metrics():
        return {
            **metrics,
            "sz1ActiveSessions": len(sz1_sessions),
            "sz2ActiveSessions": len(sz2_sessions),
            "examTimetableMode": exam_tt_state["mode"],
            "examTimetableLastReferer": exam_tt_state["lastReferer"],
            "examTimetableNoticePostCount": exam_tt_state["noticePostCount"],
        }

    @app.post("/metrics/reset")
    async def reset_metrics():
        metrics["peakActiveRequests"] = 0
        metrics["peakSz1"] = 0
        metrics["peakSz2"] = 0
        metrics["peakPerStudentPortalConcurrency"] = 0
        metrics["totalRequests"] = 0
        metrics["sz1LoginPosts"] = 0
        metrics["sz2LoginPosts"] = 0
        metrics["sz1LoginPostsByRoll"] = {}
        metrics["sz2LoginPostsByRoll"] = {}
        metrics["pathHitsByRoll"] = {}
        metrics["datasetRequests"] = 0
        metrics["throttledResponses"] = 0
        metrics["throttleUntil"] = 0.0
        metrics["forceDown"] = False
        metrics["extraDelayMs"] = 0
        metrics["faultsInjected"] = {
            "slow": 0,
            "timeout": 0,
            "error_5xx": 0,
            "dropped_conn": 0,
            "expired_session": 0,
            "broken_page": 0,
            "stale_viewstate": 0,
        }
        fault_config.update(
            {
                "slow_rate": 0.0,
                "slow_delay_ms": 0,
                "timeout_rate": 0.0,
                "timeout_delay_ms": 3500,
                "error_5xx_rate": 0.0,
                "drop_conn_rate": 0.0,
                "expire_session_rate": 0.0,
                "broken_page_rate": 0.0,
                "stale_viewstate_rate": 0.0,
                "seed": None,
            }
        )
        stale_viewstate_fired.clear()
        expire_path_rules.clear()
        password_overrides.clear()
        active_per_student_portal.clear()
        sz1_sessions.clear()
        sz2_sessions.clear()
        sz2_menu_visited.clear()
        exam_tt_state.update({"mode": "published", "lastReferer": None, "noticePostCount": 0})
        return {"ok": True}

    @app.post("/control/exam-timetable-mode")
    async def set_exam_timetable_mode(body: ExamTimetableModePayload):
        exam_tt_state["mode"] = body.mode
        exam_tt_state["noticePostCount"] = 0
        exam_tt_state["lastReferer"] = None
        return {"ok": True, "mode": body.mode}

    @app.post("/control/expire-on-path")
    async def add_expire_on_path(rule: ExpirePathRule):
        expire_path_rules.append(
            {
                "path": rule.path,
                "roll": rule.roll.strip().upper() if rule.roll else None,
                "remaining": max(1, int(rule.remaining)),
                "ora_500": bool(rule.ora_500),
            }
        )
        return {"ok": True, "rules": len(expire_path_rules)}

    @app.post("/control/password-override")
    async def set_password_override(body: PasswordOverridePayload):
        norm = body.roll.strip().upper()
        if body.password is None:
            password_overrides.pop(norm, None)
        else:
            password_overrides[norm] = body.password
        return {"ok": True}

    @app.post("/control/faults")
    async def configure_faults(body: FaultConfigPayload):
        fault_config.update(body.model_dump())
        if body.seed is not None:
            fault_rng.seed(body.seed)
        stale_viewstate_fired.clear()
        return {"ok": True, "faults": fault_config}

    @app.post("/control/expire-sessions")
    async def expire_all_sessions(portal: str = "both"):
        expired = 0
        if portal in ("both", "sz1"):
            expired += len(sz1_sessions)
            sz1_sessions.clear()
        if portal in ("both", "sz2"):
            expired += len(sz2_sessions)
            sz2_sessions.clear()
        return {"ok": True, "expired": expired}

    @app.post("/control/throttle")
    async def trigger_throttle(seconds: int = 15):
        metrics["throttleUntil"] = time.time() + max(0, seconds)
        metrics["throttleRetryAfter"] = max(5, seconds)
        return {"ok": True, "throttledSeconds": seconds}

    @app.post("/control/mode")
    async def set_mode(down: bool = False, extra_delay_ms: int = 0):
        metrics["forceDown"] = bool(down)
        metrics["extraDelayMs"] = max(0, int(extra_delay_ms))
        return {"ok": True, "forceDown": metrics["forceDown"], "extraDelayMs": metrics["extraDelayMs"]}

    # --- Studzone1 ---

    @app.get("/studzone")
    @app.get("/studzone/")
    @app.get("/studzone/Login/StudLogin")
    async def sz1_login_page():
        return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))

    @app.post("/studzone")
    @app.post("/studzone/")
    async def sz1_login_submit(
        rollno: str = Form(""),
        password: str = Form(""),
    ):
        metrics["sz1LoginPosts"] += 1
        roll = rollno.strip().upper()
        if roll:
            metrics["sz1LoginPostsByRoll"][roll] = metrics["sz1LoginPostsByRoll"].get(roll, 0) + 1
        expected_pw = password_overrides.get(roll, valid_password_for_roll(roll))
        if not roll or password != expected_pw:
            return HTMLResponse(
                SZ1_LOGIN_HTML.format(error='<script>{"message":"Invalid roll number or password."}</script>')
            )
        token = secrets.token_hex(16)
        sz1_sessions[token] = roll
        resp = HTMLResponse(f"<html><body><h1>Welcome STUDENT {roll}</h1></body></html>")
        resp.set_cookie("SZ1_SESSION", token, path="/studzone", httponly=True)
        return resp

    @app.get("/studzone/Home/Profile")
    async def sz1_profile(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_profile"], roll))

    @app.get("/studzone/Attendance/StudentPercentage")
    async def sz1_attendance(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_attendance"], roll))

    @app.get("/studzone/Attendance/TimeTable")
    async def sz1_timetable(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_timetable"], roll))

    @app.get("/studzone/Attendance/courseplan")
    async def sz1_courseplan(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_courseplan"], roll))

    @app.post("/studzone/Attendance/Reports")
    @app.post("/studzone/Attendance/Reports/{rest:path}")
    async def sz1_courseplan_pdf(request: Request, rest: str = ""):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return Response(content=TINY_PDF, media_type="application/pdf")

    @app.get("/studzone/ContinuousAssessment/CATestTimeTable")
    async def sz1_ca_timetable(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_ca_timetable"], roll))

    @app.get("/studzone/ContinuousAssessment/CAMarksView")
    async def sz1_ca_marks(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_ca_marks"], roll))

    @app.get("/studzone/ContinuousAssessment/CAMarksViewOE")
    async def sz1_ca_marks_oe(request: Request):
        roll = _require_sz1_roll(request)
        if not roll:
            return HTMLResponse(SZ1_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz1_ca_marks_oe"], roll))

    # --- Studzone2 ---

    @app.get("/studzone2")
    @app.get("/studzone2/")
    @app.get("/studzone2/AttWfLoginPage.aspx")
    async def sz2_login_page():
        return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))

    @app.post("/studzone2")
    @app.post("/studzone2/")
    async def sz2_login_submit(
        txtusercheck: str = Form(""),
        txtpwdcheck: str = Form(""),
    ):
        metrics["sz2LoginPosts"] += 1
        roll = txtusercheck.strip().upper()
        if roll:
            metrics["sz2LoginPostsByRoll"][roll] = metrics["sz2LoginPostsByRoll"].get(roll, 0) + 1
        if (
            fault_config["stale_viewstate_rate"] > 0
            and roll
            and roll not in stale_viewstate_fired
            and fault_rng.random() < fault_config["stale_viewstate_rate"]
        ):
            stale_viewstate_fired.add(roll)
            metrics["faultsInjected"]["stale_viewstate"] += 1
            return HTMLResponse(
                status_code=500,
                content="<html><title>Validation of viewstate MAC failed.</title><body>Server Error in '/studzone2' Application. Validation of viewstate MAC failed.</body></html>",
            )
        expected_pw = password_overrides.get(roll, valid_password_for_roll(roll))
        if not roll or txtpwdcheck != expected_pw:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error="<p>Invalid credentials</p>"))
        token = secrets.token_hex(16)
        sz2_sessions[token] = roll
        resp = HTMLResponse(f"<html><body><h1>Studzone2 Home {roll}</h1></body></html>")
        resp.set_cookie("SZ2_SESSION", token, path="/", httponly=True)
        return resp

    @app.get("/studzone2/AttWfStudProfile.aspx")
    async def sz2_profile(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz2_profile"], roll))

    @app.get("/studzone2/WfAttStudPhoto.aspx")
    async def sz2_photo(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return Response(status_code=401)
        metrics["datasetRequests"] += 1
        return Response(content=TINY_PNG, media_type="image/png")

    @app.get("/studzone2/AttWfPercView.aspx")
    async def sz2_attendance(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse("<html><body>Attendance active</body></html>")

    @app.get("/studzone2/AttWfStudCourseSelection.aspx")
    async def sz2_grades(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz2_grades"], roll))

    @app.get("/studzone2/AttWfStudMenu.aspx")
    async def sz2_menu(request: Request):
        tok = request.cookies.get("SZ2_SESSION")
        roll = sz2_sessions.get(tok) if tok else None
        if not roll:
            return RedirectResponse(url="/studzone2/AttWfLoginPage.aspx", status_code=302)
        assert tok is not None
        sz2_menu_visited.add(tok)
        return HTMLResponse(personalize_html(fixtures["sz2_menu"], roll))

    @app.get("/studzone2/FrmEpsTimetable.aspx")
    async def sz2_exam_timetable(request: Request):
        tok = request.cookies.get("SZ2_SESSION")
        roll = sz2_sessions.get(tok) if tok else None
        if not roll:
            return RedirectResponse(url="/studzone2/AttWfLoginPage.aspx", status_code=302)
        assert tok is not None
        ref = request.headers.get("referer") or ""
        exam_tt_state["lastReferer"] = ref
        mode = exam_tt_state["mode"]
        if mode == "page_redirect":
            return RedirectResponse(url="/studzone2/AttWfLoginPage.aspx", status_code=302)
        if mode == "require_menu_referer":
            if tok not in sz2_menu_visited or "/studzone2/" not in ref.lower():
                return RedirectResponse(url="/studzone2/AttWfLoginPage.aspx", status_code=302)
        if mode == "server_error":
            return HTMLResponse(status_code=500, content=fixtures["sz2_server_error"])
        if mode == "unpublished":
            metrics["datasetRequests"] += 1
            return HTMLResponse(personalize_html(fixtures["sz2_exam_timetable_unpublished"], roll))
        if mode == "notice":
            metrics["datasetRequests"] += 1
            return HTMLResponse(personalize_html(fixtures["sz2_exam_timetable_notice"], roll))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz2_exam_timetable"], roll))

    @app.post("/studzone2/FrmEpsTimetable.aspx")
    async def sz2_exam_timetable_post(request: Request):
        tok = request.cookies.get("SZ2_SESSION")
        roll = sz2_sessions.get(tok) if tok else None
        if not roll:
            return RedirectResponse(url="/studzone2/AttWfLoginPage.aspx", status_code=302)
        form_data = await request.form()
        viewstate = str(form_data.get("__VIEWSTATE") or "")
        btn = str(form_data.get("Button1") or "")
        exam_tt_state["noticePostCount"] += 1
        mode = exam_tt_state["mode"]
        if mode == "notice":
            if viewstate == "NOTICE_VIEWSTATE_TOKEN" and btn.strip().lower() == "ok":
                return HTMLResponse(personalize_html(fixtures["sz2_exam_timetable"], roll))
            return HTMLResponse(status_code=500, content=fixtures["sz2_server_error"])
        # Clicking Ok on an already-rendered/unpublished page goes back to menu
        return RedirectResponse(url="/studzone2/AttWfStudMenu.aspx", status_code=302)

    @app.get("/studzone2/EpsWfSeating.aspx")
    async def sz2_seating(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz2_seating"], roll))

    @app.get("/studzone2/FrmEpsStudResult.aspx")
    async def sz2_exam_result(request: Request):
        roll = _require_sz2_roll(request)
        if not roll:
            return HTMLResponse(SZ2_LOGIN_HTML.format(error=""))
        metrics["datasetRequests"] += 1
        return HTMLResponse(personalize_html(fixtures["sz2_exam_result"], roll))

    # --- Academic Schedule ---

    @app.get("/api/calendar/")
    async def academic_schedule():
        metrics["datasetRequests"] += 1
        return Response(content=fixtures["academic_schedule"], media_type="application/json")

    return app


app = create_fake_portal_app()
