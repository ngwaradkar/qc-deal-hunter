"""Minimal Telegram Bot API client over httpx.

Duplicate safety: a send is retried only when Telegram certainly did not
process it (connection never established, or HTTP 429 with retry_after).
Read timeouts / 5xx are ambiguous: recorded as 'uncertain' and NOT resent."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import httpx

log = logging.getLogger("notifications.telegram")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx INFO logs would include the token URL


@dataclass
class SendResult:
    status: str                  # sent | uncertain | failed
    message_id: int | None = None
    error: str | None = None
    kind: str = "text"           # text | photo: how a rich alert was delivered


class TelegramClient:
    def __init__(self, token: str, chat_id: str, timeout: float = 20.0):
        self._token = token
        self.chat_id = chat_id
        self._base = f"https://api.telegram.org/bot{token}"
        self._client = httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0))
        # Locations are scanned in parallel threads: one Bot API call at a time keeps
        # the chat's message rate (and any 429 back-off) shared rather than doubled.
        self._lock = threading.Lock()

    def redact(self, s: str) -> str:
        return s.replace(self._token, "<token>") if self._token else s

    def close(self):
        self._client.close()

    # ---------------------------------------------------------------- core
    def call(self, method: str, payload: dict, max_attempts: int = 4) -> SendResult:
        with self._lock:
            return self._call(method, payload, max_attempts)

    def _call(self, method: str, payload: dict, max_attempts: int) -> SendResult:
        delay = 2.0
        for attempt in range(1, max_attempts + 1):
            try:
                r = self._client.post(f"{self._base}/{method}", json=payload)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                err = self.redact(f"{type(e).__name__}: {e}")
                log.warning("telegram %s not sent (attempt %d): %s", method, attempt, err)
                if attempt == max_attempts:
                    return SendResult("failed", error=err)
                time.sleep(delay)
                delay *= 2
                continue
            except httpx.HTTPError as e:  # read timeout etc: may have been delivered
                return SendResult("uncertain", error=self.redact(f"{type(e).__name__}: {e}"))
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code == 200 and body.get("ok"):
                res = body.get("result")
                mid = res.get("message_id") if isinstance(res, dict) else None
                return SendResult("sent", message_id=mid)
            if r.status_code == 429:
                wait = float((body.get("parameters") or {}).get("retry_after", delay))
                log.warning("telegram rate limited; retry in %ss", wait)
                if attempt == max_attempts:
                    return SendResult("failed", error="rate limited")
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                return SendResult("uncertain", error=f"HTTP {r.status_code}")
            return SendResult("failed", error=self.redact(f"HTTP {r.status_code}: {body.get('description')}"))
        return SendResult("failed", error="exhausted")

    # ------------------------------------------------------------- helpers
    @staticmethod
    def keyboard(buttons: list[tuple[str, str]], feedback_id: int | None = None) -> dict | None:
        """Link buttons one per row; with `feedback_id` (the alert's id) a 👍/👎 row whose
        taps come back as callback data "fb:+:<id>" / "fb:-:<id>"."""
        rows = [[{"text": t, "url": u}] for t, u in buttons if u and u.startswith("https://")]
        if feedback_id is not None:
            rows.append([{"text": "👍", "callback_data": f"fb:+:{feedback_id}"},
                         {"text": "👎", "callback_data": f"fb:-:{feedback_id}"}])
        return {"inline_keyboard": rows} if rows else None

    def send_message(self, text: str, buttons: list[tuple[str, str]] | None = None, chat_id: str | None = None,
                     feedback_id: int | None = None) -> SendResult:
        payload = {"chat_id": chat_id or self.chat_id, "text": text, "parse_mode": "HTML",
                   "link_preview_options": {"is_disabled": True}}
        kb = self.keyboard(buttons or [], feedback_id)
        if kb:
            payload["reply_markup"] = kb
        return self.call("sendMessage", payload)

    def send_photo(self, photo_url: str, caption: str, buttons: list[tuple[str, str]] | None = None,
                   feedback_id: int | None = None) -> SendResult:
        payload = {"chat_id": self.chat_id, "photo": photo_url, "caption": caption, "parse_mode": "HTML"}
        kb = self.keyboard(buttons or [], feedback_id)
        if kb:
            payload["reply_markup"] = kb
        return self.call("sendPhoto", payload)

    def answer_callback(self, callback_id: str, text: str) -> SendResult:
        # Telegram only accepts answers shortly after a tap; a late answer (GitHub runs) just fails.
        return self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text}, max_attempts=1)

    def set_buttons(self, chat_id, message_id: int, markup: dict) -> SendResult:
        return self.call("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                    "reply_markup": markup})

    def send_rich(self, text: str, buttons: list[tuple[str, str]], photo_url: str | None,
                  feedback_id: int | None = None) -> SendResult:
        """Photo + caption when an image URL is available and the caption fits;
        if Telegram definitively rejects the photo (4xx), fall back to text.
        An 'uncertain' photo send is never followed by a second message."""
        if photo_url and len(text) <= 1024:
            res = self.send_photo(photo_url, text, buttons, feedback_id)
            if res.status != "failed":
                res.kind = "photo"
                return res
            log.info("photo rejected (%s); sending text only", res.error)
        return self.send_message(text, buttons, feedback_id=feedback_id)

    def get_me(self) -> dict:
        r = self._client.get(f"{self._base}/getMe")
        return r.json()

    def get_updates(self, offset: int | None, timeout: int = 30) -> list[dict]:
        params = {"timeout": timeout, "allowed_updates": '["message","callback_query"]'}
        if offset is not None:
            params["offset"] = offset
        r = self._client.get(f"{self._base}/getUpdates", params=params,
                             timeout=httpx.Timeout(timeout + 15, connect=10.0))
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(self.redact(f"getUpdates failed: {body.get('description')}"))
        return body.get("result", [])

    def set_commands(self, commands: list[tuple[str, str]]) -> SendResult:
        return self.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands]})
