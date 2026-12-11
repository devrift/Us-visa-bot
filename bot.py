#!/usr/bin/env python3
"""US Visa Slot Bot — autonomous ustraveldocs slot booking.

Usage:
    python bot.py                 # run the bot (manual login, then checks at :26/:30)
    python bot.py --check-only    # log in, run ONE check, then exit (testing)
    python bot.py --self-test     # validate config and print upcoming check times

Setup: see README.md. Edit config.yaml before first run.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from src.agent import BOOK_INTERVIEW_GOAL, GeminiPilot
from src.browser import Browser
from src.config import Config, load_config
from src.logger import get_logger, setup_logging
from src.notifier import Notifier
from src.scheduler import next_check_time, seconds_until, upcoming_checks
from src.ustraveldocs import RateLimited, SessionExpired, SiteError, USTravelDocs
from src.vision import ALERT_LABELS, VisionWatcher

log = get_logger()


@dataclass
class RunState:
    """Memory of what this bot process has already done."""

    we_booked_ofc: bool = False
    we_booked_consular: bool = False
    reschedule_used: bool = False
    rate_limit_alerted: bool = False
    consecutive_errors: int = 0
    vision_alert_at: dict = field(default_factory=dict)  # label -> epoch seconds
    no_interview_alerted_at: float = 0.0


def vision_screen_check(
    site: USTravelDocs,
    watcher: VisionWatcher,
    notifier: Notifier,
    run: RunState,
    context: str,
) -> dict | None:
    """Screenshot + Gemini-classify the current page; email on anything alarming.

    Alerts are rate-limited to one per 30 minutes per label.
    """
    if watcher is None or not watcher.available():
        return None
    try:
        path = site.screenshot(f"vision_{context}")
    except Exception:  # noqa: BLE001
        return None
    if not path:
        return None
    result = watcher.analyze_screenshot(path, focus=context)
    label, summary = result.get("label", "UNAVAILABLE"), result.get("summary", "")
    log.info("Vision[%s] → %s: %s", context, label, summary)
    if label in ALERT_LABELS:
        now = time.time()
        last = run.vision_alert_at.get(label, 0.0)
        if now - last >= 1800:
            run.vision_alert_at[label] = now
            notifier.send(
                f"[Visa Bot] Screen check alert: {label}",
                f"Gemini looked at the portal and saw: {label} — {summary}\n\n"
                f"Context: {context}\n\n"
                "Open the bot's browser window to see it. The bot never solves "
                "captchas — if one is shown, YOU must complete it.",
            )
    return result


def book_best_guarded(
    site: USTravelDocs,
    cfg: Config,
    notifier: Notifier,
    section: str,
    watcher: VisionWatcher | None = None,
    **kwargs,
):
    """book_best() that emails an URGENT warning if it blows up mid-booking.

    ustraveldocs holds a picked slot for a limited time (~1 hour). If the bot
    dies halfway through after selecting date/time, both the interview and the
    OFC/fingerprint appointment can be released — so a human must jump in
    before the hold expires.
    """
    try:
        return site.book_best(section, **kwargs)
    except RateLimited:
        raise
    except Exception as exc:  # noqa: BLE001
        vision_note = ""
        if (
            watcher is not None
            and watcher.available()
            and getattr(cfg, "vision_analyze_on_failure", False)
        ):
            try:
                shot = site.screenshot(f"failure_{section}")
                if shot:
                    seen = watcher.analyze_screenshot(
                        shot, focus=f"the bot failed while booking the {section} appointment"
                    )
                    vision_note = (
                        f"\nGemini sees the page: {seen.get('label')} — "
                        f"{seen.get('summary')}\n"
                    )
            except Exception:  # noqa: BLE001
                pass
        notifier.send(
            f"[Visa Bot] URGENT: finish your {section} booking NOW (1-hour hold)",
            f"The bot failed partway through booking the {section} appointment:\n\n"
            f"{exc}\n{vision_note}\n"
            "If a date/time was selected on the portal, the slot is held only for "
            "about an hour — and the interview + fingerprint (OFC) appointments may "
            "BOTH be released if the hold expires.\n\n"
            "OPEN THE BROWSER WINDOW IMMEDIATELY and either complete the booking "
            "or release/cancel the selection manually.",
        )
        log.exception("Mid-booking failure for %s", section)
        return None


def _load_run_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _mark_reschedule_used(path: Path, from_date: str) -> None:
    """Persist that the one free earlier-date reschedule was consumed.

    Without this, restarting the bot would reset its memory and it could
    move your appointment a second time — the second move is PAID.
    """
    data = _load_run_state(path)
    data["reschedule_used"] = True
    data["reschedule_used_at"] = datetime.now().isoformat(timespec="seconds")
    data["reschedule_used_from"] = from_date
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("Could not persist reschedule state to %s: %s", path, exc)


def _maybe_notify_no_interview(cfg: Config, notifier: Notifier, run: RunState) -> None:
    """Rate-limited heads-up that no interview date exists (yet)."""
    hours = getattr(cfg, "no_interview_alert_hours", 24)
    if hours <= 0:
        return
    now = time.time()
    if now - run.no_interview_alerted_at < hours * 3600:
        return
    run.no_interview_alerted_at = now
    notifier.send(
        "[Visa Bot] No interview date yet — still hunting",
        "The bot checked every consulate you selected and found NO interview "
        "slot in your date range this time. It will keep checking at every "
        "scheduled check-time.\n\n"
        "No news + no booking alert = no slot found. You'll get another note "
        f"at most every {hours} hours, an instant alert the moment a slot is "
        "booked, and an URGENT alert if the bot ever needs you.",
    )


def _fatal_hint(exc: Exception) -> str | None:
    """Translate the classic fresh-download failures into a fix."""
    msg = str(exc).lower()
    if "executable doesn't exist" in msg or "playwright install" in msg or "chrome-headless-shell" in msg:
        return (
            "\nChromium (Playwright) is not installed yet.\n"
            "Fix:  playwright install chromium\n"
            "  (Windows: .venv\\Scripts\\activate first, or just re-run setup.bat)\n"
            "  (Linux:   source .venv/bin/activate  then: playwright install chromium)\n"
            "Or run:  python check_setup.py   — it checks everything.\n"
        )
    if "shared libraries" in msg or "error while loading" in msg or "cannot open shared object" in msg:
        return (
            "\nChromium is installed but system libraries are missing.\n"
            "Linux fix:  playwright install-deps chromium   (may need sudo)\n"
        )
    if "no module named" in msg:
        return (
            "\nA dependency is missing. Fix:  pip install -r requirements.txt\n"
            "Or run:  python check_setup.py\n"
        )
    return None


def build_agent_goal(cfg: Config) -> str:
    date_range = f"{cfg.earliest or 'any'} → {cfg.latest or 'any'}"
    consulates = ", ".join(cfg.consulates)
    return BOOK_INTERVIEW_GOAL.format(date_range=date_range, consulates=consulates)


def run_agent_fallback(site: USTravelDocs, cfg: Config, notifier: Notifier) -> bool:
    """Bounded Gemini Computer-Use attempt after the deterministic flow is stuck."""
    log.warning("Deterministic flow is stuck — launching the bounded Gemini agent…")
    pilot = GeminiPilot(cfg, site.page, notifier)
    result = pilot.run(build_agent_goal(cfg))
    log.info(
        "Agent finished: success=%s steps=%d reason=%s",
        result.success, result.steps, result.reason,
    )
    return result.success


def handle_unconfirmed(notifier: Notifier, slot) -> bool:
    """Submit was clicked but confirmation wasn't detected.

    Always stops the bot: retrying could double-book an appointment or,
    worse, burn the paid second reschedule without the user's knowledge.
    """
    notifier.send(
        f"[Visa Bot] URGENT: verify your {slot.section} appointment NOW",
        f"The bot clicked Submit for a {slot.section} appointment at "
        f"{slot.consulate} on {slot.day} — but the page never showed a "
        "confirmation.\n\n"
        "The bot is STOPPING so it cannot double-book or spend another "
        "reschedule (the second one costs a new MRV fee).\n\n"
        "OPEN THE PORTAL NOW and check your appointments. If nothing was "
        "booked, simply run the bot again; if it booked, you're done.",
    )
    log.error(
        "Booking outcome UNKNOWN for %s at %s — stopping to protect your slot.",
        slot.day, slot.consulate,
    )
    return True


def run_check(
    site: USTravelDocs,
    cfg: Config,
    notifier: Notifier,
    run: RunState,
    watcher: VisionWatcher | None = None,
    state_path: Path | None = None,
) -> bool:
    """Perform one slot check. Returns True if the bot should stop."""
    gap = cfg.ofc_days_before_interview

    # --- Session -----------------------------------------------------------
    try:
        site.ensure_logged_in()
    except SessionExpired:
        log.warning("Session expired — alerting user and waiting for re-login.")
        notifier.session_expired()
        site.wait_for_login()

    # --- Navigate ----------------------------------------------------------
    try:
        site.goto_appointment_page()
    except RateLimited:
        raise
    except SiteError as exc:
        log.error("Navigation failed: %s", exc)
        if cfg.agent_enabled and not cfg.dry_run:
            run_agent_fallback(site, cfg, notifier)
            # Whatever the agent did, the deterministic loop resumes next check.
            return False
        run.consecutive_errors += 1
        if run.consecutive_errors >= 3:
            notifier.error(f"Bot failed to reach the appointment page 3 times.\n\n{exc}")
            run.consecutive_errors = 0
        return False
    run.consecutive_errors = 0

    # --- Vision: what does the page actually SHOW right now? ----------------
    vision_screen_check(site, watcher, notifier, run, "check")

    # --- Current state -----------------------------------------------------
    state = site.read_appointment_state()
    ofc_booked = state.ofc_booked or run.we_booked_ofc
    consular_booked = state.consular_booked or run.we_booked_consular
    ofc_date = state.ofc_date
    consular_date = state.consular_date
    log.info(
        "Current appointments — OFC: %s (%s), Consular: %s (%s)",
        "booked" if ofc_booked else "not booked", ofc_date,
        "booked" if consular_booked else "not booked", consular_date,
    )

    mode = (getattr(cfg, "booking_mode", "auto") or "auto").lower()
    can_fresh = mode in ("auto", "fresh")           # may create NEW bookings
    can_move_earlier = mode == "earlier" or (mode == "auto" and cfg.allow_reschedule)
    booked_interview_now = False
    log.info("Booking mode: %s", mode)

    # --- 1. Consular interview (fresh booking only) -------------------------
    # Interview FIRST: the OFC/biometrics date is meaningless without an
    # interview, and ustraveldocs releases both together if a hold expires.
    if can_fresh and not consular_booked:
        # Interview must be at least `gap` days after the OFC.
        after = ofc_date + timedelta(days=gap - 1) if ofc_date else None
        slot = book_best_guarded(site, cfg, notifier, "consular", watcher, after=after)
        if slot and not slot.confirmed:
            return handle_unconfirmed(notifier, slot)
        if slot:
            notifier.booked(
                "Consular interview", slot.consulate, str(slot.day), ""
            )
            run.we_booked_consular = True
            consular_booked = True
            consular_date = slot.day
            booked_interview_now = True
            if not cfg.keep_monitoring_after_booking:
                log.info("Booking complete — stopping (keep_monitoring_after_booking=false).")
                return True
        else:
            log.info("No consular slots in the configured date range this check.")
            _maybe_notify_no_interview(cfg, notifier, run)

    # --- 2. OFC / biometrics — only once the interview is secured ----------
    if can_fresh and cfg.book_ofc and not ofc_booked:
        if consular_booked and consular_date:
            # OFC must be at least `gap` days BEFORE the interview.
            before = consular_date - timedelta(days=gap - 1)
            slot = book_best_guarded(site, cfg, notifier, "ofc", watcher, before=before)
            if slot and not slot.confirmed:
                return handle_unconfirmed(notifier, slot)
            if slot:
                notifier.booked("OFC / biometrics", slot.consulate, str(slot.day), "")
                run.we_booked_ofc = True
                ofc_booked = True
                ofc_date = slot.day
            else:
                log.info("No OFC slots found this check.")
        else:
            log.info(
                "Interview date not secured yet — NOT booking a standalone OFC "
                "(it would be orphaned and useless without an interview)."
            )

    # --- 3. Move an existing appointment EARLIER (one free reschedule) ------
    if (
        consular_booked
        and can_move_earlier
        and not run.reschedule_used
        and consular_date
        and not booked_interview_now
    ):
        after = ofc_date + timedelta(days=gap - 1) if ofc_date else None
        # `before=consular_date` => only strictly EARLIER dates qualify.
        slot = book_best_guarded(
            site, cfg, notifier, "consular", watcher, after=after, before=consular_date
        )
        if slot and not slot.confirmed:
            return handle_unconfirmed(notifier, slot)
        if slot:
            notifier.booked(
                "Consular interview (rescheduled earlier)",
                slot.consulate, str(slot.day), "",
            )
            run.reschedule_used = True
            if state_path is not None:
                _mark_reschedule_used(state_path, str(consular_date))
            log.info("Free reschedule used — stopping.")
            return True
        log.info("No earlier consular slot available this check.")

    # --- 4. Nothing left to do? --------------------------------------------
    if consular_booked and not can_move_earlier:
        log.info("Appointment booked and moving it earlier is disabled for this mode — stopping.")
        return True
    if consular_booked and run.reschedule_used:
        return True
    return False


def self_test(cfg: Config) -> None:
    print("Config OK\n")
    print(f"  Site        : {cfg.base_url}")
    print(f"  Consulates  : {', '.join(cfg.consulates)}")
    print(f"  Date range  : {cfg.earliest or 'any'}  ->  {cfg.latest or 'any'}")
    print(f"  Scan ahead  : {cfg.max_scan_months} months")
    print(
        f"  Vision      : {'on' if cfg.vision_enabled else 'off'} "
        f"(model={cfg.vision_model}, heartbeat={cfg.vision_heartbeat_minutes}m, "
        f"GEMINI_API_KEY {'set' if os.environ.get('GEMINI_API_KEY') else 'NOT set'})"
    )
    print(
        f"  Agent       : {'on (fallback on stuck page)' if cfg.agent_enabled else 'OFF'} "
        f"(model={cfg.agent_model}, max_steps={cfg.agent_max_steps}, max_seconds={cfg.agent_max_seconds})"
    )
    mode_desc = {
        "auto": "book what's missing + one move to an earlier date",
        "fresh": "NEW bookings only (existing appointment untouched)",
        "earlier": "move an EXISTING appointment earlier only (no new bookings)",
    }.get(cfg.booking_mode, cfg.booking_mode)
    print(f"  Booking mode: {cfg.booking_mode} — {mode_desc}")
    print(f"  No-interview alert: every {cfg.no_interview_alert_hours}h"
          f"{' (off)' if cfg.no_interview_alert_hours == 0 else ''}")
    print(
        f"  Keep-alive  : {'every ~' + str(cfg.keepalive_minutes) + ' min (randomized x0.5-1.5)' if cfg.keepalive_minutes else 'OFF'}"
    )
    print(
        f"  WhatsApp    : {'on' if cfg.whatsapp_enabled else 'OFF'} "
        f"(provider={cfg.whatsapp_provider}, phone={'set' if cfg.whatsapp_phone else 'not set'})"
    )
    print(
        f"  Telegram    : {'on' if cfg.telegram_enabled else 'OFF'} "
        f"({'chat_id set' if (cfg.telegram_chat_id or os.environ.get('TELEGRAM_CHAT_ID')) else 'chat_id MISSING'}, "
        f"TELEGRAM_BOT_TOKEN {'set' if os.environ.get('TELEGRAM_BOT_TOKEN') else 'NOT set'})"
    )
    print(f"  Check times : every hour at {', '.join(':' + str(m).zfill(2) for m in cfg.check_minutes)}")
    if cfg.jitter_seconds:
        print(f"  Jitter      : +0-{cfg.jitter_seconds}s random delay per check")
    print(f"  Dry run     : {cfg.dry_run}")
    print(f"  Reschedule  : {'allowed (one free)' if cfg.allow_reschedule else 'disabled'}")
    print(f"  Email       : {'on' if cfg.email_enabled else 'off'} "
          f"({cfg.email_sender or 'sender not set'} -> {cfg.email_recipient or 'recipient not set'})")
    print("\nUpcoming checks:")
    for t in upcoming_checks(datetime.now(), cfg.check_minutes, count=6):
        print(f"  {t:%Y-%m-%d %H:%M}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="US Visa Slot Bot")
    p.add_argument("--config", default="config.yaml", help="Path to config file")
    p.add_argument("--check-only", action="store_true",
                   help="Run a single check after login, then exit")
    p.add_argument("--agent-run", action="store_true",
                   help="After login, let the bounded Gemini Computer-Use agent attempt one booking, then exit")
    p.add_argument("--self-test", action="store_true",
                   help="Validate config and print upcoming check times")
    p.add_argument("--headless", action="store_true",
                   help="Run the browser headless (no manual login possible)")
    p.add_argument("--get-chat-id", action="store_true",
                   help="Print the Telegram chat ids your bot can see (after you message it once), then exit")
    return p.parse_args()


def main() -> int:
    args = parse_args()

    if args.get_chat_id:
        from dotenv import load_dotenv
        load_dotenv()
        from src.telegram import fetch_chat_ids

        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            print("TELEGRAM_BOT_TOKEN is not set in .env — add it first:")
            print("  message @BotFather -> /newbot -> copy the token -> .env")
            return 2
        try:
            chats = fetch_chat_ids(token)
        except Exception as exc:  # noqa: BLE001
            print(f"Could not reach Telegram: {exc}")
            return 1
        if not chats:
            print("No chats found yet.")
            print("Open Telegram, send ANY message to your bot, then re-run --get-chat-id.")
            return 0
        print("Chats your bot can see:")
        for chat in chats:
            label = chat.get("title") or chat.get("first_name") or chat.get("username") or ""
            print(f"  chat_id={chat.get('id')}  type={chat.get('type', '?')}  {label}")
        print("\nPut the right chat_id in config.yaml (telegram.chat_id) or")
        print(".env (TELEGRAM_CHAT_ID), and tick 'Enable Telegram alerts' in the GUI.")
        return 0

    setup_logging()

    try:
        cfg = load_config(args.config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    if args.headless:
        cfg.headless = True

    if args.self_test:
        self_test(cfg)
        return 0

    notifier = Notifier(cfg)
    watcher = VisionWatcher(enabled=cfg.vision_enabled, model=cfg.vision_model)
    run = RunState()
    state_path = Path(args.config).resolve().with_name(".visa-bot-state.json")
    state = _load_run_state(state_path)
    if state.get("reschedule_used"):
        run.reschedule_used = True
        log.info(
            "Earlier-date reschedule already used (marked %s) — the bot will not "
            "move your appointment again. Delete %s only if no reschedule "
            "actually happened.",
            state.get("reschedule_used_at", "unknown"), state_path,
        )
    backoff_until: datetime | None = None

    log.info("Starting US Visa Slot Bot")
    log.info("Consulates: %s", ", ".join(cfg.consulates))
    log.info("Date range: %s -> %s", cfg.earliest or "any", cfg.latest or "any")
    log.info("Checks every hour at: %s", ", ".join(":" + str(m).zfill(2) for m in cfg.check_minutes))
    if cfg.dry_run:
        log.warning("DRY RUN is ON — the bot will look but never book.")

    try:
        with Browser(cfg) as browser:
            site = USTravelDocs(browser.page, cfg)

            # Manual login (once; again only if the session expires).
            site.wait_for_login()

            if args.agent_run:
                result = GeminiPilot(cfg, site.page, notifier).run(build_agent_goal(cfg))
                log.info(
                    "Agent finished: success=%s steps=%d reason=%s",
                    result.success, result.steps, result.reason,
                )
                return 0 if result.success else 1

            if args.check_only:
                run_check(site, cfg, notifier, run, watcher, state_path)
                log.info("Check-only run finished.")
                return 0

            last_heartbeat = time.monotonic()
            heartbeat_s = cfg.vision_heartbeat_minutes * 60

            def _keepalive_interval() -> float:
                base = cfg.keepalive_minutes * 60
                return random.uniform(0.5, 1.5) * base if base > 0 else 0.0

            last_keepalive = time.monotonic()
            next_keepalive = _keepalive_interval()
            if cfg.keepalive_minutes > 0:
                log.info(
                    "Keep-alive enabled — the bot will visit the dashboard like a "
                    "person every ~%d min (randomized) so the session does not expire.",
                    cfg.keepalive_minutes,
                )
            if watcher.available() and heartbeat_s > 0:
                log.info(
                    "Vision heartbeat every %d minute(s) while idling.",
                    cfg.vision_heartbeat_minutes,
                )

            if cfg.check_on_start:
                log.info("Running an immediate check (check_on_start=true)…")
                try:
                    if run_check(site, cfg, notifier, run, watcher, state_path):
                        log.info("Bot finished.")
                        return 0
                except RateLimited:
                    backoff_until = datetime.now() + timedelta(minutes=20)
                    log.warning("Rate limited — backing off for 20 minutes.")

            while True:
                now = datetime.now()
                nxt = next_check_time(now, cfg.check_minutes)
                in_backoff = False
                if backoff_until and backoff_until > nxt:
                    nxt = backoff_until
                    backoff_until = None
                    in_backoff = True
                wait = seconds_until(nxt, datetime.now())
                if cfg.jitter_seconds:
                    jitter = random.uniform(0, cfg.jitter_seconds)
                    wait += jitter
                else:
                    jitter = 0.0
                log.info(
                    "Next check at %s (in %.1f minutes). Bot is idling…",
                    (nxt + timedelta(seconds=jitter)).strftime("%H:%M:%S"), wait / 60,
                )
                # Idle until the next check in short steps so the vision
                # heartbeat can "look at the screen" between checks.
                remaining = wait
                while remaining > 0:
                    step = min(15.0, remaining)
                    time.sleep(step)
                    remaining -= step
                    if (
                        watcher.available()
                        and heartbeat_s > 0
                        and time.monotonic() - last_heartbeat >= heartbeat_s
                    ):
                        last_heartbeat = time.monotonic()
                        vision_screen_check(site, watcher, notifier, run, "heartbeat")
                    if (
                        not in_backoff
                        and cfg.keepalive_minutes > 0
                        and time.monotonic() - last_keepalive >= next_keepalive
                    ):
                        last_keepalive = time.monotonic()
                        next_keepalive = _keepalive_interval()
                        try:
                            site.keepalive_visit()
                        except SessionExpired:
                            log.warning(
                                "Keep-alive detected an expired session — "
                                "alerting you and waiting for re-login."
                            )
                            notifier.session_expired()
                            site.wait_for_login()
                        except Exception as exc:  # noqa: BLE001
                            log.warning("Keep-alive visit failed (ignored): %s", exc)

                log.info("=" * 60)
                log.info("Running scheduled check…")
                try:
                    stop = run_check(site, cfg, notifier, run, watcher, state_path)
                except RateLimited:
                    backoff_until = datetime.now() + timedelta(minutes=20)
                    log.warning("Rate limited — backing off for 20 minutes.")
                    if not run.rate_limit_alerted:
                        notifier.error(
                            "The portal is rate-limiting this account. "
                            "The bot is backing off for 20 minutes. "
                            "Avoid logging in manually during this time."
                        )
                        run.rate_limit_alerted = True
                    continue
                except KeyboardInterrupt:
                    raise
                except Exception as exc:  # noqa: BLE001 - keep the bot alive
                    run.consecutive_errors += 1
                    log.exception("Unexpected error during check: %s", exc)
                    if run.consecutive_errors >= 3:
                        notifier.error(f"Bot hit 3 unexpected errors in a row.\n\n{exc}")
                        run.consecutive_errors = 0
                    continue
                run.rate_limit_alerted = False

                if stop:
                    log.info("Bot finished — all done.")
                    return 0
    except KeyboardInterrupt:
        log.info("Stopped by user (Ctrl+C).")
        return 0
    except SessionExpired as exc:
        log.error("%s", exc)
        return 1
    except Exception as exc:  # noqa: BLE001 - last-resort friendly error
        log.exception("Fatal error: %s", exc)
        hint = _fatal_hint(exc)
        if hint:
            print(hint, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
