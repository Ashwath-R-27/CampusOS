"""Structured JSON logging with strict PII redaction and optional Sentry integration.

Privacy invariant:
- Student roll numbers, passwords, cookies, session tokens, emails, and phone numbers
  are scrubbed from all application logs and error reports.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from app.config import Settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

# Patterns for PII & secret scrubbing
_ROLL_RE = re.compile(r"\b\d{2}[A-Za-z]{1,3}\d{2,4}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|cookie|set-cookie|authorization|token|secret|api[_-]?key|x-goog-api-key|asp\.net_sessionid|sz1_session|sz2_session|ecampus_session|campusos_csrf|\.aspxauth|__requestverificationtoken|__viewstate|__eventvalidation)\s*([=:])\s*([^\s,;\"']+)"
)
_HEX_TOKEN_RE = re.compile(r"\b[a-fA-F0-9]{48,}\b")


def redact_pii(text: str) -> str:
    """Scrubs roll numbers, emails, Indian phone numbers, passwords, and long tokens."""
    if not text:
        return text
    out = _SECRET_KV_RE.sub(r"\1\2<redacted>", text)
    out = _EMAIL_RE.sub("<redacted_email>", out)
    out = _ROLL_RE.sub("<redacted_roll>", out)
    out = _PHONE_RE.sub("<redacted_phone>", out)
    out = _HEX_TOKEN_RE.sub("<redacted_token>", out)
    return out


class PIIRedactionFilter(logging.Filter):
    """Logging filter that strips personal data and credentials from every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = redact_pii(rendered)
            record.args = None
        except Exception:
            record.msg = redact_pii(str(record.msg))
            record.args = None
        record.request_id = request_id_ctx.get("-")
        return True


class JsonFormatter(logging.Formatter):
    """Minimal, dependency-free JSON log formatter with request ID correlation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_ctx.get("-")),
            "msg": redact_pii(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc_type"] = record.exc_info[0].__name__
            payload["exc_msg"] = redact_pii(str(record.exc_info[1] or ""))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(settings: Settings) -> None:
    """Configures root, CampusOS, and Uvicorn loggers with PII redaction."""
    level_name = (settings.log_level or "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    use_json = settings.log_json or settings.is_production

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(PIIRedactionFilter())
    if use_json:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s")
        )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    for noisy in (
        "uvicorn.access",
        "uvicorn.error",
        "campusos",
        "campusos.api",
        "campusos.portal",
        "campusos.sync",
        "campusos.photo",
        "campusos.sync_content",
    ):
        lg = logging.getLogger(noisy)
        lg.handlers.clear()
        lg.addHandler(handler)
        lg.propagate = False
        lg.setLevel(level)


def _sentry_before_send(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Scrubs request cookies, headers, user PII, and sensitive strings before sending to Sentry."""
    req = event.get("request")
    if isinstance(req, dict):
        req.pop("cookies", None)
        req.pop("data", None)
        headers = req.get("headers")
        if isinstance(headers, dict):
            for k in list(headers.keys()):
                if k.lower() in ("cookie", "authorization", "x-csrf-token", "x-goog-api-key"):
                    headers[k] = "<redacted>"
    event.pop("user", None)

    if isinstance(event.get("message"), str):
        event["message"] = redact_pii(event["message"])

    exc = event.get("exception")
    if isinstance(exc, dict):
        for val in exc.get("values") or []:
            if isinstance(val, dict) and isinstance(val.get("value"), str):
                val["value"] = redact_pii(val["value"])
            st = val.get("stacktrace") if isinstance(val, dict) else None
            if isinstance(st, dict):
                for frame in st.get("frames") or []:
                    if isinstance(frame, dict):
                        frame.pop("vars", None)

    return event


def init_sentry(settings: Settings) -> bool:
    """Initializes Sentry error monitoring when SENTRY_DSN is set (never sends PII)."""
    dsn = (settings.sentry_dsn or "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn,
            environment=settings.app_env,
            send_default_pii=False,
            include_local_variables=False,
            traces_sample_rate=max(0.0, min(1.0, settings.sentry_traces_sample_rate)),
            before_send=_sentry_before_send,
        )
        return True
    except Exception:
        logging.getLogger("campusos.monitoring").warning("Sentry initialization failed.")
        return False
