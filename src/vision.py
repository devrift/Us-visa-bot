"""Optional Gemini vision watcher for the Visa Slot Bot.

Screenshots of the portal are sent to Google's Gemini vision API (this is
opt-in and requires your own API key in .env as GEMINI_API_KEY).

The watcher only CLASSIFIES what it sees — it never clicks buttons and never
attempts to solve captchas. Detected problems are emailed to you.

Design notes:
- The module imports cleanly even if google-genai is not installed or no key
  is configured; call `available()` to check.
- Everything fails soft: any API/parse error becomes label=UNAVAILABLE.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .logger import get_logger

log = get_logger()

# Fixed label set so the rest of the bot can react deterministically.
LABELS = (
    "NORMAL",            # dashboard / ordinary appointment page, nothing wrong
    "LOGIN_NEEDED",      # session expired, login form shown
    "CAPTCHA_OR_BLOCK",  # captcha, rate-limit page, unusual-traffic block
    "HOLD_NOTICE",       # slot-hold / time-limit notice visible
    "SLOTS_OPEN",        # available dates appear to be shown
    "ERROR",             # error page / failure modal
    "UNUSUAL",           # anything else unexpected (layout change, weird modal…)
)

# Labels that should trigger an URGENT email to the user.
ALERT_LABELS = {
    "LOGIN_NEEDED",
    "CAPTCHA_OR_BLOCK",
    "HOLD_NOTICE",
    "SLOTS_OPEN",
    "ERROR",
    "UNUSUAL",
}

_PROMPT = """You are watching a screenshot of an Indian US-visa appointment
portal (ustraveldocs / usvisascheduling). Classify the page into exactly one
label from this list:

- NORMAL: ordinary dashboard or appointment page, nothing alarming
- LOGIN_NEEDED: login form / "please sign in" shown, session expired
- CAPTCHA_OR_BLOCK: captcha, "unusual traffic", rate-limit or blocked notice
- HOLD_NOTICE: slot is held for a limited time (~1 hour) pending confirmation
- SLOTS_OPEN: open/selectable appointment dates are visible
- ERROR: error page, failure modal, something went wrong
- UNUSUAL: anything else unexpected (layout changed, unknown modal, blank page)

Reply with ONLY a compact JSON object, no markdown:
{"label": "<ONE OF THE LABELS>", "summary": "<max 15 words describing what you see>"}
"""


class VisionWatcher:
    """Thin wrapper around Gemini vision. All methods fail soft."""

    def __init__(
        self,
        enabled: bool = True,
        model: str = "gemini-3.5-flash-lite",
        api_key: str | None = None,
    ) -> None:
        self.model = model or "gemini-3.5-flash-lite"
        self.api_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
        self.client = None
        if not enabled:
            log.info("Vision watcher disabled in config (vision.enabled=false).")
            return
        if not self.api_key:
            log.info(
                "Vision watcher inactive — GEMINI_API_KEY not set in .env. "
                "Get a free key at aistudio.google.com/apikey."
            )
            return
        try:
            from google import genai

            self.client = genai.Client(api_key=self.api_key)
            log.info("Vision watcher active (model: %s).", self.model)
        except Exception as exc:  # noqa: BLE001
            log.error("Could not initialise Gemini client: %s", exc)

    def available(self) -> bool:
        return self.client is not None

    # ------------------------------------------------------------------ API

    def ping(self) -> tuple[bool, str]:
        """Cheap liveness check used by the GUI 'Test Gemini key' button."""
        if not self.available():
            return False, "Gemini client not initialised (missing key or google-genai not installed)."
        try:
            resp = self.client.models.generate_content(
                model=self.model, contents="Reply with exactly the word: OK"
            )
            text = (getattr(resp, "text", "") or "").strip()
            return True, f"Gemini replied: {text[:80]}"
        except Exception as exc:  # noqa: BLE001
            return False, f"Gemini call failed: {exc}"

    def analyze_screenshot(self, path: str | Path, focus: str | None = None) -> dict:
        """Classify one screenshot. Returns {"label": ..., "summary": ...}."""
        if not self.available():
            return {"label": "UNAVAILABLE", "summary": "vision not initialised"}
        try:
            from google.genai import types

            image_bytes = Path(path).read_bytes()
            prompt = _PROMPT + (f"\nExtra context: {focus}\n" if focus else "")
            part = types.Part.from_bytes(data=image_bytes, mime_type="image/png")
            resp = self.client.models.generate_content(
                model=self.model, contents=[prompt, part]
            )
            raw = (getattr(resp, "text", "") or "").strip()
            return _parse_response(raw)
        except Exception as exc:  # noqa: BLE001
            log.error("Gemini analyze failed: %s", exc)
            return {"label": "UNAVAILABLE", "summary": str(exc)[:120]}


def _parse_response(raw: str) -> dict:
    """Extract {label, summary} from the model output, tolerating markdown fences."""
    text = raw.strip()
    fence = re.search(r"\{.*\}", text, re.DOTALL)
    if fence:
        text = fence.group(0)
    try:
        data = json.loads(text)
        label = str(data.get("label", "UNUSUAL")).strip().upper()
        summary = str(data.get("summary", "")).strip()[:200]
        if label not in LABELS:
            summary = f"{summary} (unrecognised label {label!r})".strip()
            label = "UNUSUAL"
        return {"label": label, "summary": summary}
    except json.JSONDecodeError:
        upper = raw.upper()
        for label in LABELS:
            if label in upper:
                return {"label": label, "summary": raw[:150]}
        return {"label": "UNUSUAL", "summary": raw[:150] or "unparseable reply"}
