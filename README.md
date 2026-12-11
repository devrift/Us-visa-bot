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

## Gemini vision watcher (optional) — the bot looks at the screen

Add your Gemini API key and the bot screenshots the portal and classifies what's on
screen — on every check, plus an optional **heartbeat** every N minutes while idling —
so you get an email the moment the page shows something unexpected:

| Sees on screen | What happens |
|---|---|
| captcha / "unusual traffic" / rate-limit | 📧 urgent email — **you** must solve it; the bot never solves captchas |
| expired session / login form | 📧 email — open the window and log in again |
| error modal / failure page | 📧 email with a description |
| slot-hold / 1-hour time-limit notice | 📧 email — act before the hold expires |
| appointment dates appear open | 📧 email — "slots may be OPEN right now" (the bot still books at its next check) |
| anything else unexpected | 📧 email, marked UNUSUAL |

**Setup**
1. Get a free key at https://aistudio.google.com/apikey
2. Either paste it in the GUI (Settings → Vision watcher → Test Gemini key) or add to
   `.env`: `GEMINI_API_KEY=...`
3. Configure model / heartbeat in `config.yaml`:
   ```yaml
   vision:
     enabled: true
     model: "gemini-3.5-flash-lite"
     heartbeat_minutes: 10   # 0 = only analyze during checks
   ```

Default model: `gemini-3.5-flash-lite` ($0.30/$2.50 per 1M tokens, free tier) —
plenty for "what is on this screen?" Choose `gemini-4-hydrogen` for a smarter
(and still free-tier) classifier.

**Honest limits**
- It **detects and emails** — it does not click, cannot defeat anti-bot systems, and
  **will not solve captchas** (they exist to stop bots). The low check frequency +
  human-like pacing remain your real cover.
- Screenshots are sent to **Google's API** and contain personal portal data. If you're
  not comfortable with that, leave it disabled — the bot works fine without it.
- Cost is trivial: a few screenshots per hour, usually inside Gemini's free tier.
- If the key is missing/invalid the watcher just stays inactive; nothing else changes.
- Mid-booking failures automatically attach Gemini's description of the screen to the
  URGENT 1-hour-hold email (`vision.analyze_on_failure`).

## Gemini Computer-Use agent (advanced, off by default)

Default model: **`gemini-4-hydrogen`** — the best available blend of frontier IQ and
token efficiency ($1.50/$7.50 per 1M tokens, free tier). Computer-Use-capable
alternatives: `gemini-3.8-flash` ($0.75/$3.75, free tier), `gemini-3.5-flash-lite`
($0.30/$2.50, free tier, max efficiency), `gemini-3-flash-preview` ($0.50/$3.00,
free tier), or `gemini-4-argon` ($2/$10, paid, frontier) for genuinely hard pages.

What you asked — Gemini looks at the screen **and acts on it** — is possible, and it's
built in as a bounded fallback. This is the Computer-Use pattern:

```
screenshot → Gemini decides → mouse/keyboard action → screenshot → repeat…
```

