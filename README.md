# US Visa Slot Bot (India)

Autonomous bot for the **ustraveldocs.com / usvisascheduling.com India** portal that
checks for open visa appointment slots on a fixed schedule and books them for you.

- Checks every hour at **:26 and :30** (configurable)
- **Manual login only** — you log in once yourself (including captcha); the bot never
  touches your password
- Works across **all 5 India consulates** (New Delhi, Mumbai, Chennai, Hyderabad,
  Kolkata) — it books the **earliest** date found at any of them
- Configurable **date range** — only books within your acceptable window
- Handles **both appointments**: OFC / biometrics first, then the consular interview
- Emails you when a slot is booked or something fails
- Respects the **single free reschedule** rule: will only move an existing appointment
  once, and only to an *earlier* date

> ⚠️ **Read this first**
> - **1-hour slot hold.** When a slot is picked on the portal, it is held only for
>   about an hour. If the pick is never confirmed, the portal releases it —
>   **and the fingerprint (OFC) appointment with it**. This bot books in one fast
>   pass (seconds), and detects the portal's hold warnings in the log; if the run
>   ever fails *mid-booking* it sends you an **URGENT email** telling you to open the
>   browser immediately and confirm/cancel manually before the hold expires.
> - **Slots drop at random times** (bulk releases + people cancelling) — there is no
>   fixed time to watch. 2 checks/hour is thin coverage. Prefer 4–6 checks/hour
>   with a small random jitter (GUI presets built in). More checks = faster find,
>   but slightly higher chance the portal flags the account.
> - Since Jan 2025, a US Mission India appointment can be rescheduled **once** per MRV
>   fee for free. A second change costs a new fee. The bot enforces this: it uses your
>   one free reschedule at most once, only for a strictly earlier date.
> - Booking an appointment you don't attend forfeits your fee. Make sure the date range
>   you configure is realistic for you.
> - Rapid automated traffic can get an account temporarily suspended on the portal.
>   Human-like pacing (default 2/hour + no jitter is robotic — add jitter) is gentle,
>   but use at your own risk.
> - This is not legal/immigration advice. The portal's Terms of Service may restrict
>   automation; you are responsible for how you use this.

## The easiest way: the GUI

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python gui.py                      # Windows: double-click run_gui.bat
```

No tkinter codes to learn — two tabs:

- **Settings** — pick consulates (checkboxes), set the date range (with `+3m/+6m/+9m`
  quick buttons), choose a check-time preset (**2×/4×/6× per hour** or custom minutes)
  plus optional random jitter, toggle dry-run / OFC / reschedule / keep-watching,
  set email + Gmail App Password (stored in `.env`, never in git), then
  **Save settings** or **Validate config**.
- **Run & Logs** — START BOT (a browser window opens for your manual login),
  STOP, "Check once now", self-test, live output, open the logs/screenshots folders.

Everything the GUI edits lives in `config.yaml` — the file below still works for
anyone who prefers it.

## How it works

```
you launch bot.py
      ↓
a real Chrome window opens on ustraveldocs
      ↓
YOU log in manually (username, password, captcha)  ← the only manual step
      ↓
bot takes over: checks at :26 and :30 every hour
      ↓
   OFC slot found?  → book it → email you
   Interview slot found? → book it → email you → keep watching for an earlier date
      ↓
done (or stopped with Ctrl+C)
```

## Setup

### 1. Install Python 3.10+

Windows: install from python.org (tick "Add Python to PATH").
macOS: `brew install python`. Linux: already there.

### 2. Install the bot

```bash
git clone <this repo>
cd Us-visa-bot
python3 -m venv .venv
# Windows:  .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure `config.yaml`

