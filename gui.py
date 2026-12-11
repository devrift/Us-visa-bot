#!/usr/bin/env python3
"""Graphical settings + control panel for the US Visa Slot Bot.

Run it with the same Python that has the dependencies installed:

    source .venv/bin/activate          # Windows: .venv\\Scripts\\activate
    python gui.py                      # or double-click run_gui.bat on Windows

Windows note: tkinter ships with the python.org installer — no extra install
needed. On Ubuntu:  sudo apt install python3-tk
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

try:
    from src.settings_io import (
        apply_settings,
        load_settings,
        read_env,
        save_settings,
        update_env,
    )
except ModuleNotFoundError as exc:
    sys.stderr.write(
        f"[Visa Bot] Missing dependency: {exc}\n\n"
        "Downloaded from GitHub? Do this first:\n"
        "  Windows:  double-click setup.bat   (or: py -3 -m venv .venv, .venv\\Scripts\\activate,\n"
        "            pip install -r requirements.txt, playwright install chromium)\n"
        "  Linux/macOS:  ./setup.sh          (or: python3 -m venv .venv && source .venv/bin/activate\n"
        "            && pip install -r requirements.txt && playwright install chromium)\n\n"
        "Then diagnose anything remaining with:  python check_setup.py\n"
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"
LOG_DIR = ROOT / "logs"
SHOTS_DIR = ROOT / "screenshots"

TIME_PRESETS = {
    "2× per hour  (:26, :30)": "26, 30",
    "4× per hour  (every 15 min, :08/:23/:38/:53)": "8, 23, 38, 53",
    "6× per hour  (every 10 min)": "2, 12, 22, 32, 42, 52",
    "Custom…": None,
}


def open_in_os(path: Path) -> bool:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:  # noqa: BLE001
        return False


class VisaBotGUI:
    def __init__(self, root) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.root = root
        self.root.title("US Visa Slot Bot — Settings & Control")
        self.root.geometry("980x760")
        self.root.minsize(860, 640)

        self.proc: subprocess.Popen | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.bot_running = tk.BooleanVar(value=False)

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.settings_tab = ttk.Frame(nb)
        self.run_tab = ttk.Frame(nb)
        nb.add(self.settings_tab, text="  Settings  ")
        nb.add(self.run_tab, text="  Run & Logs  ")

        self._build_settings_tab()
        self._build_run_tab()
        self._load_from_disk()

    # ================================================================ settings

    def _build_settings_tab(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        tab = self.settings_tab
        pad = {"padx": 10, "pady": 6}

        canvas = tk.Canvas(tab)
        scroll = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        body = ttk.Frame(canvas)
        body.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # --- Consulates ---------------------------------------------------
        cf = ttk.LabelFrame(body, text="Consulates to check (earliest slot across all selected wins)")
        cf.pack(fill=tk.X, **pad)
        self.consul_vars: dict[str, object] = {}
        row = ttk.Frame(cf)
        row.pack(fill=tk.X, padx=8, pady=6)
        for city in ["New Delhi", "Mumbai", "Chennai", "Hyderabad", "Kolkata"]:
            var = tk.BooleanVar(value=True)
            self.consul_vars[city] = var
            ttk.Checkbutton(row, text=city, variable=var).pack(
                side=tk.LEFT, padx=8, pady=2
            )

        btn_row = ttk.Frame(cf)
        btn_row.pack(fill=tk.X, padx=8, pady=(0, 6))
        ttk.Button(btn_row, text="Select all",
                   command=lambda: [v.set(True) for v in self.consul_vars.values()]).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_row, text="Delhi only",
                   command=lambda: [v.set(k == "New Delhi") for k, v in self.consul_vars.items()]).pack(side=tk.LEFT, padx=2)

        # --- Date range ---------------------------------------------------
        df = ttk.LabelFrame(body, text="Acceptable interview date range")
        df.pack(fill=tk.X, **pad)
        ttk.Label(
            df,
            text="Formats:  any   |   2026-06-30   |   +90d / +6m / +1y (relative to today)\n"
                 "The bot ALWAYS books the earliest available date inside this range.\n"
                 "Tip: with 'latest = any' it WILL book even a 1–2 year-out slot.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        grid = ttk.Frame(df)
        grid.pack(fill=tk.X, padx=10, pady=(0, 6))
        ttk.Label(grid, text="Earliest:").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.earliest_var = tk.StringVar(value="any")
        ttk.Entry(grid, textvariable=self.earliest_var, width=18).grid(row=0, column=1, sticky=tk.W, padx=8)
        ttk.Label(grid, text="Latest:").grid(row=0, column=2, sticky=tk.W)
        self.latest_var = tk.StringVar(value="any")
        ttk.Entry(grid, textvariable=self.latest_var, width=18).grid(row=0, column=3, sticky=tk.W, padx=8)

        preset = ttk.Frame(df)
        preset.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(preset, text="Quick set latest:").pack(side=tk.LEFT)
        for label, val in [("No limit", "any"), ("+3 months", "+3m"), ("+6 months", "+6m"), ("+9 months", "+9m")]:
            ttk.Button(preset, text=label,
                       command=lambda v=val: self.latest_var.set(v)).pack(side=tk.LEFT, padx=3)

        # --- Check times ---------------------------------------------------
        sf = ttk.LabelFrame(body, text="Check schedule (when the bot polls ustraveldocs)")
        sf.pack(fill=tk.X, **pad)
        ttk.Label(
            sf,
            text="Slots are released at RANDOM times (roughly a few times per hour) and held only briefly.\n"
                 "If 2×/hour keeps missing them, switch to 4× or 6×/hour — add jitter so it's not robotic.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        preset_row = ttk.Frame(sf)
        preset_row.pack(fill=tk.X, padx=10)
        self.time_preset_var = tk.StringVar(value="2× per hour  (:26, :30)")
        ttk.Label(preset_row, text="Preset:").pack(side=tk.LEFT)
        preset_combo = ttk.Combobox(
            preset_row, textvariable=self.time_preset_var,
            values=list(TIME_PRESETS), state="readonly", width=48,
        )
        preset_combo.pack(side=tk.LEFT, padx=8)
        preset_combo.bind("<<ComboboxSelected>>", self._apply_time_preset)

        min_row = ttk.Frame(sf)
        min_row.pack(fill=tk.X, padx=10, pady=(6, 2))
        ttk.Label(min_row, text="Check minutes past each hour (0-59, comma separated):").pack(side=tk.LEFT)
        self.minutes_var = tk.StringVar(value="26, 30")
        ttk.Entry(min_row, textvariable=self.minutes_var, width=28).pack(side=tk.LEFT, padx=8)

        jit_row = ttk.Frame(sf)
        jit_row.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(jit_row, text="Random jitter (seconds, 0-3600):").pack(side=tk.LEFT)
        self.jitter_var = tk.StringVar(value="0")
        ttk.Entry(jit_row, textvariable=self.jitter_var, width=8).pack(side=tk.LEFT, padx=8)
        ttk.Label(jit_row, text="(e.g. 90 → checks drift randomly by up to 1½ min)").pack(side=tk.LEFT)

        # --- Session keep-alive -------------------------------------------
        kf = ttk.LabelFrame(body, text="Keep session alive (ustraveldocs signs you out when idle)")
        kf.pack(fill=tk.X, **pad)
        ttk.Label(
            kf,
            text="Between checks the bot visits your dashboard like a person — random mouse\n"
                 "moves and small scrolls, no clicks — so the session doesn't expire and the\n"
                 "traffic doesn't look like a script. Skipped while you're rate-limited.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        krow = ttk.Frame(kf)
        krow.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(krow, text="Visit interval (minutes, 0 = off):").pack(side=tk.LEFT)
        self.keepalive_var = tk.StringVar(value="25")
        ttk.Spinbox(krow, from_=0, to=240, textvariable=self.keepalive_var, width=6).pack(side=tk.LEFT, padx=6)
        ttk.Label(krow, text="(25 → visits every ~12–37 min, randomized)").pack(side=tk.LEFT)

        # --- Booking behavior ----------------------------------------------
        bf = ttk.LabelFrame(body, text="Booking behavior")
        bf.pack(fill=tk.X, **pad)
        mode_row = ttk.Frame(bf)
        mode_row.pack(fill=tk.X, padx=10, pady=(8, 0))
        ttk.Label(mode_row, text="Booking mode:").pack(side=tk.LEFT)
        self.booking_mode_var = tk.StringVar(value="auto")
        ttk.Combobox(
            mode_row, textvariable=self.booking_mode_var,
            values=["auto", "fresh", "earlier"], state="readonly", width=10,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Label(
            bf,
            text="auto = book what's missing + honor the earlier-date checkbox below\n"
                 "fresh = NEW booking only — never touches an appointment you already have\n"
                 "earlier = move an existing appointment earlier only — never books anything new",
            justify=tk.LEFT, foreground="#555",
        ).pack(anchor=tk.W, padx=10, pady=(2, 0))
        cb_frame = ttk.Frame(bf)
        cb_frame.pack(fill=tk.X, padx=10, pady=6)
        self.dry_run_var = tk.BooleanVar(value=False)
        self.allow_resched_var = tk.BooleanVar(value=True)
        self.book_ofc_var = tk.BooleanVar(value=True)
        self.keep_mon_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(cb_frame, text="Dry run (look but never book — safe testing)",
                        variable=self.dry_run_var).pack(anchor=tk.W, pady=1)
        ttk.Checkbutton(cb_frame, text="Also book OFC / fingerprint appointment",
                        variable=self.book_ofc_var).pack(anchor=tk.W, pady=1)
        ttk.Checkbutton(cb_frame, text="(auto mode) If already booked: move ONCE to an earlier date (uses your 1 free reschedule)",
                        variable=self.allow_resched_var).pack(anchor=tk.W, pady=1)
        ttk.Checkbutton(cb_frame, text="After booking: keep watching for an even earlier slot",
                        variable=self.keep_mon_var).pack(anchor=tk.W, pady=1)

        num = ttk.Frame(bf)
        num.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(num, text="OFC days before interview:").pack(side=tk.LEFT)
        self.ofc_gap_var = tk.StringVar(value="1")
        ttk.Spinbox(num, from_=1, to=30, textvariable=self.ofc_gap_var, width=5).pack(side=tk.LEFT, padx=6)
        ttk.Label(num, text="   Months to look ahead in calendar:").pack(side=tk.LEFT, padx=(18, 0))
        self.scan_var = tk.StringVar(value="24")
        ttk.Spinbox(num, from_=1, to=36, textvariable=self.scan_var, width=5).pack(side=tk.LEFT, padx=6)
        nr = ttk.Frame(bf)
        nr.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(nr, text="If no interview date exists, alert me at most every (hours, 0 = never):").pack(side=tk.LEFT)
        self.no_int_var = tk.StringVar(value="24")
        ttk.Spinbox(nr, from_=0, to=168, textvariable=self.no_int_var, width=5).pack(side=tk.LEFT, padx=6)

        # --- Vision (Gemini) -----------------------------------------------
        vf = ttk.LabelFrame(body, text="Vision watcher — the bot looks at the screen (optional, Gemini)")
        vf.pack(fill=tk.X, **pad)
        ttk.Label(
            vf,
            text="A screenshot of the page is classified by Gemini on every check\n"
                 "(and optionally every N minutes while idling). Emails you on:\n"
                 "captcha/block · expired session · error modal · hold notice · slots opening.\n"
                 "It NEVER solves captchas and NEVER clicks based on vision.\n"
                 "Screenshots are sent to Google's API — your data leaves this PC.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        self.vision_enabled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            vf, text="Enable Gemini screen watching",
            variable=self.vision_enabled_var,
        ).pack(anchor=tk.W, padx=10, pady=(0, 4))
        vrow = ttk.Frame(vf)
        vrow.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(vrow, text="Model:").pack(side=tk.LEFT)
        self.vision_model_var = tk.StringVar(value="gemini-3.5-flash-lite")
        ttk.Entry(vrow, textvariable=self.vision_model_var, width=30).pack(side=tk.LEFT, padx=6)
        ttk.Label(vrow, text="   Heartbeat minutes (0 = off):").pack(side=tk.LEFT)
        self.vision_heartbeat_var = tk.StringVar(value="10")
        ttk.Spinbox(vrow, from_=0, to=120, textvariable=self.vision_heartbeat_var, width=5).pack(side=tk.LEFT, padx=6)
        krow = ttk.Frame(vf)
        krow.pack(fill=tk.X, padx=10, pady=(2, 8))
        ttk.Label(krow, text="Gemini API key:").pack(side=tk.LEFT)
        self.gemini_key_var = tk.StringVar()
        ttk.Entry(krow, textvariable=self.gemini_key_var, width=36, show="*").pack(side=tk.LEFT, padx=6)
        ttk.Label(krow, text="(free key: aistudio.google.com/apikey — stored in .env)").pack(side=tk.LEFT)
        gbtn = ttk.Frame(vf)
        gbtn.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Button(gbtn, text="Test Gemini key", command=self._test_gemini).pack(side=tk.LEFT)
        self.gemini_status = tk.StringVar(value="")
        ttk.Label(gbtn, textvariable=self.gemini_status, foreground="#0a0").pack(side=tk.LEFT, padx=8)

        # --- Computer-Use agent ------------------------------------------
        af = ttk.LabelFrame(body, text="Computer-Use agent — Gemini drives the browser (advanced, OFF by default)")
        af.pack(fill=tk.X, **pad)
        ttk.Label(
            af,
            text="Fallback only: when the normal bot gets STUCK on an unexpected page/modal,\n"
                 "Gemini's Computer-Use model takes over for a bounded number of steps.\n"
                 "Locked to the portal domain · safe keys only · never solves captchas ·\n"
                 "aborts + emails you on any confirmation prompt or 3x-loop.\n"
                 "Uses many more tokens than the vision watcher.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        self.agent_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            af, text="Enable agent fallback (deterministic flow stays the default)",
            variable=self.agent_enabled_var,
        ).pack(anchor=tk.W, padx=10, pady=(0, 4))
        arow = ttk.Frame(af)
        arow.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Label(arow, text="Max steps:").pack(side=tk.LEFT)
        self.agent_steps_var = tk.StringVar(value="25")
        ttk.Spinbox(arow, from_=1, to=60, textvariable=self.agent_steps_var, width=5).pack(side=tk.LEFT, padx=6)
        ttk.Label(arow, text="   Time limit (seconds):").pack(side=tk.LEFT, padx=(18, 0))
        self.agent_seconds_var = tk.StringVar(value="240")
        ttk.Spinbox(arow, from_=30, to=900, increment=30, textvariable=self.agent_seconds_var, width=6).pack(side=tk.LEFT, padx=6)

        # --- Email -----------------------------------------------------------
        ef = ttk.LabelFrame(body, text="Email alerts (Gmail App Password recommended)")
        ef.pack(fill=tk.X, **pad)
        self.email_enabled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ef, text="Send email when a slot is booked / bot needs help / error",
                        variable=self.email_enabled_var).pack(anchor=tk.W, padx=10, pady=(6, 2))
        egrid = ttk.Frame(ef)
        egrid.pack(fill=tk.X, padx=10, pady=(0, 4))
        ttk.Label(egrid, text="From (sender):").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.sender_var = tk.StringVar()
        ttk.Entry(egrid, textvariable=self.sender_var, width=36).grid(row=0, column=1, sticky=tk.W, padx=8)
        ttk.Label(egrid, text="To (recipient):").grid(row=1, column=0, sticky=tk.W, pady=2)
        self.recipient_var = tk.StringVar()
        ttk.Entry(egrid, textvariable=self.recipient_var, width=36).grid(row=1, column=1, sticky=tk.W, padx=8)
        ttk.Label(egrid, text="App password:").grid(row=2, column=0, sticky=tk.W, pady=2)
        self.password_var = tk.StringVar()
        ttk.Entry(egrid, textvariable=self.password_var, width=36, show="*").grid(row=2, column=1, sticky=tk.W, padx=8)
        ttk.Label(egrid, text="Stored in .env (never in config.yaml / git). Leave blank to keep the saved one.",
                  foreground="#666").grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(2, 4))
        ebtn = ttk.Frame(ef)
        ebtn.pack(fill=tk.X, padx=10, pady=(0, 8))
        ttk.Button(ebtn, text="Send test email", command=self._send_test_email).pack(side=tk.LEFT)

        # --- WhatsApp ---------------------------------------------------------
        wf = ttk.LabelFrame(body, text="WhatsApp alerts (optional) — mirrors every email alert to your phone")
        wf.pack(fill=tk.X, **pad)
        ttk.Label(
            wf,
            text="Secrets are stored in .env — fill only the row for YOUR provider, leave the rest blank.\n"
                 "callmebot: free, personal use (add their bot number to contacts, send it\n"
                 "  'I allow callmebot to send me messages', paste the apikey it replies with).\n"
                 "twilio: WhatsApp Sandbox (free, join code) or a paid sender.\n"
                 "meta: official WhatsApp Cloud API (needs a Meta app + phone number id).\n"
                 "webhook: any HTTP endpoint — gets POST {\"text\": \"...\"} (IFTTT/Make/n8n).",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        self.whatsapp_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            wf, text="Enable WhatsApp alerts",
            variable=self.whatsapp_enabled_var,
        ).pack(anchor=tk.W, padx=10, pady=(0, 4))
        wrow = ttk.Frame(wf)
        wrow.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(wrow, text="Provider:").pack(side=tk.LEFT)
        self.whatsapp_provider_var = tk.StringVar(value="callmebot")
        ttk.Combobox(
            wrow, textvariable=self.whatsapp_provider_var,
            values=["callmebot", "twilio", "meta", "webhook"],
            state="readonly", width=12,
        ).pack(side=tk.LEFT, padx=6)
        ttk.Label(wrow, text="Your number (with country code):").pack(side=tk.LEFT, padx=(18, 0))
        self.whatsapp_phone_var = tk.StringVar()
        ttk.Entry(wrow, textvariable=self.whatsapp_phone_var, width=20).pack(side=tk.LEFT, padx=6)

        wgrid = ttk.Frame(wf)
        wgrid.pack(fill=tk.X, padx=10, pady=2)
        self.wa_secret_vars: dict[str, object] = {}
        wa_fields = [
            ("WHATSAPP_CALLMEBOT_APIKEY", "callmebot apikey:", True),
            ("TWILIO_ACCOUNT_SID", "twilio account SID:", False),
            ("TWILIO_AUTH_TOKEN", "twilio auth token:", True),
            ("TWILIO_WHATSAPP_FROM", "twilio from (whatsapp:+1…):", False),
            ("WHATSAPP_META_TOKEN", "meta access token:", True),
            ("WHATSAPP_META_PHONE_NUMBER_ID", "meta phone number id:", False),
            ("WHATSAPP_WEBHOOK_URL", "webhook URL:", False),
        ]
        for i, (key, label, secret) in enumerate(wa_fields):
            ttk.Label(wgrid, text=label).grid(row=i, column=0, sticky=tk.W, pady=1)
            var = tk.StringVar()
            self.wa_secret_vars[key] = var
            ttk.Entry(
                wgrid, textvariable=var, width=42,
                show="*" if secret else "",
            ).grid(row=i, column=1, sticky=tk.W, padx=6, pady=1)

        wbtn = ttk.Frame(wf)
        wbtn.pack(fill=tk.X, padx=10, pady=(2, 8))
        ttk.Button(wbtn, text="Send test WhatsApp", command=self._send_test_whatsapp).pack(side=tk.LEFT)
        self.whatsapp_status = tk.StringVar(value="")
        ttk.Label(wbtn, textvariable=self.whatsapp_status, foreground="#0a0").pack(side=tk.LEFT, padx=8)

        # --- Telegram ---------------------------------------------------------
        tgf = ttk.LabelFrame(body, text="Telegram alerts — 100% FREE, official, unlimited (recommended)")
        tgf.pack(fill=tk.X, **pad)
        ttk.Label(
            tgf,
            text="2-minute setup, ₹0 forever: open Telegram → message @BotFather → /newbot\n"
                 "→ it replies with a TOKEN. Paste the token below, send ANY message to your\n"
                 "new bot, then click  “Find my chat ID”. Nothing else to buy or renew.",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=10, pady=(6, 2))
        self.telegram_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            tgf, text="Enable Telegram alerts (mirrors every alert)",
            variable=self.telegram_enabled_var,
        ).pack(anchor=tk.W, padx=10, pady=(0, 4))
        trow = ttk.Frame(tgf)
        trow.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(trow, text="Bot token:").pack(side=tk.LEFT)
        self.telegram_token_var = tk.StringVar()
        ttk.Entry(trow, textvariable=self.telegram_token_var, width=42, show="*").pack(side=tk.LEFT, padx=6)
        ttk.Label(trow, text="(stored in .env, never shown/committed)").pack(side=tk.LEFT)
        trow2 = ttk.Frame(tgf)
        trow2.pack(fill=tk.X, padx=10, pady=2)
        ttk.Label(trow2, text="Chat ID:").pack(side=tk.LEFT)
        self.telegram_chat_id_var = tk.StringVar()
        ttk.Entry(trow2, textvariable=self.telegram_chat_id_var, width=22).pack(side=tk.LEFT, padx=6)
        ttk.Label(trow2, text="(numeric, e.g. 123456789 — Find my chat ID fills this in)",
                  foreground="#666").pack(side=tk.LEFT)
        tbtn = ttk.Frame(tgf)
        tbtn.pack(fill=tk.X, padx=10, pady=(2, 8))
        ttk.Button(tbtn, text="Send test Telegram", command=self._send_test_telegram).pack(side=tk.LEFT)
        ttk.Button(tbtn, text="Find my chat ID", command=self._find_chat_id).pack(side=tk.LEFT, padx=6)
        self.telegram_status = tk.StringVar(value="")
        ttk.Label(tbtn, textvariable=self.telegram_status, foreground="#0a0").pack(side=tk.LEFT, padx=8)

        # --- Save / validate -------------------------------------------------
        action = ttk.Frame(body)
        action.pack(fill=tk.X, **pad)
        ttk.Button(action, text="Save settings", command=self._save).pack(side=tk.LEFT, ipadx=8, ipady=2)
        ttk.Button(action, text="Validate config (self-test)", command=self._self_test).pack(side=tk.LEFT, padx=8, ipadx=8, ipady=2)
        self.save_status = tk.StringVar(value="")
        ttk.Label(action, textvariable=self.save_status, foreground="#0a0").pack(side=tk.LEFT, padx=8)

    def _apply_time_preset(self, _event=None) -> None:
        preset = self.time_preset_var.get()
        value = TIME_PRESETS.get(preset)
        if value:
            self.minutes_var.set(value)

    # =================================================================== run

    def _build_run_tab(self) -> None:
        import tkinter as tk
        from tkinter import ttk

        tab = self.run_tab
        top = ttk.Frame(tab)
        top.pack(fill=tk.X, padx=10, pady=10)

        self.start_btn = ttk.Button(top, text="▶  START BOT (manual login)", command=self._start_bot)
        self.start_btn.pack(side=tk.LEFT, ipadx=10, ipady=6)
        self.stop_btn = ttk.Button(top, text="■  STOP", command=self._stop_bot, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=8, ipadx=10, ipady=6)
        ttk.Button(top, text="Check once now", command=self._check_only).pack(side=tk.LEFT, padx=(20, 4))
        ttk.Button(top, text="Self-test", command=self._self_test).pack(side=tk.LEFT, padx=4)

        folder_row = ttk.Frame(tab)
        folder_row.pack(fill=tk.X, padx=10)
        ttk.Button(folder_row, text="Open logs folder",
                   command=lambda: open_in_os(LOG_DIR)).pack(side=tk.LEFT)
        ttk.Button(folder_row, text="Open screenshots folder",
                   command=lambda: open_in_os(SHOTS_DIR)).pack(side=tk.LEFT, padx=6)

        self.run_status = tk.StringVar(value="Bot stopped.")
        status_lbl = ttk.Label(tab, textvariable=self.run_status, font=("Segoe UI", 11, "bold"))
        status_lbl.pack(fill=tk.X, padx=10, pady=(8, 2))

        ttk.Label(tab, text="Live output (the browser window opens on YOUR machine — log in there once):").pack(anchor=tk.W, padx=10)
        log_frame = ttk.Frame(tab)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 10))
        self.log_text = tk.Text(log_frame, wrap=tk.WORD, font=("Consolas", 9), state=tk.DISABLED)
        log_scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    # ================================================================= actions

    def _append_log(self, line: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                self.log_queue.put(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self.log_queue.put(None)  # type: ignore[arg-type]

    def _poll_queue(self) -> None:
        try:
            while True:
                item = self.log_queue.get_nowait()
                if item is None:
                    self._on_bot_exit()
                else:
                    self._append_log(item)
        except queue.Empty:
            pass
        if self.bot_running.get():
            self.root.after(150, self._poll_queue)

    def _on_bot_exit(self) -> None:
        import tkinter as tk

        if not self.bot_running.get():
            return
        self.bot_running.set(False)
        self.proc = None
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        self.run_status.set("Bot stopped.")

    def _launch(self, args: list[str], on_exit_status: str | None = None) -> None:
        import tkinter as tk

        if self.bot_running.get():
            self.run_status.set("Bot already running — stop it first.")
            return
        cmd = [sys.executable, str(ROOT / "bot.py"), *args]
        self._append_log(f"\n$ {' '.join(cmd)}\n")
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(ROOT),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
        except Exception as exc:  # noqa: BLE001
            self.run_status.set(f"Failed to start: {exc}")
            return
        self.proc = proc
        self.bot_running.set(True)
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.run_status.set("Running… (log in in the browser window if prompted)")
        threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        self.root.after(150, self._poll_queue)

    def _start_bot(self) -> None:
        self._append_log(f"\n=== bot started {datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
        self._launch([])

    def _check_only(self) -> None:
        self._launch(["--check-only"])

    def _self_test(self) -> None:
        self._launch(["--self-test"])

    def _stop_bot(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.run_status.set("Stopping…")
            self._append_log("\n[stop requested]\n")

    def _test_gemini(self) -> None:
        from tkinter import messagebox

        try:
            from src.vision import VisionWatcher

            key = self.gemini_key_var.get().strip() or read_env(ENV_PATH).get("GEMINI_API_KEY", "")
            watcher = VisionWatcher(
                enabled=True,
                model=(self.vision_model_var.get().strip() or "gemini-3.5-flash-lite"),
                api_key=key,
            )
            ok, detail = watcher.ping()
            if ok:
                self.gemini_status.set("Gemini OK ✓")
                messagebox.showinfo("Visa Bot", f"Gemini connection works.\n\n{detail}")
            else:
                self.gemini_status.set("Gemini failed")
                messagebox.showwarning("Visa Bot", detail)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Visa Bot", f"Gemini test failed:\n{exc}")

    def _send_test_whatsapp(self) -> None:
        from tkinter import messagebox

        try:
            import os as _os
            import types as _types

            from src.whatsapp import WhatsAppSender

            # Temporarily layer the form values over the saved .env values.
            env = read_env(ENV_PATH)
            for key, var in self.wa_secret_vars.items():
                typed = var.get().strip()
                if typed:
                    _os.environ[key] = typed
                elif env.get(key):
                    _os.environ.setdefault(key, env[key])

            saved_wa = (load_settings(CONFIG_PATH).get("whatsapp") or {})
            cfg = _types.SimpleNamespace(
                whatsapp_enabled=True,
                whatsapp_provider=self.whatsapp_provider_var.get().strip() or "callmebot",
                whatsapp_phone=self.whatsapp_phone_var.get().strip() or saved_wa.get("phone", ""),
            )
            ok = WhatsAppSender(cfg).send("[Visa Bot] Test WhatsApp — alerts are wired up ✓")
            if ok:
                self.whatsapp_status.set("WhatsApp OK ✓")
                messagebox.showinfo("Visa Bot", "Test WhatsApp sent — check your phone.")
            else:
                self.whatsapp_status.set("WhatsApp failed")
                messagebox.showwarning(
                    "Visa Bot",
                    "Sending failed — check the log on the Run tab and that your\n"
                    "provider fields match .env (see README → WhatsApp).",
                )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Visa Bot", f"Test WhatsApp failed:\n{exc}")

    def _send_test_telegram(self) -> None:
        from tkinter import messagebox

        try:
            import os as _os
            import types as _types

            from src.telegram import TelegramSender

            env = read_env(ENV_PATH)
            typed_token = self.telegram_token_var.get().strip()
            if typed_token:
                _os.environ["TELEGRAM_BOT_TOKEN"] = typed_token
            elif env.get("TELEGRAM_BOT_TOKEN"):
                _os.environ.setdefault("TELEGRAM_BOT_TOKEN", env["TELEGRAM_BOT_TOKEN"])
            chat = (
                self.telegram_chat_id_var.get().strip()
                or env.get("TELEGRAM_CHAT_ID", "")
                or str((load_settings(CONFIG_PATH).get("telegram") or {}).get("chat_id", ""))
            )
            if chat:
                _os.environ["TELEGRAM_CHAT_ID"] = chat
            cfg = _types.SimpleNamespace(telegram_enabled=True, telegram_chat_id=chat)
            ok = TelegramSender(cfg).send("[Visa Bot] Test Telegram — alerts are wired up ✓")
            if ok:
                self.telegram_status.set("Telegram OK ✓")
                messagebox.showinfo("Visa Bot", "Test Telegram sent — check your Telegram.")
            else:
                self.telegram_status.set("Telegram failed")
                messagebox.showwarning(
                    "Visa Bot",
                    "Sending failed — check the token / chat id and the Run tab log.",
                )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Visa Bot", f"Test Telegram failed:\n{exc}")

    def _find_chat_id(self) -> None:
        from tkinter import messagebox

        env = read_env(ENV_PATH)
        token = self.telegram_token_var.get().strip() or env.get("TELEGRAM_BOT_TOKEN", "")
        if not token:
            messagebox.showwarning(
                "Visa Bot",
                "Paste the bot token first, then send ANY message to your bot in Telegram.",
            )
            return
        try:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "bot.py"), "--get-chat-id"],
                capture_output=True, text=True, timeout=30,
                env={**os.environ, "TELEGRAM_BOT_TOKEN": token},
            )
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            messagebox.showinfo("Visa Bot — your chat ids", out or "No output from bot.py.")
            import re as _re
            ids = sorted(set(_re.findall(r"chat_id=(-?\d+)", out)))
            if len(ids) == 1:
                self.telegram_chat_id_var.set(ids[0])
                self.telegram_status.set("chat_id filled in ✓ — save settings")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Visa Bot", f"Could not reach Telegram:\n{exc}")

    def _send_test_email(self) -> None:
        from tkinter import messagebox

        try:
            import os as _os

            from src.config import load_config
            from src.notifier import Notifier

            _os.environ.setdefault("CONFIG_PATH", str(CONFIG_PATH))
            cfg = load_config(CONFIG_PATH)
            # Honor the password typed in the form so you can test before saving.
            pwd = self.password_var.get().strip()
            if pwd:
                cfg.email_password = pwd
            if self.sender_var.get().strip():
                cfg.email_sender = self.sender_var.get().strip()
            if self.recipient_var.get().strip():
                cfg.email_recipient = self.recipient_var.get().strip()
            notifier = Notifier(cfg)
            ok = notifier.send(
                "[Visa Bot] Test email",
                "If you can read this, your email alerts are wired up correctly.",
            )
            if ok:
                messagebox.showinfo("Visa Bot", "Test email sent — check your inbox.")
            else:
                messagebox.showwarning(
                    "Visa Bot",
                    "Sending failed (or is disabled) — see the log on the Run tab.",
                )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Visa Bot", f"Test email failed:\n{exc}")

    def _save(self) -> None:
        from tkinter import messagebox

        consul = [name for name, var in self.consul_vars.items() if var.get()]
        settings = {
            "consulates": consul,
            "earliest": self.earliest_var.get(),
            "latest": self.latest_var.get(),
            "check_minutes": self.minutes_var.get(),
            "jitter_seconds": self.jitter_var.get(),
            "booking_mode": self.booking_mode_var.get(),
            "no_interview_alert_hours": self.no_int_var.get(),
            "keepalive_minutes": self.keepalive_var.get(),
            "dry_run": self.dry_run_var.get(),
            "allow_reschedule": self.allow_resched_var.get(),
            "book_ofc": self.book_ofc_var.get(),
            "keep_monitoring_after_booking": self.keep_mon_var.get(),
            "ofc_days_before_interview": self.ofc_gap_var.get(),
            "max_scan_months": self.scan_var.get(),
            "email_enabled": self.email_enabled_var.get(),
            "vision_enabled": self.vision_enabled_var.get(),
            "vision_model": self.vision_model_var.get(),
            "vision_heartbeat_minutes": self.vision_heartbeat_var.get(),
            "agent_enabled": self.agent_enabled_var.get(),
            "agent_max_steps": self.agent_steps_var.get(),
            "agent_max_seconds": self.agent_seconds_var.get(),
            "telegram_enabled": self.telegram_enabled_var.get(),
            "telegram_chat_id": self.telegram_chat_id_var.get(),
            "whatsapp_enabled": self.whatsapp_enabled_var.get(),
            "whatsapp_provider": self.whatsapp_provider_var.get(),
            "whatsapp_phone": self.whatsapp_phone_var.get(),
        }
        try:
            merged = apply_settings(load_settings(CONFIG_PATH), settings)
        except ValueError as exc:
            messagebox.showerror("Visa Bot — invalid settings", str(exc))
            return
        save_settings(CONFIG_PATH, merged)

        sender = self.sender_var.get().strip()
        recipient = self.recipient_var.get().strip()
        pwd = self.password_var.get().strip()
        gemini = self.gemini_key_var.get().strip()
        tg_token = self.telegram_token_var.get().strip()
        wa_secrets = {k: v.get().strip() for k, v in self.wa_secret_vars.items()}
        if sender or recipient or pwd or gemini or tg_token or any(wa_secrets.values()):
            update_env(ENV_PATH, {
                "EMAIL_SENDER": sender or None,  # type: ignore[dict-item]
                "EMAIL_RECIPIENT": recipient or None,  # type: ignore[dict-item]
                "EMAIL_PASSWORD": pwd or None,  # type: ignore[dict-item]
                "GEMINI_API_KEY": gemini or None,  # type: ignore[dict-item]
                "TELEGRAM_BOT_TOKEN": tg_token or None,  # type: ignore[dict-item]
                **{k: (v or None) for k, v in wa_secrets.items()},  # type: ignore[dict-item]
            })
            self.password_var.set("")
            self.gemini_key_var.set("")
            self.telegram_token_var.set("")
            for var in self.wa_secret_vars.values():
                var.set("")

        mins = ", ".join(f":{m:02d}" for m in merged["schedule"]["check_minutes"])
        self.save_status.set(f"Saved ✓  (checks hourly at {mins})")
        self._append_log(
            f"\n[settings saved {datetime.now():%H:%M:%S}] consulates={consul} "
            f"range={merged['date_range']} checks={mins}\n"
        )

    def _load_from_disk(self) -> None:
        cfg = load_settings(CONFIG_PATH)
        for city, var in self.consul_vars.items():
            var.set(city in (cfg.get("consulates") or []))
        dr = cfg.get("date_range") or {}
        self.earliest_var.set(str(dr.get("earliest", "any")))
        self.latest_var.set(str(dr.get("latest", "any")))

        sched = cfg.get("schedule") or {}
        minutes = sched.get("check_minutes", [26, 30])
        try:
            minutes = [int(m) for m in minutes]
        except (TypeError, ValueError):
            minutes = [26, 30]
        self.minutes_var.set(", ".join(str(m) for m in minutes))
        self.jitter_var.set(str(sched.get("jitter_seconds", 0)))

        bk = cfg.get("booking") or {}
        sess = cfg.get("session") or {}
        self.keepalive_var.set(str(sess.get("keepalive_minutes", 25)))
        self.booking_mode_var.set(str(bk.get("mode", "auto")))
        self.no_int_var.set(str(bk.get("no_interview_alert_hours", 24)))
        self.dry_run_var.set(bool(bk.get("dry_run", False)))
        self.allow_resched_var.set(bool(bk.get("allow_reschedule", True)))
        self.book_ofc_var.set(bool(bk.get("book_ofc", True)))
        self.keep_mon_var.set(bool(bk.get("keep_monitoring_after_booking", True)))
        self.ofc_gap_var.set(str(bk.get("ofc_days_before_interview", 1)))
        self.scan_var.set(str(bk.get("max_scan_months", 24)))

        self.email_enabled_var.set(bool((cfg.get("email") or {}).get("enabled", True)))
        vis = cfg.get("vision") or {}
        self.vision_enabled_var.set(bool(vis.get("enabled", True)))
        self.vision_model_var.set(str(vis.get("model", "gemini-3.5-flash-lite")))
        self.vision_heartbeat_var.set(str(vis.get("heartbeat_minutes", 10)))
        ag = cfg.get("agent") or {}
        self.agent_enabled_var.set(bool(ag.get("enabled", False)))
        self.agent_steps_var.set(str(ag.get("max_steps", 25)))
        self.agent_seconds_var.set(str(ag.get("max_seconds", 240)))
        tgc = cfg.get("telegram") or {}
        self.telegram_enabled_var.set(bool(tgc.get("enabled", False)))
        self.telegram_chat_id_var.set(str(tgc.get("chat_id", "")))
        if read_env(ENV_PATH).get("TELEGRAM_BOT_TOKEN"):
            self.telegram_status.set("token saved in .env")
        wa = cfg.get("whatsapp") or {}
        self.whatsapp_enabled_var.set(bool(wa.get("enabled", False)))
        self.whatsapp_provider_var.set(str(wa.get("provider", "callmebot")))
        self.whatsapp_phone_var.set(str(wa.get("phone", "")))
        if read_env(ENV_PATH).get("WHATSAPP_CALLMEBOT_APIKEY") or read_env(ENV_PATH).get("TWILIO_AUTH_TOKEN") or read_env(ENV_PATH).get("WHATSAPP_META_TOKEN") or read_env(ENV_PATH).get("WHATSAPP_WEBHOOK_URL"):
            self.whatsapp_status.set("secrets saved in .env")
        env = read_env(ENV_PATH)
        self.sender_var.set(env.get("EMAIL_SENDER", ""))
        self.recipient_var.set(env.get("EMAIL_RECIPIENT", ""))
        if env.get("GEMINI_API_KEY"):
            self.gemini_status.set("key saved in .env")


def main() -> None:
    try:
        import tkinter as tk
        from tkinter import ttk
    except ModuleNotFoundError:
        sys.stderr.write(
            "[Visa Bot] tkinter is not installed.\n"
            "  Windows/macOS: use the python.org installer (it includes tkinter).\n"
            "  Ubuntu/Debian:  sudo apt install python3-tk\n"
            "Then:  python gui.py\n"
        )
        sys.exit(2)

    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista" if sys.platform.startswith("win") else "clam")
    except Exception:  # noqa: BLE001
        pass
    VisaBotGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
