"""Unit tests for the browser-free parts of the bot.

Run with:  .venv/bin/python -m pytest tests/ -q
(or without pytest: python tests/test_core.py)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import date, datetime

from src.config import _add_months, normalize_consulate, parse_date_bound
from src.scheduler import next_check_time, upcoming_checks
from src.settings_io import apply_settings, parse_minutes, read_env, update_env
from src.agent import AgentGuard, AgentGuardError, domains_from_base_url, safety_decision
from src.config import load_config
from src.ustraveldocs import parse_any_date
from src.vision import VisionWatcher, _parse_response
from src.whatsapp import WhatsAppSender, build_callmebot_url


def check(cond: bool, label: str) -> None:
    assert cond, label
    print(f"  ok — {label}")


def test_next_check_time():
    mins = [26, 30]
    # Just before :26
    assert next_check_time(datetime(2026, 12, 6, 10, 25, 59), mins) == datetime(2026, 12, 6, 10, 26)
    print("  ok — before :26")
    # Between :26 and :30
    assert next_check_time(datetime(2026, 12, 6, 10, 27, 0), mins) == datetime(2026, 12, 6, 10, 30)
    print("  ok — between :26 and :30")
    # Exactly on :30 -> exactly that moment (second==0)
    assert next_check_time(datetime(2026, 12, 6, 10, 30, 0), mins) == datetime(2026, 12, 6, 10, 30)
    print("  ok — exactly on :30")
    # After :30 -> next hour's :26
    assert next_check_time(datetime(2026, 12, 6, 10, 30, 1), mins) == datetime(2026, 12, 6, 11, 26)
    print("  ok — after :30 rolls to next hour")
    # Top of the hour
    assert next_check_time(datetime(2026, 12, 6, 10, 0, 0), mins) == datetime(2026, 12, 6, 10, 26)
    print("  ok — top of hour")
    # Hour rollover at midnight
    assert next_check_time(datetime(2026, 12, 6, 23, 59, 0), mins) == datetime(2026, 12, 7, 0, 26)
    print("  ok — midnight rollover")


def test_upcoming_checks():
    checks = upcoming_checks(datetime(2026, 12, 6, 10, 31, 0), [26, 30], count=4)
    assert checks == [
        datetime(2026, 12, 6, 11, 26),
        datetime(2026, 12, 6, 11, 30),
        datetime(2026, 12, 6, 12, 26),
        datetime(2026, 12, 6, 12, 30),
    ]
    print("  ok — upcoming_checks sequence")


def test_consulate_normalization():
    assert normalize_consulate("delhi") == "New Delhi"
    assert normalize_consulate("Bombay") == "Mumbai"
    assert normalize_consulate("Madras") == "Chennai"
    assert normalize_consulate("Calcutta") == "Kolkata"
    try:
        normalize_consulate("Pune")
        assert False, "Pune should not be a valid consulate"
    except ValueError:
        pass
    print("  ok — consulate aliases and validation")


def test_date_bounds():
    assert parse_date_bound("any", name="earliest") is None
    assert parse_date_bound("2026-02-01", name="earliest") == date(2026, 2, 1)
    try:
        parse_date_bound("01-02-2026", name="earliest")
        assert False, "bad format should raise"
    except ValueError:
        pass
    print("  ok — date range parsing")


def test_relative_date_bounds():
    today = date(2026, 12, 6)
    assert parse_date_bound("+90d", name="latest", today=today) == date(2027, 3, 6)
    assert parse_date_bound("+6m", name="latest", today=today) == date(2027, 6, 6)
    assert parse_date_bound("+1y", name="latest", today=today) == date(2027, 12, 6)
    # Month-end clamping
    assert _add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert _add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)  # leap year
    assert _add_months(date(2026, 12, 15), 2) == date(2027, 2, 15)
    try:
        parse_date_bound("+6x", name="latest", today=today)
        assert False, "bad unit should raise"
    except ValueError:
        pass
    print("  ok — relative date bounds (+90d/+6m/+1y, month clamping)")


def test_parse_any_date():
    assert parse_any_date("Appointment on 15-Mar-2026 at New Delhi") == date(2026, 3, 15)
    assert parse_any_date("consular: March 15, 2026") == date(2026, 3, 15)
    assert parse_any_date("2026-03-15") == date(2026, 3, 15)
    assert parse_any_date("no date here") is None
    print("  ok — free-text date extraction")


def test_parse_minutes():
    assert parse_minutes("26, 30") == [26, 30]
    assert parse_minutes("30 8 23, 8") == [8, 23, 30]  # dedupe + sort
    assert parse_minutes("  0 ,59 ") == [0, 59]
    for bad in ("", "abc", "60", "-1", "1.5"):
        try:
            parse_minutes(bad)
            assert False, f"{bad!r} should raise"
        except ValueError:
            pass
    print("  ok — check-minute parsing (dedupe/sort/range)")


def test_apply_settings_roundtrip():
    base = {
        "site": {"base_url": "https://example.com"},
        "schedule": {"check_minutes": [1], "check_on_start": False, "jitter_seconds": 5},
    }
    merged = apply_settings(base, {
        "consulates": ["New Delhi", "Mumbai"],
        "earliest": "+14d",
        "latest": "+9m",
        "check_minutes": "8, 23, 38, 53",
        "jitter_seconds": 90,
        "dry_run": True,
        "allow_reschedule": False,
        "book_ofc": True,
        "keep_monitoring_after_booking": False,
        "ofc_days_before_interview": 2,
        "max_scan_months": 18,
        "email_enabled": True,
    })
    assert merged["site"]["base_url"] == "https://example.com"  # preserved
    assert merged["schedule"]["check_on_start"] is False        # preserved
    assert merged["schedule"]["check_minutes"] == [8, 23, 38, 53]
    assert merged["schedule"]["jitter_seconds"] == 90
    assert merged["date_range"] == {"earliest": "+14d", "latest": "+9m"}
    assert merged["booking"]["dry_run"] is True
    assert merged["booking"]["allow_reschedule"] is False
    assert merged["booking"]["ofc_days_before_interview"] == 2
    assert merged["booking"]["max_scan_months"] == 18
    assert merged["consulates"] == ["New Delhi", "Mumbai"]
    try:
        apply_settings(base, {"consulates": [], "check_minutes": "26"})
        assert False, "empty consulates should raise"
    except ValueError:
        pass
    print("  ok — settings roundtrip preserves unknown keys & validates")


def test_update_env(tmp_path=None):
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / ".env"
        p.write_text("EMAIL_SENDER=old@gmail.com\nCUSTOM_KEY=keep\n# comment\n", encoding="utf-8")
        update_env(p, {"EMAIL_SENDER": "new@gmail.com", "EMAIL_PASSWORD": "secret123"})
        vals = read_env(p)
        assert vals["EMAIL_SENDER"] == "new@gmail.com"   # replaced
        assert vals["EMAIL_PASSWORD"] == "secret123"     # added
        assert vals["CUSTOM_KEY"] == "keep"              # preserved
        # Updating again with only some keys keeps the others
        update_env(p, {"EMAIL_PASSWORD": None})
        vals = read_env(p)
        assert vals["EMAIL_PASSWORD"] == "secret123"
        assert vals["EMAIL_SENDER"] == "new@gmail.com"
    print("  ok — .env update preserves unrelated keys")


    merged_vision = apply_settings({}, {
        "consulates": ["New Delhi"],
        "check_minutes": "26",
        "vision_enabled": True,
        "vision_model": "gemini-2.5-flash-lite",
        "vision_heartbeat_minutes": 15,
    })
    assert merged_vision["vision"]["enabled"] is True
    assert merged_vision["vision"]["model"] == "gemini-2.5-flash-lite"
    assert merged_vision["vision"]["heartbeat_minutes"] == 15
    try:
        apply_settings({}, {
            "consulates": ["New Delhi"], "check_minutes": "26",
            "vision_heartbeat_minutes": 999,
        })
        assert False, "heartbeat 999 should raise"
    except ValueError:
        pass
    print("  ok — vision settings roundtrip + validation")


def test_vision_parsing():
    assert VisionWatcher(enabled=False).available() is False
    assert VisionWatcher(enabled=True, api_key="").available() is False

    r = _parse_response('{"label": "CAPTCHA_OR_BLOCK", "summary": "captcha shown"}')
    assert r["label"] == "CAPTCHA_OR_BLOCK"
    r = _parse_response('```json\n{"label": "slots_open", "summary": "dates visible"}\n```')
    assert r["label"] == "SLOTS_OPEN"           # case-insensitive + fence-tolerant
    r = _parse_response("the page shows a LOGIN_NEEDED screen")
    assert r["label"] == "LOGIN_NEEDED"         # falls back to keyword scan
    r = _parse_response('{"label": "BOGUS_LABEL", "summary": "x"}')
    assert r["label"] == "UNUSUAL"              # unknown label coerced
    r = _parse_response("total gibberish with no hints")
    assert r["label"] == "UNUSUAL"
    print("  ok — vision response parsing (fences, case, garbage)")


def test_agent_guard():
    g = AgentGuard(1366, 850, ["ustraveldocs.com"])
    # 0-1000 normalized coordinates → pixels, clipped to viewport
    assert g.scale(0, 0) == (0, 0)
    assert g.scale(1000, 1000) == (1365, 849)
    assert g.scale(500, 500) == (683, 425)
    assert g.scale(-50, -50) == (0, 0)
    assert g.scale(10**9, 10**9) == (1365, 849)
    try:
        g.scale("a", 5)
        assert False, "non-numeric coordinates should raise"
    except AgentGuardError:
        pass
    # domain lock
    assert g.check_navigate("https://www.ustraveldocs.com/in/login") is True
    assert g.check_navigate("https://ustraveldocs.com/") is True
    assert g.check_navigate("https://usvisascheduling.com/") is False
    assert g.check_navigate("https://ustraveldocs.com.evil.com/") is False
    assert g.check_navigate("https://evilustraveldocs.com/") is False
    assert g.check_navigate("not a url") is False
    g2 = AgentGuard(1366, 850, domains_from_base_url("https://www.usvisascheduling.com"))
    assert g2.check_navigate("https://www.usvisascheduling.com/app") is True
    # key combos
    assert g.check_key_combination("Enter") is True
    assert g.check_key_combination("ctrl+Enter") is True
    assert g.check_key_combination("Control+Shift+Enter") is True
    assert g.check_key_combination(["Shift", "Tab"]) is True
    assert g.check_key_combination("Ctrl+W") is False      # closes tab — blocked
    assert g.check_key_combination("Alt+F4") is False      # closes window — blocked
    assert g.check_key_combination("w") is False           # bare letters — blocked
    # loop detection
    g3 = AgentGuard(100, 100, ["x.com"])
    assert g3.record("click_at:1:1") is True
    assert g3.record("click_at:1:1") is True
    assert g3.record("click_at:1:1") is False              # 3rd identical → abort
    g4 = AgentGuard(100, 100, ["x.com"])
    assert g4.record("a") is True and g4.record("b") is True and g4.record("a") is True
    # captcha abort
    assert g4.abort_reason_for_page("Please verify you are human to continue") is not None
    assert g4.abort_reason_for_page("Welcome back, dashboard") is None
    print("  ok — agent guardrails (scale/clip, domain lock, safe keys, loop detect, captcha abort)")


def test_agent_settings_roundtrip():
    merged = apply_settings({}, {
        "consulates": ["New Delhi"],
        "check_minutes": "26",
        "agent_enabled": True,
        "agent_max_steps": 17,
        "agent_max_seconds": 120,
    })
    assert merged["agent"]["enabled"] is True
    assert merged["agent"]["max_steps"] == 17
    assert merged["agent"]["max_seconds"] == 120
    try:
        apply_settings({}, {
            "consulates": ["New Delhi"], "check_minutes": "26",
            "agent_max_steps": 999,
        })
        assert False, "max_steps 999 should raise"
    except ValueError:
        pass
    print("  ok — agent settings roundtrip + validation")


def test_agent_defaults_in_repo_config():
    repo = Path(__file__).resolve().parent.parent / "config.yaml"
    cfg = load_config(repo)
    assert cfg.agent_enabled is False           # opt-in by default
    assert cfg.agent_max_steps == 25
    assert cfg.agent_max_seconds == 240
    assert cfg.agent_model == "gemini-4-hydrogen"
    assert cfg.vision_model == "gemini-3.5-flash-lite"
    print("  ok — repo config.yaml has safe agent defaults + smart model choices")


def test_safety_decision_extraction():
    class _FC:
        pass

    class _Part:
        pass

    req = _Part()
    req.function_call = _FC()
    req.function_call.args = {"safety_decision": {"decision": "require_confirmation"}}
    assert safety_decision(req) == "require_confirmation"

    ok = _Part()
    ok.function_call = _FC()
    ok.function_call.args = {"x": 1, "y": 2}
    assert safety_decision(ok) is None
    print("  ok — safety_decision extraction (require_confirmation detected)")


def test_whatsapp_builders_and_dispatch():
    import os
    from types import SimpleNamespace

    url = build_callmebot_url("+919876543210", "ABC123", "hello world")
    assert url.startswith("https://api.callmebot.com/whatsapp.php?")
    assert "phone=%2B919876543210" in url
    assert "apikey=ABC123" in url and "hello+world" in url
    print("  ok — callmebot URL builder")

    touched = ["WHATSAPP_CALLMEBOT_APIKEY", "WHATSAPP_WEBHOOK_URL",
               "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"]
    saved = {k: os.environ.get(k) for k in touched}
    try:
        calls = []

        def fake_get(u):
            calls.append(("get", u, None))
            return (200, "Message Queued")

        def fake_post(u, **kw):
            calls.append(("post", u, kw))
            return (200, "{}")

        # --- callmebot path
        os.environ["WHATSAPP_CALLMEBOT_APIKEY"] = "KEY123"
        cfg = SimpleNamespace(whatsapp_enabled=True, whatsapp_provider="callmebot",
                              whatsapp_phone="+919876543210")
        assert WhatsAppSender(cfg, http_get=fake_get, http_post=fake_post).send("hi") is True
        assert calls[0][0] == "get" and "apikey=KEY123" in calls[0][1]
        print("  ok — callmebot dispatch")

        # --- webhook path
        calls.clear()
        os.environ["WHATSAPP_WEBHOOK_URL"] = "https://hooks.example.com/visa"
        cfg = SimpleNamespace(whatsapp_enabled=True, whatsapp_provider="webhook", whatsapp_phone="")
        assert WhatsAppSender(cfg, http_get=fake_get, http_post=fake_post).send("bot says hi") is True
        kind, u, kw = calls[0]
        assert kind == "post" and u == "https://hooks.example.com/visa"
        assert kw["json_body"] == {"text": "bot says hi"}
        print("  ok — webhook provider")

        # --- twilio path
        calls.clear()
        os.environ["TWILIO_ACCOUNT_SID"] = "AC123"
        os.environ["TWILIO_AUTH_TOKEN"] = "tok"
        os.environ["TWILIO_WHATSAPP_FROM"] = "whatsapp:+14155238886"
        cfg = SimpleNamespace(whatsapp_enabled=True, whatsapp_provider="twilio",
                              whatsapp_phone="+919876543210")
        assert WhatsAppSender(cfg, http_get=fake_get, http_post=fake_post).send("hey") is True
        kind, u, kw = calls[0]
        assert "AC123" in u and kw["auth"] == ("AC123", "tok")
        assert b"To=whatsapp%3A%2B919876543210" in kw["data"]
        print("  ok — twilio provider")

        # --- disabled sender makes zero network calls
        calls.clear()
        cfg = SimpleNamespace(whatsapp_enabled=False, whatsapp_provider="callmebot",
                              whatsapp_phone="+1")
        assert WhatsAppSender(cfg, http_get=fake_get, http_post=fake_post).send("hi") is False
        assert calls == []
        print("  ok — disabled sender makes no network calls")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


if __name__ == "__main__":
    test_next_check_time()
    test_upcoming_checks()
    test_consulate_normalization()
    test_date_bounds()
    test_relative_date_bounds()
    test_parse_any_date()
    test_parse_minutes()
    test_apply_settings_roundtrip()
    test_update_env()
    test_vision_parsing()
    test_agent_guard()
    test_agent_settings_roundtrip()
    test_agent_defaults_in_repo_config()
    test_safety_decision_extraction()
    test_whatsapp_builders_and_dispatch()
    print("\nAll tests passed.")
