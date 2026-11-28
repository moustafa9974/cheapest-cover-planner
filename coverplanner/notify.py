"""Send messages to Telegram (Bot API, standard library only).

Set two environment variables (never commit them):
    TELEGRAM_BOT_TOKEN   from @BotFather
    TELEGRAM_CHAT_ID     the chat or group that receives the brief
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4000  # Telegram limit is 4096 characters per message


def configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def call(method: str, params: dict, token: str | None = None, timeout: int = 40) -> dict:
    token = token or os.environ["TELEGRAM_BOT_TOKEN"]
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https host
        return json.loads(r.read().decode())


def chunks(text: str, size: int = MAX_LEN) -> list[str]:
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > size and cur:
            out.append(cur)
            cur = ""
        cur += line
    return out + ([cur] if cur else [])


def send(text: str, chat_id: str | int | None = None) -> None:
    chat_id = chat_id or os.environ["TELEGRAM_CHAT_ID"]
    for part in chunks(text):
        call("sendMessage", {"chat_id": chat_id, "text": part, "disable_web_page_preview": "true"})
