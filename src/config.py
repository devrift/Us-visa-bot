"""Configuration loading and validation.

Reads config.yaml (and optional overrides from .env) and exposes a
typed, validated Config object used across the bot.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Canonical consulate names on ustraveldocs India, plus common aliases.
CONSULATE_ALIASES = {
    "new delhi": "New Delhi",
    "delhi": "New Delhi",
    "newdelhi": "New Delhi",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "chennai": "Chennai",
    "madras": "Chennai",
    "hyderabad": "Hyderabad",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
}


def normalize_consulate(name: str) -> str:
    """Map a user-supplied consulate name to its canonical form."""
    key = str(name).strip().lower()
    if key in CONSULATE_ALIASES:
        return CONSULATE_ALIASES[key]
    raise ValueError(
        f"Unknown consulate {name!r}. Valid options: "
        + ", ".join(sorted(set(CONSULATE_ALIASES.values())))
    )


def _add_months(d: date, months: int) -> date:
    """Add months to a date, clamping the day to the target month's length."""
    total = (d.year * 12 + (d.month - 1)) + months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    # Clamp day to last day of the resulting month.
    if month == 12:
        next_first = date(year + 1, 1, 1)
    else:
        next_first = date(year, month + 1, 1)
    last_day = (next_first - timedelta(days=1)).day
    return date(year, month, min(d.day, last_day))


_RELATIVE_RE = re.compile(r"^\+(\d{1,5})([dmy])$", re.IGNORECASE)


