"""Interaction with the ustraveldocs (India) appointment portal.

Everything here is best-effort automation of the public web UI:
login detection, navigating to the appointment page, scanning the
calendar for open dates across consulates, and booking a slot.

If a selector misses on the live site, the bot saves a screenshot +
page HTML under screenshots/ so the flow can be fixed quickly.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import Locator, Page

from .config import Config
from .logger import get_logger

log = get_logger()

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

# Text fragments that indicate the account is being rate-limited / blocked.
RATE_LIMIT_HINTS = (
    "exceeded", "too many", "try again later", "temporarily blocked",
    "suspicious activity", "maximum number of attempts",
)

# Text fragments that indicate a successful booking.
CONFIRM_HINTS = (
    "has been scheduled", "appointment scheduled", "successfully scheduled",
    "appointment confirmed", "your appointment is scheduled",
)


class SiteError(Exception):
    """Generic portal interaction failure."""


class SessionExpired(SiteError):
    """The login session is gone; a human must log in again."""


class RateLimited(SiteError):
    """The portal is rate-limiting us; back off before retrying."""


@dataclass
class Slot:
    consulate: str
    day: date
    section: str  # "ofc" or "consular"
    # False when Submit was clicked but no confirmation was detected —
    # the booking may or may not have happened; the bot must NOT retry then
    # (would risk a double booking / burn the paid second reschedule).
    confirmed: bool = True


@dataclass
class AppointmentState:
    ofc_date: date | None = None
    consular_date: date | None = None
    ofc_booked: bool = False
    consular_booked: bool = False
    raw: str = ""


def human_delay(low: float = 1.5, high: float = 4.0) -> None:
    """Sleep a random human-like interval."""
    time.sleep(low + (high - low) * __import__("random").random())


def parse_any_date(text: str) -> date | None:
    """Best-effort extraction of a date from free text."""
    if not text:
        return None
    # 2026-03-15
    m = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    # 15-Mar-2026 / 15 March 2026 / 15/Mar/2026
    m = re.search(
        r"\b(\d{1,2})[\s\-/]+([A-Za-z]{3,9})[\s\-/]+(20\d{2})\b", text
    )
    if m:
        month = MONTHS.get(m.group(2).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(1)))
            except ValueError:
                pass
    # March 15, 2026
    m = re.search(r"\b([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(20\d{2})\b", text)
    if m:
        month = MONTHS.get(m.group(1).lower())
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(2)))
            except ValueError:
                pass
    return None


class USTravelDocs:
    def __init__(self, page: Page, cfg: Config, shots_dir: str = "screenshots"):
        self.page = page
        self.cfg = cfg
        self.shots = Path(shots_dir)
        self.shots.mkdir(parents=True, exist_ok=True)
        page.set_default_timeout(20_000)

    # ------------------------------------------------------------------ util

    def screenshot(self, name: str) -> str:
        path = self.shots / f"{name}.png"
        try:
            self.page.screenshot(path=str(path))
        except Exception:  # noqa: BLE001
            return ""
        return str(path)

    def dump_debug(self, name: str) -> None:
        """Save page HTML for selector debugging."""
        try:
            (self.shots / f"{name}.html").write_text(
                self.page.content(), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass

    def body_text(self) -> str:
        try:
            return self.page.locator("body").inner_text(timeout=5_000)
        except Exception:  # noqa: BLE001
            return ""

    def _check_rate_limit(self, text: str | None = None) -> None:
        text = (text or self.body_text()).lower()
        if any(h in text for h in RATE_LIMIT_HINTS):
            raise RateLimited("Portal appears to be rate-limiting this account.")

    def find_hold_notice(self) -> str | None:
        """Return the on-page slot-hold / time-limit notice, if any.

        ustraveldocs holds a chosen slot for a limited time (commonly ~1 hour).
        If the user (or this bot) doesn't finish inside that window, the slot
        is released — together with the paired OFC/fingerprint appointment.
        """
        text = self.body_text().lower()
        for phrase in (
            "one hour", "1 hour", "60 minute", "60-minute",
            "held for", "hold expires", "expires in", "time limit",
            "reservation", "will be released", "complete within",
        ):
            idx = text.find(phrase)
            if idx != -1:
                return " ".join(text[max(0, idx - 100): idx + 160].split())
        return None

    def _first_visible(self, *locators: Locator) -> Locator | None:
        for loc in locators:
            try:
                if loc.count() > 0 and loc.first.is_visible():
                    return loc.first
            except Exception:  # noqa: BLE001
                continue
        return None

    def _click_text(self, *texts: str, timeout_ms: int = 5_000) -> bool:
        """Click the first visible element whose text matches any of `texts`."""
        for text in texts:
            try:
                loc = self.page.get_by_text(text, exact=False).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=timeout_ms)
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    # ----------------------------------------------------------------- login

    def is_logged_in(self) -> bool:
        """Heuristic: dashboard markers present and no login form."""
        try:
            url = self.page.url.lower()
            if "login" in url or "signin" in url:
                # Could still be logged in if dashboard markers show.
                pass
            text = self.body_text().lower()
            markers = ("dashboard", "logout", "sign out", "my account", "continue")
            return any(m in text for m in markers) and "password" not in text[:2000]
        except Exception:  # noqa: BLE001
            return False

    def wait_for_login(self, timeout_minutes: int = 30) -> None:
        """Wait until the user has logged in manually in the browser."""
        log.info("=" * 60)
        log.info("MANUAL LOGIN REQUIRED")
        log.info("Please log in to ustraveldocs in the browser window.")
        log.info("The bot will continue automatically once you are logged in.")
        log.info("=" * 60)

        self.page.goto(self.cfg.login_url, wait_until="domcontentloaded")
        deadline = time.time() + timeout_minutes * 60
        reminded = False
        while time.time() < deadline:
            if self.is_logged_in():
                log.info("Login detected — bot is now in control.")
                return
            if not reminded and time.time() > deadline - timeout_minutes * 60 + 120:
                log.info("Still waiting for login… (complete the captcha if shown)")
                reminded = True
            time.sleep(5)
        raise SessionExpired("Timed out waiting for manual login.")

    def ensure_logged_in(self) -> None:
        if not self.is_logged_in():
            raise SessionExpired("Session expired — manual login required.")

    # ------------------------------------------------------------- navigation

    def goto_appointment_page(self) -> None:
        """Navigate from the dashboard to the appointment scheduling page."""
        self.ensure_logged_in()
        page = self.page

        # If we are already on a scheduling page, stay put.
        if self._looks_like_schedule_page():
            return

        # 1) Dashboard -> "Continue" -> application steps.
        if self._click_text("Continue"):
            human_delay()
            if self._looks_like_schedule_page():
                return

        # 2) Look for a direct scheduling link anywhere on the page.
        for label in (
            "Schedule an Appointment",
            "Reschedule an Appointment",
            "Schedule Appointment",
            "Reschedule Appointment",
            "Book Appointment",
        ):
            if self._click_text(label):
                human_delay()
                if self._looks_like_schedule_page():
                    return

        # 3) Walk the application step links (ustraveldocs uses step pages).
        for step in ("Appointment", "Payments", "Review"):
            if self._click_text(step):
                human_delay()
                for label in ("Schedule an Appointment", "Reschedule an Appointment"):
                    if self._click_text(label):
                        human_delay()
                        if self._looks_like_schedule_page():
                            return

        self.screenshot("not_on_schedule_page")
        self.dump_debug("not_on_schedule_page")
        raise SiteError(
            "Could not reach the appointment scheduling page. "
            "See screenshots/not_on_schedule_page.png — the page flow may "
            "differ from what the bot expects."
        )

    def keepalive_visit(self) -> None:
        """A lightweight, human-looking dashboard visit that keeps the
        ustraveldocs session from expiring while the bot idles.

        ustraveldocs signs users out after a period of inactivity. This
        reloads the dashboard and moves the mouse / scrolls a little like
        a person skimming the page. It never clicks anything transactional.
        Skipped entirely during a rate-limit backoff. Raises SessionExpired
        if the login is gone (so the caller can alert + wait for re-login).
        """
        page = self.page
        try:
            page.goto(self.cfg.base_url, wait_until="domcontentloaded", timeout=30_000)
        except Exception as exc:  # noqa: BLE001
            log.warning("Keep-alive visit could not load the page: %s", exc)
            return
        human_delay(1.5, 4.0)
        try:
            if not self.is_logged_in():
                raise SessionExpired("Session expired — detected during keep-alive.")
            vw = self.page.viewport_size or {"width": 1280, "height": 720}
            for _ in range(random.randint(2, 4)):
                x = random.uniform(vw["width"] * 0.15, vw["width"] * 0.85)
                y = random.uniform(vw["height"] * 0.20, vw["height"] * 0.80)
                page.mouse.move(x, y)
                human_delay(0.4, 1.2)
            page.mouse.wheel(0, random.randint(200, 520))
            human_delay(1.0, 3.0)
            page.mouse.wheel(0, -random.randint(120, 420))
            human_delay(1.0, 2.5)
            log.info("Keep-alive visit done — session kept warm.")
        except SessionExpired:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Keep-alive interaction failed (ignored): %s", exc)

    def _looks_like_schedule_page(self) -> bool:
        text = self.body_text().lower()
        hints = ("schedule an appointment", "reschedule", "select date",
                 "available dates", "consulate", "embassy")
        return sum(1 for h in hints if h in text) >= 2

    # ------------------------------------------------------- appointment state

    def read_appointment_state(self) -> AppointmentState:
        """Best-effort read of already-booked OFC / consular appointments."""
        text = self.body_text()
        state = AppointmentState(raw=text[:4000])
        low = text.lower()

        # Split the page into OFC-ish and consular-ish chunks when possible.
        ofc_chunk = self._chunk_around(text, ("ofc", "biometric", "vac"))
        cons_chunk = self._chunk_around(
            text, ("consular", "interview", "embassy", "consulate")
        )

        state.ofc_date = parse_any_date(ofc_chunk)
        state.consular_date = parse_any_date(cons_chunk)
        if state.consular_date is None:
            # Fall back to any date mentioned near "appointment".
            state.consular_date = parse_any_date(
                self._chunk_around(text, ("appointment",))
            )

        state.ofc_booked = state.ofc_date is not None or (
            "ofc" in low and ("scheduled" in low or "appointment" in low)
        )
        state.consular_booked = state.consular_date is not None or (
            ("consular" in low or "interview" in low)
            and ("scheduled" in low or "appointment" in low)
        )
        return state

    @staticmethod
    def _chunk_around(text: str, keywords: tuple[str, ...], window: int = 600) -> str:
        low = text.lower()
        parts = []
        for kw in keywords:
            start = 0
            while True:
                idx = low.find(kw, start)
                if idx == -1:
                    break
                parts.append(text[max(0, idx - window): idx + window])
                start = idx + len(kw)
        return "\n".join(parts)

    # ------------------------------------------------------------- consulates

    def select_consulate(self, name: str) -> bool:
        """Select a consulate on the scheduling page. Returns success."""
        page = self.page
        # Native <select> first.
        try:
            selects = page.locator("select")
            for i in range(selects.count()):
                sel = selects.nth(i)
                try:
                    sel.select_option(label=name, timeout=3_000)
                    human_delay(1.0, 2.5)
                    return True
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        # Custom dropdown: click the current value, then the option text.
        if self._click_text(name):
            human_delay(0.8, 1.8)
            return True
        log.warning("Could not select consulate %r on the page.", name)
        return False

    # --------------------------------------------------------------- calendar

    def _calendar_month_year(self) -> tuple[int, int] | None:
        """Read the month/year currently shown in the calendar header."""
        text = self.body_text()
        m = re.search(
            r"\b(January|February|March|April|May|June|July|August|September|"
            r"October|November|December)\s+(20\d{2})\b",
            text,
            re.IGNORECASE,
        )
        if m:
            return int(m.group(2)), MONTHS[m.group(1).lower()]
        m = re.search(
            r"\b(20\d{2})[-/](\d{1,2})\b", text
        )
        if m:
            return int(m.group(1)), int(m.group(2))
        return None

    def _day_cells(self) -> list[tuple[int, Locator]]:
        """Return (day_number, locator) for clickable calendar day cells."""
        page = self.page
        cells: list[tuple[int, Locator]] = []
        seen: set[tuple[int, str]] = set()

        # Strategy 1: links / buttons / cells with a bare day number.
        candidates = page.locator(
            "a, button, td, div, span, li, input[type='button'], input[type='submit']"
        )
        try:
            count = candidates.count()
        except Exception:  # noqa: BLE001
            count = 0
        for i in range(min(count, 800)):
            el = candidates.nth(i)
            try:
                if not el.is_visible():
                    continue
                txt = (el.inner_text(timeout=500) or "").strip()
                if not re.fullmatch(r"\d{1,2}", txt):
                    continue
                day = int(txt)
                if not 1 <= day <= 31:
                    continue
                # Skip disabled / past cells.
                cls = (el.get_attribute("class") or "").lower()
                disabled = (
                    el.get_attribute("disabled") is not None
                    or "disabled" in cls
                    or "past" in cls
                    or "unavailable" in cls
                )
                if disabled:
                    continue
                key = (day, cls)
                if key in seen:
                    continue
                seen.add(key)
                cells.append((day, el))
            except Exception:  # noqa: BLE001
                continue
        return cells

    def _goto_next_month(self) -> bool:
        """Advance the calendar by one month. Returns success."""
        for label in ("Next", "›", "»", ">", "Next Month"):
            try:
                loc = self.page.get_by_text(label, exact=False).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=3_000)
                    human_delay(1.0, 2.5)
                    return True
            except Exception:  # noqa: BLE001
                continue
        # aria-label based fallback.
        try:
            loc = self.page.locator(
                "[aria-label*='next' i], [title*='next' i]"
            ).first
            if loc.count() > 0 and loc.is_visible():
                loc.click(timeout=3_000)
                human_delay(1.0, 2.5)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def scan_dates(
        self,
        section: str,
        after: date | None = None,
        before: date | None = None,
        stop_after: date | None = None,
    ) -> list[date]:
        """Scan the calendar forward and collect available dates.

        Only dates satisfying: cfg.date_range AND > after AND < before
        (when given) are returned. Scanning stops once the calendar
        month is past `stop_after` (or the latest allowed date).
        """
        cfg = self.cfg
        found: set[date] = set()
        max_months = self.cfg.max_scan_months

        hard_stop = cfg.latest
        if stop_after and (hard_stop is None or stop_after < hard_stop):
            hard_stop = stop_after

        for _ in range(max_months):
            my = self._calendar_month_year()
            if my is None:
                log.warning("Could not read calendar month/year; stopping scan.")
                break
            year, month = my
            month_start = date(year, month, 1)
            if hard_stop and month_start > hard_stop:
                break

            for day, _el in self._day_cells():
                try:
                    d = date(year, month, day)
                except ValueError:
                    continue
                if d < date.today():
                    continue
                if not cfg.date_in_range(d):
                    continue
                if after and d <= after:
                    continue
                if before and d >= before:
                    continue
                found.add(d)

            if not self._goto_next_month():
                break

        result = sorted(found)
        log.info(
            "[%s] Calendar scan found %d candidate date(s): %s",
            section,
            len(result),
            ", ".join(str(d) for d in result[:10]) or "none",
        )
        return result

    # ---------------------------------------------------------------- booking

    def _pick_time_slot(self) -> bool:
        """Select the earliest available time slot on the page."""
        page = self.page
        # Radio inputs with time labels.
        radios = page.locator("input[type='radio']")
        times: list[tuple[int, Locator]] = []
        try:
            n = radios.count()
        except Exception:  # noqa: BLE001
            n = 0
        for i in range(n):
            radio = radios.nth(i)
            try:
                if not radio.is_visible():
                    continue
                label = ""
                rid = radio.get_attribute("id")
                if rid:
                    lab = page.locator(f"label[for='{rid}']")
                    if lab.count() > 0:
                        label = lab.first.inner_text(timeout=500)
                if not label:
                    label = radio.get_attribute("value") or ""
                mins = self._parse_time(label)
                if mins is not None:
                    times.append((mins, radio))
            except Exception:  # noqa: BLE001
                continue
        if times:
            times.sort(key=lambda t: t[0])
            try:
                times[0][1].click(timeout=3_000)
                return True
            except Exception:  # noqa: BLE001
                pass

        # Clickable list items with time text.
        for text in ("08:00", "8:00", "09:00", "9:00", "10:00", "07:00", "7:00"):
            try:
                loc = page.get_by_text(text, exact=False).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=3_000)
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    @staticmethod
    def _parse_time(text: str) -> int | None:
        m = re.search(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", text or "")
        if not m:
            return None
        hour, minute = int(m.group(1)), int(m.group(2))
        ampm = (m.group(3) or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        return hour * 60 + minute

    def _click_date(self, target: date) -> bool:
        """Click the calendar cell for `target` in the current month view."""
        for day, el in self._day_cells():
            if day == target.day:
                try:
                    el.click(timeout=3_000)
                    human_delay(1.0, 2.5)
                    return True
                except Exception:  # noqa: BLE001
                    continue
        return False

    def book_date(self, slot: Slot) -> bool:
        """Click a date, pick the earliest time, submit, verify confirmation."""
        cfg = self.cfg
        t0 = time.time()
        log.info(
            "Attempting to book [%s] %s at %s (dry_run=%s)",
            slot.section, slot.day, slot.consulate, cfg.dry_run,
        )
        if not self._click_date(slot.day):
            log.warning("Could not click date cell for %s", slot.day)
            return False

        hold = self.find_hold_notice()
        if hold:
            log.warning(
                "SLOT-HOLD notice shown by the portal (act fast): %s", hold
            )

        if not self._pick_time_slot():
            log.warning("No time slot could be selected for %s", slot.day)
            self.screenshot(f"no_timeslot_{slot.day}")
            return False

        if cfg.dry_run:
            log.info("DRY RUN: would have submitted booking for %s", slot.day)
            self.screenshot(f"dryrun_{slot.day}")
            slot.confirmed = True
            return True

        # Submit.
        submitted = False
        for label in ("Submit", "Confirm", "Book", "Save", "Continue"):
            try:
                loc = self.page.get_by_role("button", name=label, exact=False).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=5_000)
                    submitted = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not submitted and not self._click_text("Submit", "Confirm", "Book"):
            log.warning("Submit button not found for %s", slot.day)
            self.screenshot(f"no_submit_{slot.day}")
            return False

        human_delay(2.0, 4.0)
        text = self.body_text().lower()
        self._check_rate_limit(text)
        hold = self.find_hold_notice()
        if hold:
            log.warning("SLOT-HOLD notice still visible after submit: %s", hold)
        ok = any(h in text for h in CONFIRM_HINTS)
        slot.confirmed = ok
        self.screenshot(f"booking_result_{slot.day}")
        log.info(
            "Booking attempt for %s finished in %.1fs (confirmed=%s)",
            slot.day, time.time() - t0, ok,
        )
        if ok:
            log.info("Booking CONFIRMED for %s at %s", slot.day, slot.consulate)
        else:
            log.warning(
                "Submitted booking for %s but confirmation text not detected — "
                "check screenshots/booking_result_%s.png",
                slot.day, slot.day,
            )
        # Submit was clicked: treat as "slot consumed, outcome unknown".
        # The caller must verify on the portal, NOT retry.
        return True

    # ------------------------------------------------------------- high level

    def find_best_slot(
        self,
        section: str,
        after: date | None = None,
        before: date | None = None,
    ) -> Slot | None:
        """Try each configured consulate; return the earliest slot found."""
        best: Slot | None = None
        for consulate in self.cfg.consulates:
            if not self.select_consulate(consulate):
                continue
            dates = self.scan_dates(
                section, after=after, before=before,
                stop_after=best.day if best else None,
            )
            if dates:
                candidate = Slot(consulate=consulate, day=dates[0], section=section)
                if best is None or candidate.day < best.day:
                    best = candidate
        return best

    def book_best(
        self,
        section: str,
        after: date | None = None,
        before: date | None = None,
    ) -> Slot | None:
        """Find the best slot and book it. Returns the booked Slot or None."""
        slot = self.find_best_slot(section, after=after, before=before)
        if slot is None:
            return None
        # Re-select the winning consulate (scan may have moved away from it).
        self.select_consulate(slot.consulate)
        # Re-scan to the target month so the date cell is on screen.
        self._advance_to_month(slot.day)
        if self.book_date(slot):
            return slot
        return None

    def _advance_to_month(self, target: date) -> None:
        for _ in range(self.cfg.max_scan_months):
            my = self._calendar_month_year()
            if my is None:
                return
            year, month = my
            if (year, month) >= (target.year, target.month):
                return
            if not self._goto_next_month():
                return
