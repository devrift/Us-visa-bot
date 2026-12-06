"""Pure file-IO helpers shared by gui.py and the unit tests.

No tkinter imports here so everything in this module is testable headlessly.

- parse_minutes:    "8, 23, 38, 53" -> [8, 23, 38, 53]
- apply_settings:   merge GUI-collected settings into a config dict
- update_env:       rewrite KEY=VALUE pairs in a .env file, keep the rest
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml


# ---------------------------------------------------------------- minutes

def parse_minutes(text: str) -> list[int]:
    """Parse a comma/space separated list of check-minutes. Returns sorted unique ints."""
    raw = re.split(r"[,\s]+", (text or "").strip())
    minutes: set[int] = set()
    for tok in raw:
        if not tok:
            continue
        try:
            m = int(tok)
        except ValueError:
            raise ValueError(f"{tok!r} is not a number (use minutes 0-59)") from None
        if not 0 <= m <= 59:
            raise ValueError(f"minute {m} is out of range (0-59)")
        minutes.add(m)
    if not minutes:
        raise ValueError("enter at least one minute, e.g. '26, 30'")
    return sorted(minutes)


# --------------------------------------------------------------- settings

def load_settings(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def save_settings(path: str | Path, data: dict) -> None:
    Path(path).write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def apply_settings(raw: dict, s: dict) -> dict:
    """Merge GUI settings `s` into a copy of config dict `raw`.

    Unknown keys already present in `raw` are preserved. Raises ValueError
    with a user-friendly message on invalid input.
    """
    out = dict(raw or {})

    # Consulates
    consul = s.get("consulates") or []
    if not consul:
        raise ValueError("select at least one consulate")
    out["consulates"] = list(consul)

    # Date range
    earliest = str(s.get("earliest", "any")).strip() or "any"
    latest = str(s.get("latest", "any")).strip() or "any"
    dr = dict(out.get("date_range") or {})
    dr["earliest"] = earliest
    dr["latest"] = latest
    out["date_range"] = dr

    # Schedule
    sched = dict(out.get("schedule") or {})
    sched["check_minutes"] = parse_minutes(str(s.get("check_minutes", "26, 30")))
    sched["jitter_seconds"] = _int_in_range(
        s.get("jitter_seconds", 0), "jitter seconds", 0, 3600
    )
    out["schedule"] = sched

    # Vision (Gemini screen watcher)
    if "vision_enabled" in s or "vision_model" in s or "vision_heartbeat_minutes" in s:
        vis = dict(out.get("vision") or {})
        if "vision_enabled" in s:
            vis["enabled"] = bool(s.get("vision_enabled"))
        model = str(s.get("vision_model", "") or "").strip()
        if model:
            vis["model"] = model
        if "vision_heartbeat_minutes" in s:
            vis["heartbeat_minutes"] = _int_in_range(
                s.get("vision_heartbeat_minutes", 10), "heartbeat minutes", 0, 120
            )
        out["vision"] = vis

    # Computer-Use agent
    if any(k in s for k in ("agent_enabled", "agent_max_steps", "agent_max_seconds")):
        ag = dict(out.get("agent") or {})
        if "agent_enabled" in s:
            ag["enabled"] = bool(s.get("agent_enabled"))
        if "agent_max_steps" in s:
            ag["max_steps"] = _int_in_range(
                s.get("agent_max_steps", 25), "agent max steps", 1, 60
            )
        if "agent_max_seconds" in s:
            ag["max_seconds"] = _int_in_range(
                s.get("agent_max_seconds", 240), "agent max seconds", 30, 900
            )
        out["agent"] = ag

    # Booking
    bk = dict(out.get("booking") or {})
    if "booking_mode" in s:
        mode = str(s.get("booking_mode") or "auto").strip().lower()
        if mode not in ("auto", "fresh", "earlier"):
            raise ValueError(
                f"booking mode {mode!r} — use 'auto', 'fresh' or 'earlier'"
            )
        bk["mode"] = mode
    if "no_interview_alert_hours" in s:
        bk["no_interview_alert_hours"] = _int_in_range(
            s.get("no_interview_alert_hours", 24), "no-interview alert hours", 0, 168
        )
    # Session keep-alive
    if "keepalive_minutes" in s:
        sess = dict(out.get("session") or {})
        sess["keepalive_minutes"] = _int_in_range(
            s.get("keepalive_minutes", 25), "keep-alive minutes", 0, 240
        )
        out["session"] = sess
    bk["dry_run"] = bool(s.get("dry_run", False))
    bk["allow_reschedule"] = bool(s.get("allow_reschedule", True))
    bk["book_ofc"] = bool(s.get("book_ofc", True))
    bk["keep_monitoring_after_booking"] = bool(s.get("keep_monitoring_after_booking", True))
    bk["ofc_days_before_interview"] = _int_in_range(
        s.get("ofc_days_before_interview", 1), "OFC days before interview", 1, 30
    )
    bk["max_scan_months"] = _int_in_range(
        s.get("max_scan_months", 24), "max scan months", 1, 36
    )
    out["booking"] = bk

    # Email on/off (credentials live in .env, not here)
    em = dict(out.get("email") or {})
    em["enabled"] = bool(s.get("email_enabled", True))
    out["email"] = em

    # WhatsApp mirror
    if any(k in s for k in ("whatsapp_enabled", "whatsapp_provider", "whatsapp_phone")):
        wa = dict(out.get("whatsapp") or {})
        if "whatsapp_enabled" in s:
            wa["enabled"] = bool(s.get("whatsapp_enabled"))
        if "whatsapp_provider" in s:
            provider = str(s.get("whatsapp_provider") or "callmebot").strip().lower()
            if provider not in ("callmebot", "twilio", "meta", "webhook"):
                raise ValueError(f"whatsapp provider {provider!r} — use callmebot, twilio, meta or webhook")
            wa["provider"] = provider
        if "whatsapp_phone" in s:
            wa["phone"] = str(s.get("whatsapp_phone") or "").strip()
        out["whatsapp"] = wa

    # Telegram
    if any(k in s for k in ("telegram_enabled", "telegram_chat_id")):
        tgc = dict(out.get("telegram") or {})
        if "telegram_enabled" in s:
            tgc["enabled"] = bool(s.get("telegram_enabled"))
        if "telegram_chat_id" in s:
            tgc["chat_id"] = str(s.get("telegram_chat_id") or "").strip()
        out["telegram"] = tgc

    return out


def _int_in_range(value, name: str, lo: int, hi: int) -> int:
    try:
        v = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name}: {value!r} is not a number") from None
    if not lo <= v <= hi:
        raise ValueError(f"{name}: {v} out of range ({lo}-{hi})")
    return v


# -------------------------------------------------------------------- env

def read_env(path: str | Path) -> dict[str, str]:
    p = Path(path)
    values: dict[str, str] = {}
    if not p.exists():
        return values
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def update_env(path: str | Path, values: dict[str, str]) -> None:
    """Set or replace KEY=VALUE lines in a .env file, preserving other keys."""
    p = Path(path)
    existing = read_env(p)
    merged = {**existing, **{k: v for k, v in values.items() if v is not None}}

    lines = [
        "# Secrets for the US Visa Slot Bot — DO NOT COMMIT THIS FILE",
        "",
    ]
    order = [
        "EMAIL_SENDER", "EMAIL_RECIPIENT", "EMAIL_PASSWORD", "GEMINI_API_KEY",
        "WHATSAPP_CALLMEBOT_APIKEY",
        "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM",
        "WHATSAPP_META_TOKEN", "WHATSAPP_META_PHONE_NUMBER_ID",
        "WHATSAPP_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    ]
    emitted = set()
    for key in order:
        if key in merged:
            lines.append(f"{key}={merged[key]}")
            emitted.add(key)
    for key, val in merged.items():
        if key not in emitted:
            lines.append(f"{key}={val}")

    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        p.chmod(0o600)  # owner-only read/write
    except OSError:
        pass  # Windows: best effort