def parse_date_bound(value, *, name: str, today: date | None = None) -> date | None:
    """Parse a date-range bound.

    Accepts:
      - 'any' / empty -> None (no limit)
      - 'YYYY-MM-DD'   -> that exact date
      - '+Nd'          -> today + N days   (e.g. '+90d')
      - '+Nm'          -> today + N months (e.g. '+6m')
      - '+Ny'          -> today + N years  (e.g. '+1y')
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("", "any", "none", "null"):
        return None
    if today is None:
        today = date.today()
    rel = _RELATIVE_RE.match(text)
    if rel:
        n, unit = int(rel.group(1)), rel.group(2).lower()
        if unit == "d":
            return today + timedelta(days=n)
        if unit == "m":
            return _add_months(today, n)
        return _add_months(today, n * 12)
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(
            f"date_range.{name} must be 'any', 'YYYY-MM-DD' or a relative "
            f"value like '+90d'/'+6m'/'+1y', got {value!r}"
        ) from None


@dataclass
class Config:
    base_url: str
    login_url: str
    consulates: list[str]
    earliest: date | None
    latest: date | None
    check_minutes: list[int]
    check_on_start: bool
    jitter_seconds: int
    dry_run: bool
    allow_reschedule: bool
    book_ofc: bool
    ofc_days_before_interview: int
    keep_monitoring_after_booking: bool
    max_attempts_per_check: int
    retry_delay_seconds: int
    max_scan_months: int
    vision_enabled: bool
    vision_model: str
    vision_heartbeat_minutes: int
    vision_analyze_on_failure: bool
    agent_enabled: bool
    agent_model: str
    agent_max_steps: int
    agent_max_seconds: int
    whatsapp_enabled: bool
    whatsapp_provider: str
    whatsapp_phone: str
    profile_dir: str
    headless: bool
    email_enabled: bool
    smtp_host: str
    smtp_port: int
    email_sender: str
    email_recipient: str
    email_password: str
    booking_mode: str = "auto"  # auto | fresh | earlier
    no_interview_alert_hours: int = 24
    keepalive_minutes: int = 25
    telegram_enabled: bool = False
    telegram_chat_id: str = ""
    raw: dict = field(default_factory=dict)

    def date_in_range(self, d: date) -> bool:
        if self.earliest and d < self.earliest:
            return False
        if self.latest and d > self.latest:
            return False
        return True


def load_config(path: str | Path = "config.yaml") -> Config:
    load_dotenv()  # reads .env if present

    cfg_path = Path(os.environ.get("CONFIG_PATH", path))
    if not cfg_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {cfg_path}. "
            "Copy config.yaml from the repo and edit it."
        )

    with cfg_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    site = raw.get("site", {}) or {}
    base_url = str(site.get("base_url", "https://www.ustraveldocs.com/in")).rstrip("/")
    login_url = str(site.get("login_url", f"{base_url}/login"))

    consulates_raw = raw.get("consulates") or []
    if not consulates_raw:
        raise ValueError("config.yaml: 'consulates' must list at least one consulate.")
    consulates = [normalize_consulate(c) for c in consulates_raw]
    # De-duplicate, keep order.
    consulates = list(dict.fromkeys(consulates))

    dr = raw.get("date_range", {}) or {}
    earliest = parse_date_bound(dr.get("earliest", "any"), name="earliest")
    latest = parse_date_bound(dr.get("latest", "any"), name="latest")
    if earliest and latest and earliest > latest:
        raise ValueError("date_range.earliest is after date_range.latest.")

    sched = raw.get("schedule", {}) or {}
    minutes = sched.get("check_minutes", [26, 30])
    if not isinstance(minutes, list) or not minutes:
        raise ValueError("schedule.check_minutes must be a non-empty list of minutes.")
    check_minutes = sorted({int(m) for m in minutes})
    for m in check_minutes:
        if not 0 <= m <= 59:
            raise ValueError(f"schedule.check_minutes values must be 0-59, got {m}.")

    jitter = int(sched.get("jitter_seconds", 0) or 0)
    if not 0 <= jitter <= 3600:
        raise ValueError("schedule.jitter_seconds must be 0-3600.")

    def _clamp(value, default, lo, hi):
        try:
            return max(lo, min(hi, int(value)))
        except (TypeError, ValueError):
            return default

    bk = raw.get("booking", {}) or {}
    sess = raw.get("session", {}) or {}
    booking_mode = str(bk.get("mode", "auto")).strip().lower()
    if booking_mode not in ("auto", "fresh", "earlier"):
        raise ValueError(
            f"booking.mode must be 'auto', 'fresh' or 'earlier', got {booking_mode!r}. "
            "auto = book missing + one earlier move; fresh = new bookings only; "
            "earlier = move an existing appointment earlier only."
        )
    no_interview_alert_hours = _clamp(
        bk.get("no_interview_alert_hours", 24), 24, 0, 168
    )
    keepalive_minutes = _clamp(sess.get("keepalive_minutes", 25), 25, 0, 240)
    em = raw.get("email", {}) or {}
    vis = raw.get("vision", {}) or {}
    try:
        vision_heartbeat = int(vis.get("heartbeat_minutes", 10))
    except (TypeError, ValueError):
        vision_heartbeat = 10
    vision_heartbeat = max(0, min(120, vision_heartbeat))

    ag = raw.get("agent", {}) or {}
    wa = raw.get("whatsapp", {}) or {}
    tg = raw.get("telegram", {}) or {}

    agent_max_steps = _clamp(ag.get("max_steps", 25), 25, 1, 60)
    agent_max_seconds = _clamp(ag.get("max_seconds", 240), 240, 30, 900)

    return Config(
        base_url=base_url,
        login_url=login_url,
        consulates=consulates,
        earliest=earliest,
        latest=latest,
        check_minutes=check_minutes,
        check_on_start=bool(sched.get("check_on_start", True)),
        jitter_seconds=jitter,
        dry_run=bool(bk.get("dry_run", False)),
        allow_reschedule=bool(bk.get("allow_reschedule", True)),
        book_ofc=bool(bk.get("book_ofc", True)),
        ofc_days_before_interview=int(bk.get("ofc_days_before_interview", 1)),
        keep_monitoring_after_booking=bool(
            bk.get("keep_monitoring_after_booking", True)
        ),
        max_attempts_per_check=max(1, int(bk.get("max_attempts_per_check", 3))),
        retry_delay_seconds=max(0, int(bk.get("retry_delay_seconds", 8))),
        max_scan_months=max(1, min(36, int(bk.get("max_scan_months", 24)))),
        vision_enabled=bool(vis.get("enabled", True)),
        vision_model=str(vis.get("model", "gemini-3.5-flash-lite")),
        vision_heartbeat_minutes=vision_heartbeat,
        vision_analyze_on_failure=bool(vis.get("analyze_on_failure", True)),
        agent_enabled=bool(ag.get("enabled", False)),
        agent_model=str(ag.get("model", "gemini-4-hydrogen")),
        agent_max_steps=agent_max_steps,
        agent_max_seconds=agent_max_seconds,
        booking_mode=booking_mode,
        no_interview_alert_hours=no_interview_alert_hours,
        keepalive_minutes=keepalive_minutes,
        telegram_enabled=bool(tg.get("enabled", False)),
        telegram_chat_id=str(tg.get("chat_id", "") or "").strip(),
        whatsapp_enabled=bool(wa.get("enabled", False)),
        whatsapp_provider=str(wa.get("provider", "callmebot")).lower(),
        whatsapp_phone=str(wa.get("phone", "")).strip(),
        profile_dir=str(
            os.environ.get("PROFILE_DIR", sess.get("profile_dir", "./profile"))
        ),
        headless=bool(sess.get("headless", False)),
        email_enabled=bool(em.get("enabled", True)),
        smtp_host=str(em.get("smtp_host", "smtp.gmail.com")),
        smtp_port=int(em.get("smtp_port", 587)),
        email_sender=str(em.get("sender") or os.environ.get("EMAIL_SENDER", "")),
        email_recipient=str(
            em.get("recipient") or os.environ.get("EMAIL_RECIPIENT", "")
        ),
        email_password=str(os.environ.get("EMAIL_PASSWORD", "")),
        raw=raw,
    )
