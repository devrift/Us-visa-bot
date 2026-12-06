"""Bounded Gemini Computer-Use agent — a fallback when the deterministic
bot gets stuck on an unexpected page state.

NOT how the bot books appointments by default. The normal DOM-driven flow in
ustraveldocs.py stays the primary path; this agent exists for the moments
where that flow doesn't know what to do (portal redesign, new modal, weird
intermediate page). It is OFF unless `agent.enabled: true` in config.yaml.

Hard guardrails (not configurable, by design):
- Coordinates are 0–1000 normalized → scaled to the viewport and CLIPPED inside it
- `navigate` allowed only to the configured portal domain
- `key_combination` limited to safe keys (Enter/Escape/Tab/arrows/…); F4/W/letters blocked
- Actions limited to an allowlist; `search` and `drag_and_drop` are excluded
- Captcha / "unusual traffic" page detected → abort immediately, email you
- Any `require_confirmation` / blocked safety decision → abort, email you (never auto-approved)
- Identical action 3x in a row → abort (loop detection)
- max_steps and max_seconds budgets
- dry_run in config → agent does not run
- The agent never knows your password; captchas are for humans only
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .logger import get_logger

log = get_logger()

AGENT_MODEL_DEFAULT = "gemini-2.5-computer-use-preview-10-2025"
ALLOWED_ACTIONS = {
    "click_at", "hover_at", "type_text_at", "scroll_document", "scroll_at",
    "wait_5_seconds", "key_combination", "go_back", "go_forward", "navigate",
}
EXCLUDED_PREDEFINED = ["search", "drag_and_drop"]

SAFE_SINGLE_KEYS = {
    "enter", "escape", "tab", "backspace", "delete",
    "arrowup", "arrowdown", "arrowleft", "arrowright",
    "pageup", "pagedown", "home", "end", "space",
}
ALLOWED_MODIFIERS = {"ctrl", "control", "shift", "alt", "meta"}

CAPTCHA_MARKERS = (
    "captcha", "recaptcha", "hcaptcha", "unusual traffic", "unusual activity",
    "are you a robot", "are you human", "verify you are human",
    "verify you're human", "i'm not a robot", "not a robot",
)

BOOK_INTERVIEW_GOAL = """You are operating the user's own, logged-in ustraveldocs.com India
visa appointment browser session.

GOAL: On the appointment scheduling page, find the EARLIEST available consular
interview date (NOT the OFC/biometrics step unless no alternative exists)
within {date_range} at one of these posts (try them in this order if the first
has nothing): {consulates}.

