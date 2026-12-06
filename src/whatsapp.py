"""WhatsApp delivery of bot alerts.

Providers (set `whatsapp.provider` in config.yaml):
- callmebot  (default)  Free, personal-use. Activate: add the CallMeBot
                        number to your contacts, send it "I allow callmebot
                        to send me messages", get your apikey.
                        https://www.callmebot.com/blog/free-api-whatsapp-messages/
                        (NOTE: the free bot is often at capacity — retry later
                        or use one of the other providers.)
- twilio      Twilio WhatsApp API/Sandbox ("whatsapp:+1…"). Needs an account.
                        https://www.twilio.com/docs/whatsapp
- meta        Official WhatsApp Cloud API (Meta Business). Needs a Meta app
                        with the WhatsApp product + a phone number id.
                        https://developers.facebook.com/docs/whatsapp/cloud-api
- webhook     Any HTTP endpoint — POSTs {"text": "..."} as JSON. Use this for
                        IFTTT/Make/n8n/custom bridges.

Secrets live in .env (never in config.yaml):
  WHATSAPP_CALLMEBOT_APIKEY
  TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WHATSAPP_FROM
  WHATSAPP_META_TOKEN / WHATSAPP_META_PHONE_NUMBER_ID
  WHATSAPP_WEBHOOK_URL
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from .logger import get_logger

log = get_logger()

WA_MAX_CHARS = 600


def build_callmebot_url(phone: str, apikey: str, text: str) -> str:
    query = urllib.parse.urlencode(
        {"phone": phone, "text": text[:WA_MAX_CHARS], "apikey": apikey}
    )
    return f"https://api.callmebot.com/whatsapp.php?{query}"


class WhatsAppSender:
    """Thin dispatcher. Transport is injectable for headless tests."""

    def __init__(self, cfg, http_get=None, http_post=None):
        self.enabled = bool(getattr(cfg, "whatsapp_enabled", False))
        self.provider = str(getattr(cfg, "whatsapp_provider", "callmebot") or "callmebot").lower()
        self.phone = str(getattr(cfg, "whatsapp_phone", "") or "").strip()
        self._get = http_get or self._default_get
        self._post = http_post or self._default_post

    # ------------------------------------------------------------- transport

    @staticmethod
    def _default_get(url: str) -> tuple[int, str]:
        with urllib.request.urlopen(url, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")

    @staticmethod
    def _default_post(
        url: str,
        *,
        data: bytes | None = None,
        headers: dict | None = None,
        json_body: dict | None = None,
        auth: tuple[str, str] | None = None,
    ) -> tuple[int, str]:
        hdrs = dict(headers or {})
        payload = data
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=payload, headers=hdrs, method="POST")
        if auth:
            import base64

            token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
            req.add_header("Authorization", f"Basic {token}")
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")

    # ---------------------------------------------------------------- send

    def send(self, message: str) -> bool:
        if not self.enabled:
            return False
        message = (message or "").strip()[:WA_MAX_CHARS]
        if not message:
            return False
        phone = self.phone
        try:
            if self.provider == "callmebot":
                apikey = os.environ.get("WHATSAPP_CALLMEBOT_APIKEY", "").strip()
                if not phone or not apikey:
                    log.warning("WhatsApp callmebot: phone or WHATSAPP_CALLMEBOT_APIKEY missing.")
                    return False
                status, body = self._get(build_callmebot_url(phone, apikey, message))
                ok = status == 200 and "ERROR" not in body.upper()
                log.info("WhatsApp (callmebot) send status=%s", status)
                return ok

            if self.provider == "twilio":
                sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
                token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
                from_wa = os.environ.get("TWILIO_WHATSAPP_FROM", "").strip()
                to = phone if phone.startswith("whatsapp:") else f"whatsapp:{phone}"
                if not sid or not token or not from_wa or not phone:
                    log.warning("WhatsApp twilio: SID/token/TWILIO_WHATSAPP_FROM/phone missing.")
                    return False
                data = urllib.parse.urlencode({
                    "From": from_wa, "To": to, "Body": message,
                }).encode()
                status, body = self._post(
                    f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                    data=data, auth=(sid, token),
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                log.info("WhatsApp (twilio) send status=%s", status)
                return 200 <= status < 300

            if self.provider == "meta":
                token = os.environ.get("WHATSAPP_META_TOKEN", "").strip()
                phone_id = os.environ.get("WHATSAPP_META_PHONE_NUMBER_ID", "").strip()
                to = phone.lstrip("+")
                if not token or not phone_id or not to:
                    log.warning("WhatsApp meta: WHATSAPP_META_TOKEN/PHONE_NUMBER_ID/phone missing.")
                    return False
                status, body = self._post(
                    f"https://graph.facebook.com/v21.0/{phone_id}/messages",
                    headers={"Authorization": f"Bearer {token}"},
                    json_body={
                        "messaging_product": "whatsapp",
                        "to": to,
                        "type": "text",
                        "text": {"body": message},
                    },
                )
                log.info("WhatsApp (meta) send status=%s", status)
                return 200 <= status < 300

            if self.provider == "webhook":
                url = os.environ.get("WHATSAPP_WEBHOOK_URL", "").strip()
                if not url:
                    log.warning("WhatsApp webhook: WHATSAPP_WEBHOOK_URL missing.")
                    return False
                status, body = self._post(url, json_body={"text": message})
                log.info("WhatsApp (webhook) send status=%s", status)
                return 200 <= status < 300

            log.warning("WhatsApp: unknown provider %r", self.provider)
            return False
        except Exception as exc:  # noqa: BLE001 - notifications must never crash the bot
            log.error("WhatsApp send failed: %s", exc)
            return False
