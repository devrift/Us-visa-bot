"""Notifications: email via SMTP + WhatsApp + Telegram (all mirrored)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from .config import Config
from .logger import get_logger
from .whatsapp import WhatsAppSender
from .telegram import TelegramSender

log = get_logger()


class Notifier:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.whatsapp = WhatsAppSender(cfg)
        self.telegram = TelegramSender(cfg)
        self.enabled = (
            cfg.email_enabled
            and bool(cfg.email_sender)
            and bool(cfg.email_recipient)
            and bool(cfg.email_password)
        )
        if self.whatsapp.enabled:
            log.info("WhatsApp alerts enabled (provider: %s).", self.whatsapp.provider)
        if self.telegram.enabled:
            log.info("Telegram alerts enabled.")
        if cfg.email_enabled and not self.enabled:
            log.warning(
                "Email notifications requested but sender/recipient/password "
                "are incomplete — set them in config.yaml / .env. "
                "Notifications are DISABLED."
            )

    def send(self, subject: str, body: str) -> bool:
        """Fan out to email AND WhatsApp AND Telegram. Returns True if at least one channel succeeded."""
        email_ok = False
        if not self.enabled:
            log.info("[email disabled] %s — %s", subject, body.replace("\n", " | "))
        else:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = self.cfg.email_sender
            msg["To"] = self.cfg.email_recipient
            msg.set_content(body)
            try:
                with smtplib.SMTP(self.cfg.smtp_host, self.cfg.smtp_port, timeout=30) as smtp:
                    smtp.starttls()
                    smtp.login(self.cfg.email_sender, self.cfg.email_password)
                    smtp.send_message(msg)
                log.info("Email sent: %s", subject)
                email_ok = True
            except Exception as exc:  # noqa: BLE001 - never crash the bot over email
                log.error("Failed to send email (%s): %s", subject, exc)

        wa_ok = False
        if self.whatsapp.enabled:
            wa_text = f"*{subject}*\n{body}"
            wa_ok = self.whatsapp.send(wa_text)

        tg_ok = False
        if self.telegram.enabled:
            tg_ok = self.telegram.send(f"{subject}\n\n{body}")

        return email_ok or wa_ok or tg_ok

    # --- Convenience wrappers -------------------------------------------------

    def booked(self, kind: str, consulate: str, date_str: str, time_str: str) -> None:
        self.send(
            f"[Visa Bot] {kind} booked: {date_str} at {consulate}",
            f"Your {kind} appointment has been booked.\n\n"
            f"Consulate : {consulate}\n"
            f"Date      : {date_str}\n"
            f"Time      : {time_str}\n\n"
            "Please verify on ustraveldocs and print your appointment letter.",
        )

    def session_expired(self) -> None:
        self.send(
            "[Visa Bot] Action needed: please log in again",
            "Your ustraveldocs session expired. The bot is paused and waiting "
            "for you to log in manually in the browser window.",
        )

    def error(self, message: str) -> None:
        self.send("[Visa Bot] Error", message)
