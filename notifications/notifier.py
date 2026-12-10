"""Glue between the scanner and Telegram."""
from __future__ import annotations

import logging

from notifications.formatting import deal_message
from notifications.telegram import SendResult, TelegramClient

log = logging.getLogger("notifications.notifier")


class Notifier:
    def __init__(self, client: TelegramClient):
        self.client = client

    def send_deal(self, c, d, h, peers, loc, reason, alert_id: int | None = None) -> SendResult:
        text, buttons, photo = deal_message(c, d, h, peers, loc, reason)
        res = self.client.send_rich(text, buttons, photo, feedback_id=alert_id)
        log.info("alert %s %s@%s -> %s (%s) %s", reason, c.get("name"), c.get("platform"), res.status, res.kind,
                 res.error or "")
        return res

    def send_text(self, text: str) -> SendResult:
        return self.client.send_message(text)
