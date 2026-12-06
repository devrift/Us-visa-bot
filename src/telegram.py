"""Telegram delivery of bot alerts — 100% FREE, official, unlimited.

Setup (~2 minutes):
  1. Open Telegram, message @BotFather -> /newbot -> pick a name & username.
     It replies with a TOKEN like "123456789:AAE..."
  2. Send ANY message to your new bot (this opens the chat).
  3. Get your chat id:  python bot.py --get-chat-id
     (or paste TELEGRAM_BOT_TOKEN into the GUI and press "Find my chat ID")
  4. GUI (or config.yaml telegram.chat_id): paste the chat id and tick
     "Enable Telegram alerts". Token goes in .env as TELEGRAM_BOT_TOKEN.

Secrets live in .env (never in config.yaml):
  TELEGRAM_BOT_TOKEN
  TELEGRAM_CHAT_ID  (optional fallback for the CLI/headless path)
"""

from __future__ import annotations

import json
import os
import urllib.request

from .logger import get_logger

log = get_logger()

TG_MAX_CHARS = 1000  # Telegram allows 4096; bot alerts are short


def build_send_url(token: str) -> str:
    return f"https://api.telegram.org/bot{token}/sendMessage"


def _default_get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=20) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def _default_post(
    url: str,
    *,
    json_body: dict | None = None,
    headers: dict | None = None,
    timeout: int = 20,
) -> tuple[int, str]:
    hdrs = dict(headers or {})
    payload = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    if json_body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=payload, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def fetch_chat_ids(token: str, http_get=None) -> list[dict]:
    """Return unique chats the bot can see (from getUpdates).

    The user must send at least one message to the bot first.
    """
    get = http_get or _default_get
    status, body = get(f"https://api.telegram.org/bot{token}/getUpdates?limit=100")
    if not (200 <= status < 300):
        raise RuntimeError(f"Telegram getUpdates HTTP {status}: {body[:200]}")
    data = json.loads(body)
    if not data.get("ok"):
        raise RuntimeError(f"Telegram getUpdates error: {body[:200]}")
    chats: dict[int, dict] = {}
    for upd in data.get("result", []) or []:
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            msg = upd.get(key) or {}
            chat = msg.get("chat") or {}
            cid = chat.get("id")
            if cid is not None:
                chats[int(cid)] = chat
    return list(chats.values())


class TelegramSender:
    """Thin sender. Transport is injectable for headless tests."""

    def __init__(self, cfg, http_post=None):
        self.enabled = bool(getattr(cfg, "telegram_enabled", False))
        self.chat_id = str(getattr(cfg, "telegram_chat_id", "") or "").strip()
        self._post = http_post or _default_post

    def send(self, message: str) -> bool:
        if not self.enabled:
            return False
        message = (message or "").strip()[:TG_MAX_CHARS]
        if not message:
            return False
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or self.chat_id
        if not token or not chat_id:
            log.warning(
                "Telegram: TELEGRAM_BOT_TOKEN (or chat id) missing — "
                "set them in .env / the GUI before enabling alerts."
            )
            return False
        try:
            status, body = self._post(
                build_send_url(token),
                json_body={
                    "chat_id": chat_id,
                    "text": message,
                    "disable_web_page_preview": True,
                },
            )
            try:
                ok = bool(json.loads(body).get("ok"))
            except Exception:  # noqa: BLE001
                ok = 200 <= status < 300
            log.info("Telegram send status=%s", status)
            return 200 <= status < 300 and ok
        except Exception as exc:  # noqa: BLE001 - notifications must never crash the bot
            log.error("Telegram send failed: %s", exc)
            return False
