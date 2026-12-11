#!/usr/bin/env python3
"""Fresh-download doctor for the US Visa Slot Bot.

Run this FIRST whenever anything "doesn't work":

    python check_setup.py                 (Windows: .venv\\Scripts\\python check_setup.py)
    .venv/bin/python check_setup.py       (Linux/macOS)

It checks Python, dependencies, Chromium, config.yaml, .env and writable
folders — and tells you the exact command that fixes each problem.
It never prints secret values, only whether they are set.
Exit code 0 = good to run, 1 = something is broken (see [FAIL] lines).
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

failures: list[str] = []
warnings: list[str] = []


def ok(label: str, detail: str = "") -> None:
    print(f"  [  OK  ] {label}" + (f" — {detail}" if detail else ""))


def fail(label: str, detail: str) -> None:
    print(f"  [ FAIL ] {label} — {detail}")
    failures.append(f"{label}: {detail}")


def warn(label: str, detail: str) -> None:
    print(f"  [ warn ] {label} — {detail}")
    warnings.append(f"{label}: {detail}")


print("US Visa Slot Bot — setup check")
print("=" * 60)

# 1) Python version ------------------------------------------------------
v = sys.version_info
if v >= (3, 10):
    ok("Python", f"{v.major}.{v.minor}.{v.micro}")
else:
    fail("Python", f"{v.major}.{v.minor}.{v.micro} — install Python 3.10+ from python.org")

# 2) Importable dependencies ----------------------------------------------
need = {
    "yaml": "pyyaml",
    "dotenv": "python-dotenv",
    "playwright": "playwright",
    "google.genai": "google-genai",
}
for mod, pkg in need.items():
    try:
        importlib.import_module(mod)
        ok(f"import {mod}")
    except Exception as exc:  # noqa: BLE001
        fail(
            f"import {mod}",
            f"package '{pkg}' missing? run:  pip install -r requirements.txt   ({exc})",
        )

# 3) Chromium actually launches -------------------------------------------
try:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        browser.close()
    ok("Chromium", "launches")
except Exception as exc:  # noqa: BLE001
    first = str(exc).splitlines()[0] if str(exc) else repr(exc)
    if "Executable doesn't exist" in str(exc) or "playwright install" in str(exc):
        fail("Chromium", f"not installed — run:  playwright install chromium   ({first})")
    elif "shared libraries" in str(exc) or "error while loading" in str(exc):
        fail("Chromium", f"system libraries missing — Linux: playwright install-deps chromium   ({first})")
    else:
        fail("Chromium", first)

# 4) config.yaml parses ----------------------------------------------------
try:
    from src.config import load_config

    cfg = load_config("config.yaml")
    ok("config.yaml", f"parses (consulates: {', '.join(cfg.consulates)}; mode: {cfg.booking_mode})")
except Exception as exc:  # noqa: BLE001
    fail("config.yaml", str(exc))

# 5) .env sanity (never prints secret VALUES, only presence) --------------
env_path = ROOT / ".env"
if env_path.exists():
    keys: dict[str, bool] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, val = line.partition("=")
        keys[k.strip()] = bool(val.strip().strip('"').strip("'"))
    set_count = sum(1 for v2 in keys.values() if v2)
    ok(".env found", f"{set_count}/{len(keys)} entries have values")
    for k in ("EMAIL_SENDER", "EMAIL_RECIPIENT", "EMAIL_PASSWORD"):
        if not keys.get(k):
            warn("email", f"{k} not set — email alerts DISABLED")
    if not keys.get("GEMINI_API_KEY"):
        warn("vision", "GEMINI_API_KEY not set — screen watching inactive (bot still works)")
    if not any(
        keys.get(k)
        for k in (
            "TELEGRAM_BOT_TOKEN",
            "WHATSAPP_CALLMEBOT_APIKEY",
            "WHATSAPP_WEBHOOK_URL",
            "TWILIO_ACCOUNT_SID",
            "WHATSAPP_META_TOKEN",
        )
    ):
        warn("alerts", "no WhatsApp/Telegram token set — email is your only alert channel")
else:
    warn(".env", "missing — copy .env.example to .env and fill it in "
                 "(email/WhatsApp/Telegram/vision stay off without it)")

# 6) Folders can be created / written ---------------------------------------
for d in ("logs", "screenshots", "profile"):
    try:
        p = ROOT / d
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".probe"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        ok(f"{d}/", "writable")
    except Exception as exc:  # noqa: BLE001
        fail(f"{d}/", f"{exc} — is the folder read-only?")

# 7) GUI dependency (optional) ----------------------------------------------
try:
    importlib.import_module("tkinter")

    ok("tkinter", "available — python gui.py will work")
except Exception:  # noqa: BLE001
    warn("tkinter", "missing (Ubuntu: sudo apt install python3-tk) — gui.py won't start, "
                    "bot.py CLI still works")

print("=" * 60)
if failures:
    print(f"RESULT: {len(failures)} problem(s) found. Fix the [FAIL] lines, then re-run:")
    for f in failures:
        print(f"   - {f}")
    print("\nUseful next steps:")
    print("   pip install -r requirements.txt")
    print("   playwright install chromium")
    sys.exit(1)
print(
    "RESULT: everything looks good."
    + (f"  ({len(warnings)} warning(s) — see [warn] lines)" if warnings else "")
)
print("Next:  python bot.py --self-test   then   python bot.py")
sys.exit(0)