RULES:
- Book the EARLIEST date you can find. Prefer dates in the configured range.
- If you cannot find any slot, stop and report — do NOT book an unacceptable date.
- Do NOT create/modify the user's DS-160 or profile data.
- Do NOT touch payment sections, profile settings, or address/delivery fields.
- NEVER solve captchas — stop and report if one appears.
- When the booking is confirmed (confirmation text/page visible), stop and report.
"""


@dataclass
class AgentResult:
    success: bool
    steps: int
    reason: str
    summary: str
    screenshots_dir: str = ""


class AgentGuardError(Exception):
    pass


class AgentGuard:
    """Pure, side-effect-free guardrails (unit-tested without any API)."""

    def __init__(self, viewport_w: int, viewport_h: int, allowed_domains: list[str]):
        self.w = int(viewport_w)
        self.h = int(viewport_h)
        self.allowed_domains = [d.lower().lstrip(".") for d in allowed_domains]
        self.history: list[str] = []

    # --- coordinates --------------------------------------------------------
    def scale(self, x, y) -> tuple[int, int]:
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError):
            raise AgentGuardError(f"non-numeric coordinates: {x!r}, {y!r}") from None
        px = int(fx / 1000 * self.w)
        py = int(fy / 1000 * self.h)
        return (min(max(px, 0), self.w - 1), min(max(py, 0), self.h - 1))

    # --- domain allowlist ---------------------------------------------------
    def check_navigate(self, url: str) -> bool:
        host = (urlparse(str(url)).hostname or "").lower()
        if not host:
            return False
        return any(
            host == d or host.endswith("." + d) for d in self.allowed_domains
        )

    # --- keys ---------------------------------------------------------------
    def check_key_combination(self, keys) -> bool:
        if isinstance(keys, str):
            tokens = re.split(r"[+\s]+", keys.strip().lower())
        elif isinstance(keys, (list, tuple)):
            tokens = [str(k).strip().lower() for k in keys]
        else:
            return False
        tokens = [t for t in tokens if t]
        if not tokens:
            return False
        base = tokens[-1]
        modifiers = tokens[:-1]
        if base not in SAFE_SINGLE_KEYS:
            return False
        return all(m in ALLOWED_MODIFIERS for m in modifiers) and len(modifiers) <= 2

    # --- loop detection ------------------------------------------------------
    def record(self, fingerprint: str, limit: int = 3) -> bool:
        """Record an action fingerprint. Returns False when the agent is looping."""
        self.history.append(fingerprint)
        if len(self.history) >= limit:
            tail = self.history[-limit:]
            if all(h == tail[0] for h in tail):
                return False
        return True

    # --- page-level abort ----------------------------------------------------
    def abort_reason_for_page(self, body_text: str) -> str | None:
        t = (body_text or "").lower()
        for marker in CAPTCHA_MARKERS:
            if marker in t:
                return (
                    f"captcha/block page detected ({marker!r}) — "
                    "a human must take over; the agent will not touch it"
                )
        return None


def action_fingerprint(name: str, args: dict) -> str:
    args = args or {}
    if name in ("click_at", "hover_at", "scroll_at"):
        return f"{name}:{int(float(args.get('x', 0)) // 25)}:{int(float(args.get('y', 0)) // 25)}"
    safe_args = {k: v for k, v in args.items() if k not in ("intent",)}
    return f"{name}:{json.dumps(safe_args, sort_keys=True, default=str)[:120]}"


def safety_decision(part) -> str | None:
    """Extract a safety decision from a function_call part, if present."""
    fc = getattr(part, "function_call", None)
    if fc is None:
        return None
    args = getattr(fc, "args", None) or {}
    decision = None
    if isinstance(args, dict):
        sd = args.get("safety_decision")
        if isinstance(sd, dict):
            decision = sd.get("decision")
    if decision is None:
        sd = getattr(fc, "safety_decision", None)
        decision = getattr(sd, "decision", sd)
    return str(decision).lower() if decision else None


def domains_from_base_url(base_url: str) -> list[str]:
    host = (urlparse(base_url).hostname or "").lower()
    domains = [host] if host else ["ustraveldocs.com"]
    if host.endswith("usvisascheduling.com") or host == "usvisascheduling.com":
        domains = ["usvisascheduling.com"]
    return domains


class GeminiPilot:
    """Runs the Computer-Use loop against the live browser page."""

    def __init__(self, cfg, page, notifier=None):
        self.cfg = cfg
        self.page = page
        self.notifier = notifier
        self.model = getattr(cfg, "agent_model", AGENT_MODEL_DEFAULT) or AGENT_MODEL_DEFAULT
        self.client = None
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            log.warning("Agent: GEMINI_API_KEY not set — agent unavailable.")
            return
        try:
            from google import genai

            self.client = genai.Client(api_key=key)
        except Exception as exc:  # noqa: BLE001
            log.error("Agent: could not init Gemini client: %s", exc)

    def available(self) -> bool:
        return self.client is not None

    # ------------------------------------------------------------------ run

    def run(self, goal: str) -> AgentResult:
        cfg = self.cfg
        if cfg.dry_run:
            return AgentResult(False, 0, "dry_run", "agent disabled in dry-run mode")
        if not self.available():
            return AgentResult(False, 0, "error:no-key", "GEMINI_API_KEY not set")

        max_steps = max(1, int(getattr(cfg, "agent_max_steps", 25)))
        max_seconds = max(30, int(getattr(cfg, "agent_max_seconds", 240)))
        viewport = self.page.viewport_size or {"width": 1366, "height": 850}
        guard = AgentGuard(
            viewport["width"], viewport["height"],
            domains_from_base_url(cfg.base_url),
        )
        shots_dir = Path("screenshots") / f"agent_{datetime.now():%Y%m%d_%H%M%S}"
        shots_dir.mkdir(parents=True, exist_ok=True)
        result = self._run_loop(goal, guard, shots_dir, max_steps, max_seconds)
        self._notify(result)
        return result

    def _run_loop(self, goal, guard, shots_dir, max_steps, max_seconds) -> AgentResult:
        page = self.page
        step = 0
        shot_idx = 0
        t0 = time.time()
        try:
            from google.genai import types
        except Exception as exc:  # noqa: BLE001
            return AgentResult(False, 0, f"error:{exc}", "google-genai not importable", str(shots_dir))

        config = types.GenerateContentConfig(
            tools=[types.Tool(computer_use=types.ComputerUse(
                environment=types.Environment.ENVIRONMENT_BROWSER,
                excluded_predefined_functions=EXCLUDED_PREDEFINED,
            ))],
        )

        def shot_part():
            png = page.screenshot(type="png")
            (shots_dir / f"step_{shot_idx:02d}.png").write_bytes(png)
            return png

        contents = [types.Content(role="user", parts=[
            types.Part(text=goal),
            types.Part.from_bytes(data=shot_part(), mime_type="image/png"),
        ])]
        shot_idx += 1
        final_text = ""

        while step < max_steps:
            step += 1
            if time.time() - t0 > max_seconds:
                return AgentResult(False, step - 1, "deadline", "time budget exhausted", str(shots_dir))

            abort = guard.abort_reason_for_page(self._body_text())
            if abort:
                log.error("Agent abort: %s", abort)
                return AgentResult(False, step - 1, "aborted:blocked-page", abort, str(shots_dir))

            try:
                resp = self.client.models.generate_content(
                    model=self.model, contents=contents, config=config,
                )
            except Exception as exc:  # noqa: BLE001
                return AgentResult(False, step - 1, f"error:{exc}", f"API error: {exc}", str(shots_dir))

            candidate = (resp.candidates or [None])[0]
            if candidate is None:
                return AgentResult(False, step - 1, "error:no-candidates", "model returned nothing", str(shots_dir))
            contents.append(candidate.content)
            parts = candidate.content.parts or []
            calls = [p.function_call for p in parts if getattr(p, "function_call", None)]

            if not calls:
                final_text = " ".join((getattr(p, "text", "") or "") for p in parts).strip()
                log.info("Agent reports done after %d step(s): %s", step - 1, final_text[:200])
                return AgentResult(True, step - 1, "model_done", final_text or "task complete", str(shots_dir))

            function_responses = []
            for part in parts:
                call = getattr(part, "function_call", None)
                if call is None:
                    continue

                sd = safety_decision(part)
                if sd and sd not in ("allowed", None):
                    msg = (
                        f"Gemini marked action {call.name!r} as {sd!r} — "
                        "declined automatically. Open the browser to decide yourself."
                    )
                    log.error("Agent abort: %s", msg)
                    return AgentResult(False, step - 1, "aborted:safety", msg, str(shots_dir))

                name, args = call.name or "", dict(call.args or {})
                if name not in ALLOWED_ACTIONS:
                    msg = f"action {name!r} not in allowlist — declined"
                    log.error("Agent abort: %s", msg)
                    return AgentResult(False, step - 1, "aborted:allowlist", msg, str(shots_dir))

                if not guard.record(action_fingerprint(name, args)):
                    msg = f"action {name!r} repeated 3x with no effect — loop detected"
                    log.error("Agent abort: %s", msg)
                    return AgentResult(False, step - 1, "aborted:loop", msg, str(shots_dir))

                try:
                    self._execute(name, args, guard)
                except AgentGuardError as exc:
                    log.error("Agent abort: %s", exc)
                    return AgentResult(False, step - 1, "aborted:guard", str(exc), str(shots_dir))
                except Exception as exc:  # noqa: BLE001
                    log.error("Agent action %s failed: %s", name, exc)
                    return AgentResult(False, step - 1, f"error:{exc}", f"action failed: {exc}", str(shots_dir))

                png = shot_part()
                shot_idx += 1
                function_responses.append(types.FunctionResponse(
                    name=name,
                    response={"url": page.url},
                    parts=[types.FunctionResponsePart(inline_data=types.FunctionResponseBlob(
                        mime_type="image/png", data=png,
                    ))],
                ))

            contents.append(types.Content(role="user", parts=[
                types.Part(function_response=fr) for fr in function_responses
            ]))

        return AgentResult(False, step, "max_steps", "step budget exhausted", str(shots_dir))

    # -------------------------------------------------------------- actions

    def _execute(self, name: str, args: dict, guard: AgentGuard) -> None:
        page = self.page
        if name == "click_at":
            x, y = guard.scale(args.get("x"), args.get("y"))
            page.mouse.click(x, y)
        elif name == "hover_at":
            x, y = guard.scale(args.get("x"), args.get("y"))
            page.mouse.move(x, y)
        elif name == "type_text_at":
            x, y = guard.scale(args.get("x"), args.get("y"))
            text = str(args.get("text", ""))
            if args.get("clear") or args.get("clear_before_typing"):
                page.mouse.click(x, y, click_count=3)
                page.keyboard.press("Backspace")
            else:
                page.mouse.click(x, y)
            page.keyboard.type(text, delay=random.randint(35, 110))
        elif name == "scroll_document":
            direction = str(args.get("direction", "down")).lower()
            page.mouse.wheel(0, -450 if "up" in direction else 450)
        elif name == "scroll_at":
            x, y = guard.scale(args.get("x"), args.get("y"))
            direction = str(args.get("direction", "down")).lower()
            page.mouse.move(x, y)
            page.mouse.wheel(0, -450 if "up" in direction else 450)
        elif name == "wait_5_seconds":
            time.sleep(5)
        elif name == "key_combination":
            if not guard.check_key_combination(args.get("keys")):
                raise AgentGuardError(f"key combination {args.get('keys')!r} is not allowed")
            combo = self._keys_to_playwright(args.get("keys"))
            page.keyboard.press(combo)
        elif name == "go_back":
            page.go_back()
        elif name == "go_forward":
            page.go_forward()
        elif name == "navigate":
            url = str(args.get("url", ""))
            if not guard.check_navigate(url):
                raise AgentGuardError(
                    f"navigation to {url!r} blocked — only the portal domain is allowed"
                )
            page.goto(url, wait_until="domcontentloaded")
        else:
            raise AgentGuardError(f"unknown action {name!r}")
        # Human-ish pacing between actions.
        time.sleep(random.uniform(0.8, 2.2))

    @staticmethod
    def _keys_to_playwright(keys) -> str:
        if isinstance(keys, str):
            tokens = re.split(r"[+\s]+", keys.strip())
        else:
            tokens = [str(k) for k in (keys or [])]
        normalized = []
        for tok in tokens:
            t = tok.strip().lower()
            t = {"control": "Control", "ctrl": "Control", "meta": "Meta",
                 "shift": "Shift", "alt": "Alt",
                 "enter": "Enter", "escape": "Escape", "tab": "Tab",
                 "backspace": "Backspace", "delete": "Delete",
                 "arrowup": "ArrowUp", "arrowdown": "ArrowDown",
                 "arrowleft": "ArrowLeft", "arrowright": "ArrowRight",
                 "pageup": "PageUp", "pagedown": "PageDown",
                 "space": "Space", "home": "Home", "end": "End"}.get(t, tok)
            normalized.append(t)
        return "+".join(normalized)

    def _body_text(self) -> str:
        try:
            return self.page.locator("body").inner_text(timeout=3_000)
        except Exception:  # noqa: BLE001
            return ""

    def _notify(self, result: AgentResult) -> None:
        if self.notifier is None:
            return
        status = "DONE" if result.success else "STOPPED"
        self.notifier.send(
            f"[Visa Bot] Gemini agent {status} ({result.steps} steps)",
            f"Result : {result.reason}\n"
            f"Detail : {result.summary}\n"
            f"Proof  : screenshots saved under {result.screenshots_dir}\n\n"
            + ("Booking may have completed — verify on the portal.\n"
               if result.success else
               "The agent stopped before finishing — open the browser and take over.\n"),
        )
