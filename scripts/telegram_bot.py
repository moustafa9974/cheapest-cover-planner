"""Telegram chat bot for the Cover Planner.

    set TELEGRAM_BOT_TOKEN=...            (from @BotFather)
    set TELEGRAM_ALLOWED_CHAT_IDS=12345   (comma-separated; only these chats get answers)
    set ANTHROPIC_API_KEY=...             (optional; without it the bot uses keyword commands)
    .venv\\Scripts\\python scripts\\telegram_bot.py

Commands: /brief (today's morning brief), /help. Anything else is a question.
Messages from chats not on the allow-list get a one-line refusal with their chat id,
so you can add them deliberately.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coverplanner import alerts, assistant, notify  # noqa: E402


def allowed() -> set[str]:
    ids = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS") or os.environ.get("TELEGRAM_CHAT_ID", "")
    return {i.strip() for i in ids.split(",") if i.strip()}


def handle(text: str) -> str:
    ctx = assistant.load_context()
    t = text.strip()
    if t.startswith("/start") or t.startswith("/help"):
        return "Cover Planner assistant.\n" + assistant.HELP + "\n/brief: today's morning brief"
    if t.startswith("/brief"):
        cur = alerts.snapshot(ctx.curve, ctx.curves, ctx.fx, ctx.cfg, offers=ctx.offers)
        return alerts.message(cur, alerts.diff(alerts.load_previous(), cur, ctx.cfg))
    reply, _mode = assistant.answer(t, ctx)
    return reply


def main():
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        sys.exit("Set TELEGRAM_BOT_TOKEN first (see the docstring at the top of this file).")
    ok = allowed()
    mode = {"claude": "Claude", "gemini": "Gemini free tier", "commands": "keyword commands"}[assistant.mode()]
    print(f"Bot running ({mode}). Allowed chats: {', '.join(sorted(ok)) or 'none yet'}. Ctrl+C to stop.")
    offset = 0
    while True:
        try:
            res = notify.call("getUpdates", {"timeout": 30, "offset": offset}, timeout=40)
        except Exception as e:  # noqa: BLE001 - network blips: wait and retry
            print(f"poll error: {e}")
            time.sleep(5)
            continue
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            msg = upd.get("message") or {}
            chat, text = str(msg.get("chat", {}).get("id", "")), msg.get("text")
            if not chat or not text:
                continue
            if chat not in ok:
                notify.send(f"This chat is not authorised. Ask the admin to add chat id {chat}.", chat)
                continue
            try:
                reply = handle(text)
            except Exception as e:  # noqa: BLE001 - never crash the bot on one bad question
                reply = f"Sorry, something went wrong: {e}"
            notify.send(reply, chat)


if __name__ == "__main__":
    main()