| Key | What it does | Default |
|---|---|---|
| `consulates` | Posts to check, in any order. Bot picks the earliest date across all of them. | all 5 |
| `date_range.earliest` / `.latest` | Only book within this window (`any` = open). Formats: `YYYY-MM-DD`, or relative `+90d` / `+6m` / `+1y` (computed from today at runtime). The bot always books the **earliest** slot inside the window and refuses anything newer than `latest`. | `any` |
| `booking.max_scan_months` | How far ahead the calendar scan looks for slots. | `24` |
| `schedule.check_minutes` | Minutes past each hour to check. | `[26, 30]` |
| `schedule.jitter_seconds` | Adds a random 0..N second delay to each check so the bot doesn't poll at the same exact second every hour. | `0` |
| `booking.dry_run` | `true` = never clicks Book, only reports what it found. Great for a first run. | `false` |
| `booking.allow_reschedule` | Move an existing appointment to an earlier date (uses your 1 free reschedule). | `true` |
| `booking.book_ofc` | Also book the biometrics appointment. | `true` |
| `booking.ofc_days_before_interview` | Minimum days between OFC and interview. | `1` |
| `booking.keep_monitoring_after_booking` | Keep watching for an earlier slot after booking. | `true` |
| `session.headless` | `false` keeps the window visible so you can handle captcha. | `false` |
| `site.base_url` / `login_url` | Change to `https://www.usvisascheduling.com` if your account lives on the newer portal. | ustraveldocs.com/in |

### 4. Email notifications (optional but recommended)

For Gmail: use an **App Password** (Google Account → Security → 2-Step Verification →
App passwords), not your real password.

```bash
cp .env.example .env
# edit .env: EMAIL_SENDER, EMAIL_RECIPIENT, EMAIL_PASSWORD
```

### 5. Run

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python bot.py                      # full run
```

1. A Chrome window opens at the login page.
2. **Log in yourself** (captcha included).
3. The bot detects login, runs a check, then idles until each :26/:30.
4. Leave it running. You'll get an email when a slot is booked.
5. `Ctrl+C` to stop anytime.

**Testing without booking:** set `dry_run: true` in `config.yaml`, or run
`python bot.py --check-only` to do one check and exit, or
`python bot.py --self-test` to verify config + see the next check times.

## Prerequisites on your ustraveldocs account

- Completed **DS-160** and a **paid MRV fee receipt** (scheduling is impossible without it)
- An existing profile with your details filled in
- Ideally hold *some* appointment already (even a far-future one) so the bot can use
  your one reschedule to pull it forward — many applicants book the earliest available
  slot immediately after fee payment, then let the bot hunt for earlier dates.

## What the bot does NOT do

- ❌ Log in for you (login is always manual, by design)
- ❌ Fill or submit DS-160
- ❌ Pay the MRV fee
- ❌ Expedite requests

## Project layout

```
bot.py               entry point: login → check loop → booking decisions
gui.py               GUI control panel (settings + start/stop + live logs)
run_gui.bat          Windows double-click launcher for the GUI
config.yaml          your settings (consulates, dates, times, email)
.env                 secrets (email password) — never commit this
src/
  browser.py         Chromium via Playwright, persistent profile (./profile)
  config.py          load/validate config.yaml + .env overrides
  scheduler.py       next :26/:30 check time math
  settings_io.py     GUI/test-shared: config + .env read/write (pure, no tkinter)
  ustraveldocs.py    login detection, navigation, calendar scan, booking, 1h-hold detection
  notifier.py        SMTP email alerts
  logger.py          console + logs/bot.log
tests/test_core.py   unit tests for scheduler/config/parsing/settings/env
```

## Troubleshooting

**"Config error"** → fix the key it names in `config.yaml`, then `python bot.py --self-test`.

**Login not detected** → the bot looks for dashboard markers (e.g. "Logout"). After you
log in, make sure you're on the dashboard page, not stuck on a captcha screen.

**"Could not reach the appointment scheduling page"** → the portal layout changed or
differs for your account. Check `screenshots/not_on_schedule_page.png` (the bot saves
a screenshot + HTML there) and open an issue with it.

**"Portal appears to be rate-limiting"** → the bot backs off 20 minutes and emails you.
Don't manually hammer the page during that window.

**Selectors missed / booking didn't complete** → check `screenshots/booking_result_*.png`.
The portal is a JS app and its markup changes; the bot's selectors may need updating —
attach the screenshot/HTML when reporting.

**Session expired** → the bot emails you; just log in again in the open window. The
rest of the flow resumes automatically.

## Tests

```bash
.venv/bin/python tests/test_core.py
```

## Disclaimer

Personal automation tool provided as-is. The US government portals are not designed
for automation and may change or suspend accounts that automate them. Use at your own
risk; respect the portal's rules and your country's laws.
