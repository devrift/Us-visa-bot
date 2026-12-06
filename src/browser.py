"""Browser management using Playwright with a persistent profile.

A persistent context stores cookies/local storage in ./profile, so your
manual login survives bot restarts until the site expires the session.
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import BrowserContext, Playwright, sync_playwright

from .config import Config
from .logger import get_logger

log = get_logger()


class Browser:
    """Owns the Playwright instance and the persistent browser context."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._pw: Playwright | None = None
        self._ctx: BrowserContext | None = None

    def __enter__(self) -> "Browser":
        self._pw = sync_playwright().start()
        profile = Path(self.cfg.profile_dir)
        profile.mkdir(parents=True, exist_ok=True)
        log.info("Launching browser (profile: %s, headless: %s)", profile, self.cfg.headless)
        self._ctx = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=self.cfg.headless,
            viewport={"width": 1366, "height": 850},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            args=["--disable-blink-features=AutomationControlled"],
        )
        # Hide the most obvious automation flag.
        self._ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    @property
    def page(self):
        """The active page (creates one if needed)."""
        if self._ctx is None:
            raise RuntimeError("Browser not started")
        if self._ctx.pages:
            return self._ctx.pages[0]
        return self._ctx.new_page()