**When it runs** (both optional, both off unless you enable it):
1. `agent.enabled: true` in `config.yaml` / GUI → it's used **only as a fallback**
   when the normal deterministic flow gets *stuck* (e.g. portal shows an unknown
   page/modal it doesn't recognize). The regular bot stays the default path.
2. `python bot.py --agent-run` → one explicit booking attempt driven entirely by
   the agent, then exits. For demos and testing.

**Safety rails (not removable, by design):** allowlisted actions only; navigation
locked to your portal domain; key combos limited to safe keys (no Ctrl+W / Alt+F4);
0–1000 coordinates clipped into the viewport; **captcha/block page → immediate abort
+ email** (it never solves captchas and never knows your password); any
`require_confirmation` safety decision from Gemini → abort + email, never auto-approved;
3 identical actions in a row → abort; hard `max_steps` (default 25) and `max_seconds`
(default 240) budgets; step-by-step screenshots saved under `screenshots/agent_*/`;
full result emailed either way; dry_run disables it entirely.

**Honest limits:**
- It's slower and **far more token-hungry** than the watching/clicking bot — one full
  booking attempt can be ~25 API round-trips. Think of it as a power tool, not the default.
- Uses the **Interactions API** with the Gemini 4 / 3.x action set (click, type,
  press_key, hotkey, scroll, navigate, …). The old `gemini-2.5-computer-use-preview`
  action set is NOT wired up; the configured model must support Computer Use.
- **Success isn't guaranteed** — the portal may still move the goalposts, and Google
  itself recommends close supervision for this class of tool. Verify any booking the
  agent reports on the portal.
- Whatever the agent does in your logged-in session is on your account — the rails
  exist precisely because “do whatever” is the wrong mode for a visa booking.

**Enable:** GUI → Settings → "Computer-Use agent" (off by default), or
```yaml
agent:
  enabled: true
  model: "gemini-4-hydrogen"
  max_steps: 25
  max_seconds: 240
```
Uses the same `GEMINI_API_KEY` as the vision watcher.

## WhatsApp alerts (optional)

Every alert the bot emails (slot booked, hold expiring, captcha/session problem,
error, Gemini agent done/stopped) is **mirrored to WhatsApp**. Pick one provider:

| Provider | Cost | Setup |
|---|---|---|
| **callmebot** | Free (personal use) | Add the CallMeBot number to your contacts → send it `I allow callmebot to send me messages` → it replies with your apikey → put it in `.env` / GUI. NOTE: the free bot is often at capacity; retry later. |
| **twilio** | Twilio account; Sandbox is free with a join code | Enable WhatsApp Sandbox → join code from your phone → set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM` in `.env`. |
| **meta** | Official WhatsApp Cloud API; free test tier | developers.facebook.com → create app → add WhatsApp product → get token + phone number id → `WHATSAPP_META_TOKEN`, `WHATSAPP_META_PHONE_NUMBER_ID` in `.env`. |
| **webhook** | Whatever hosts the endpoint | POSTS `{"text": "..."}` to your URL — great for IFTTT/Make/n8n bridging into anything else. `WHATSAPP_WEBHOOK_URL` in `.env`. |

Enable it in the GUI (Settings → WhatsApp → fill your provider row →
**Send test WhatsApp / Send test Telegram**) or in `config.yaml`:
```yaml
whatsapp:
  enabled: true
  provider: "callmebot"   # callmebot | twilio | meta | webhook
  phone: "+9198XXXXXXXX"  # your WhatsApp number with country code
```
Secrets stay in `.env` — never in `config.yaml` or git.

## Telegram alerts — 100% FREE, official, unlimited (recommended)

If your goal is *total free messages*, this is the answer. The official
Telegram Bot API is free with no message cap, and takes ~2 minutes:

1. In Telegram, message **@BotFather** → `/newbot` → pick a name →
   it replies with a **TOKEN** like `123456789:AAE...`
2. Send **any message** to your new bot (this opens the chat).
3. Put the token in `.env` as `TELEGRAM_BOT_TOKEN=...`
4. Get your numeric chat id — either run
   `python bot.py --get-chat-id`
   or use the GUI's **Find my chat ID** button, then paste it into
   `telegram.chat_id` in `config.yaml` (or the GUI's Chat ID field).
5. Enable it in `config.yaml` / GUI, press **Send test Telegram** — done.

```yaml
telegram:
  enabled: true
  chat_id: "123456789"
```

Why this beats the free WhatsApp options:

| Channel | Cost | Reliability |
|---|---|---|
| **CallMeBot** (WhatsApp) | ₹0 | Unofficial; free bot often at capacity |
| **Twilio Sandbox** (WhatsApp) | ~100 free trial msgs | Sessions expire every 3 days → useless unattended |
| **Meta Cloud API** (WhatsApp) | ₹0.115/utility msg in India (~₹3/mo for bot alerts) | Official, but needs business verification + template approval |
| **Telegram bot** | **₹0 forever** | Official API, no caps, 1 send per alert, works unattended |

Telegram is not a WhatsApp substitute for family groups, but for *bot → your
phone* alerts it is the best free option that exists. WhatsApp and Telegram
are independent channels — enable either or both; email also stays on unless
you turn it off.

## Booking modes — new booking vs. moving an existing one

`booking.mode` in `config.yaml` (or the **Booking mode** dropdown in the GUI)
controls what the bot is allowed to touch:

| mode | New bookings | Move existing appointment earlier | Use case |
|---|---|---|---|
| `auto` (default) | ✅ (interview first, then OFC) | ✅ once, only if strictly earlier (honors `allow_reschedule`) | "I'm not booked yet — get me anything, then pull it forward." |
| `fresh` | ✅ only | ❌ never touches your appointment | "Leave my existing appointment alone; book me a new one." |
| `earlier` | ❌ never | ✅ always (one free reschedule, strictly earlier only) | "I'm already booked — just grab me an earlier date." |

Notes:

- Whatever you pick, the bot books the **interview FIRST** and only then the
  OFC/fingerprint appointment (it can't be tied to an interview otherwise —
  and ustraveldocs holds/releases the two together, so an orphaned OFC is
  worse than none).
- The one **free reschedule is tracked in `.visa-bot-state.json`** next to
  `config.yaml`, so restarting the bot can't make it spend your free move
  twice. Never delete that file unless you're sure no reschedule happened.
- The second reschedule costs a new MRV fee — the bot will never use it.

## "What if I can't get an interview date?"

Exact, boring-on-purpose behavior:

1. **It keeps checking** at every `:26`/`:30` (or whatever you set) — slots
   open and vanish constantly; "no date right now" just means "not this hour".
2. **It does NOT book a standalone OFC** while no interview exists (an OFC
   without an interview is a dead appointment that also consumes a biometrics
   slot you might need).
3. **You hear about it at most once every 24h** (`booking.no_interview_alert_hours`;
   set to `0` for silence) — plus the instant email/WhatsApp alert the moment
   something IS booked, and an URGENT alert if mid-booking action is needed.
4. **If OFC gets booked but the interview still can't be found**, the OFC
   stays booked (it's tied to your application) and the bot keeps hunting the
   interview — you get the same 24h-cadence note, and an instant alert when
   it lands.
5. **If the page never shows a confirmation after Submit**, the bot STOPS and
   asks you to verify manually — it will never retry and risk double-booking.
6. If slots exist but outside your `date_range`, the bot won't grab them —
   widen `date_range` (e.g. `latest: "+12m"`) if you'd rather take a far-out
   date than wait forever.

## Keeping the session alive & not looking like a bot

ustraveldocs signs you out after a period of inactivity, and aggressive
polling can get an account soft-blocked. What the bot does about it:

- **Keep-alive visits** (`session.keepalive_minutes`, default 25): between
  checks, the bot opens your dashboard like a person — random mouse moves,
  small scrolls, **no clicks** — every `interval × 0.5–1.5` minutes
  (25 → roughly every 12–37 minutes). Skipped automatically during a
  rate-limit backoff. Set to `0` to disable.
- **Randomized schedule**: `jitter_seconds` adds 0–N seconds of random drift
  to every check; pick 4–6 checks/hour + 60–90s jitter instead of 2 sharp
  ones for the least robotic pattern.
- **Human-like pacing**: 1.5–4s random pauses between page actions, random
  month-step delays while scanning calendars.
- **Real headed Chrome** with your real profile — not headless, not a
  fresh profile, not stealth patches pretending to be something else.
- **Backs off** 20 minutes when the portal rate-limits, instead of pushing
  harder.
- **Never** solves captchas, never retries aggressively, never runs parallel
  sessions, never auto-approves confirmation prompts on the Computer-Use
  agent path.

What the bot can't do: ustraveldocs can always change its detection, and no
automation is invisible forever. If you ever see a block/captcha message,
close the bot, solve it manually in the browser, and everything resumes.

## How do I know it works? (testing & rollout)

Nobody can fake a real slot booking on demand — the honest way to verify this bot is a
staged rollout on your PC:

1. **Unit tests** — `python tests/test_core.py` (29 checks: scheduling math, config
   validation, calendar date parsing, settings/.env roundtrip, both Gemini guardrails,
   WhatsApp dispatch). Pass/fail tells you the code is sound. ✅ already green.
2. **`python bot.py --self-test`** — config loads, check times computed, Gemini key
   detected, WhatsApp/agent settings shown. No network calls.
3. **`python bot.py --check-only`** — log in, one real check against the live portal,
   then exit. You SEE whether navigation + calendar scan works on the real site, and
   what the bot found.
4. **Dry run** — set `dry_run: true` (GUI checkbox): the bot does everything except
   clicking *Submit* — you get the full flow (login → navigate → scan calendar → decide)
   with zero risk of booking the wrong thing. Watch logs + `screenshots/`.
5. **Test notifications** — "Send test email" / "Send test WhatsApp" / "Send test Telegram" / "Test Gemini key"
   buttons in the GUI.
6. **Live run** — flip dry_run off. Leave it on the `:26/:30` schedule; verification =
   the confirmation screenshot (`screenshots/booking_result_*.png`) + the alert email /
   WhatsApp + the appointment simply being shown on the portal dashboard.
7. **First booking** — treat the first real booking as a supervised test: watch the
   window, verify the date/consulate on the portal immediately after, keep the
   confirmation screenshot.

What "works" means here: the bot reliably *detects and books* a slot when one exists,
and *tells you* otherwise. The uncontrollable part is slot supply — no bot can
guarantee interview inventory appears for your consulate.

## "Does it look at my whole screen?" — No, only the browser page

Every screenshot the bot takes (vision watcher, heartbeat, agent, failure artifacts) is
a **page-viewport capture of the single tab the bot controls** via Playwright. It never
sees your desktop, other tabs, other windows, your taskbar, downloads or notifications.
The Gemini agent likewise clicks only inside that one page, and navigation is locked to
your portal domain. Your password is never typed by the bot — you log in manually.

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
   Interview slot found? → book it (FIRST) → email/WhatsApp you
   OFC slot found?      → book it → email/WhatsApp you
   Already booked?      → watch for an earlier date (one free reschedule)
      ↓
done (or stopped with Ctrl+C)
```

## Setup

### 1. Install Python 3.10+

Windows: install from python.org (tick "Add Python to PATH").
macOS: `brew install python`. Linux: already there.

### 2. Install the bot

One-shot (recommended):

```bash
# Windows:  setup.bat          (double-click or run it in a terminal)
# Linux/macOS:  ./setup.sh
```

Or manually:

```bash
git clone <this repo>
cd Us-visa-bot
python3 -m venv .venv
# Windows:  .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

After any fresh download, run the built-in doctor — it prints exactly what's
missing and the command that fixes it:

```bash
python check_setup.py
```

### 3. Configure `config.yaml`

| Key | What it does | Default |
|---|---|---|
| `consulates` | Posts to check, in any order. Bot picks the earliest date across all of them. | all 5 |
| `date_range.earliest` / `.latest` | Only book within this window (`any` = open). Formats: `YYYY-MM-DD`, or relative `+90d` / `+6m` / `+1y` (computed from today at runtime). The bot always books the **earliest** slot inside the window and refuses anything newer than `latest`. | `any` |
| `booking.max_scan_months` | How far ahead the calendar scan looks for slots. | `24` |
| `schedule.check_minutes` | Minutes past each hour to check. | `[26, 30]` |
| `schedule.jitter_seconds` | Adds a random 0..N second delay to each check so the bot doesn't poll at the same exact second every hour. | `0` |
| `vision.enabled` | Gemini screen watching (needs `GEMINI_API_KEY` in .env). | `true` |
| `vision.heartbeat_minutes` | Idle-time screen checks (screenshot + classify every N minutes). `0` = during checks only. | `10` |
| `vision.analyze_on_failure` | Attach Gemini's description to the urgent mid-booking-failure email. | `true` |
| `booking.dry_run` | `true` = never clicks Book, only reports what it found. Great for a first run. | `false` |
| `booking.mode` | `auto` = book missing + one earlier move · `fresh` = new bookings only · `earlier` = earlier move only. | `auto` |
| `booking.allow_reschedule` | In `auto` mode, move an existing appointment to an earlier date (uses your 1 free reschedule, once per machine — see `.visa-bot-state.json`). | `true` |
| `booking.no_interview_alert_hours` | While no interview date exists, alert at most this often (hours). `0` = never. | `24` |
| `booking.book_ofc` | Also book the biometrics appointment (only after the interview is secured). | `true` |
| `booking.ofc_days_before_interview` | Minimum days between OFC and interview. | `1` |
| `booking.keep_monitoring_after_booking` | Keep watching for an earlier slot after booking. | `true` |
| `session.headless` | `false` keeps the window visible so you can handle captcha. | `false` |
| `session.keepalive_minutes` | Visit the dashboard like a person every N minutes (×0.5–1.5 jitter) so the session never expires; skipped during rate-limit backoffs. `0` = off. | `25` |
| `telegram.enabled` / `telegram.chat_id` | Free unlimited Telegram alerts (see the Telegram section). Token lives in `.env` (`TELEGRAM_BOT_TOKEN`). | `false` / `""` |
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

## "I downloaded it from GitHub and it doesn't work"

Run this and read the output — it checks Python, dependencies, Chromium,
config.yaml, .env and writable folders:

```bash
python check_setup.py
```

The three classic causes (99% of "it doesn't work"):

1. **Dependencies were never installed** — you get `ModuleNotFoundError`.
   Fix: run `setup.bat` / `./setup.sh`, or `pip install -r requirements.txt`
   inside the venv.
2. **Chromium was never downloaded** — the bot starts then dies with
   *"Executable doesn't exist"*. Fix: `playwright install chromium`
   (Linux: also `playwright install-deps chromium`).
3. **No `.env`** — the bot RUNS but email/WhatsApp/Telegram/Gemini stay off
   (it logs the reason at startup). Fix: `cp .env.example .env` and fill it in.

GUI-specific: Ubuntu/Debian need `sudo apt install python3-tk` for the window
to open; Windows needs the python.org installer with "Add Python to PATH".
`bot.py --self-test` validates your config; `check_setup.py` validates
everything else. Both work without opening the browser.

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
setup.bat / setup.sh one-shot installer (venv + deps + Chromium + doctor)
check_setup.py       fresh-download doctor — run it when anything breaks
config.yaml          your settings (consulates, dates, times, email)
.env                 secrets (email password) — never commit this
src/
  browser.py         Chromium via Playwright, persistent profile (./profile)
  config.py          load/validate config.yaml + .env overrides
  scheduler.py       next :26/:30 check time math
  settings_io.py     GUI/test-shared: config + .env read/write (pure, no tkinter)
  whatsapp.py        WhatsApp mirror of alerts (callmebot / twilio / meta / webhook)
  telegram.py        Telegram alerts — 100% free, official, unlimited
  vision.py          optional Gemini vision watcher (classify screen → alert)
  agent.py           optional bounded Gemini Computer-Use agent (screen → action loop)
  ustraveldocs.py    login detection, navigation, calendar scan, booking, 1h-hold detection
  notifier.py        email + WhatsApp + Telegram fan-out (any one success is enough)
  logger.py          console + logs/bot.log
tests/test_core.py   unit tests for scheduler/config/parsing/settings/env
```

## Troubleshooting

**Nothing works at all / `ModuleNotFoundError`** → you skipped Setup step 2
(or `playwright install chromium`). Run `python check_setup.py` — it prints the
exact missing piece. Or just run `setup.bat` / `./setup.sh`.

**Browser starts then immediately dies** ("Executable doesn't exist") →
`playwright install chromium` inside the venv. Linux: also
`playwright install-deps chromium` (needs sudo).

**Bot runs but no alerts arrive** → `.env` is missing/incomplete — the startup
log says which channel is off and why. Fill in `.env`, then use the GUI's
"Send test email / WhatsApp / Telegram" buttons to confirm before the real run.

**GUI window doesn't open (Linux)** → `sudo apt install python3-tk`, then
`python gui.py`.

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
