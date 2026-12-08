"""Журнал всего, что бот шлёт автору (ADMIN_CHAT_ID): истории «ПО …», ежедневный отчёт, вопросы.

Решение автора 08.12.2026: он часто не читает эти сообщения сразу и хочет потом видеть, что ему
приходило. Раньше тексты нигде не сохранялись. Теперь LoggingBot (подкласс ExtBot) после каждой
успешной отправки/правки в чат автора пишет строку в таблицу admin_sent той же bot.db.

source — модуль бота, из которого ушло сообщение (bot.secretary_bot, bot.daily_report, …).
Ошибка записи в журнал никогда не ломает саму отправку."""
import json
import logging
import sys
from typing import Optional

from telegram.ext import ExtBot

from bot.config import ADMIN_CHAT_ID
from bot.db import get_conn, now

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_sent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT,
    msg_id INTEGER,
    reply_to INTEGER,
    text TEXT NOT NULL,
    buttons TEXT
);
CREATE INDEX IF NOT EXISTS admin_sent_at ON admin_sent(sent_at);
"""


def init() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def _is_admin(chat_id) -> bool:
    return bool(ADMIN_CHAT_ID) and str(chat_id) == str(ADMIN_CHAT_ID)


def _source() -> Optional[str]:
    """Первый модуль бота (bot.*) в стеке вызова, кроме этого."""
    f = sys._getframe(2)
    for _ in range(25):
        if f is None:
            break
        name = f.f_globals.get("__name__", "")
        if name.startswith("bot.") and name != __name__:
            return name
        f = f.f_back
    return None


def _buttons(markup) -> Optional[str]:
    try:
        rows = getattr(markup, "inline_keyboard", None)
        if not rows:
            return None
        return json.dumps([[b.text for b in row] for row in rows], ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return None


def record(kind: str, text: str, msg_id=None, reply_to=None, markup=None, source=None) -> None:
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO admin_sent (sent_at, kind, source, msg_id, reply_to, text, buttons)"
                " VALUES (?,?,?,?,?,?,?)",
                (now(), kind, source, msg_id, reply_to, text or "", _buttons(markup)),
            )
    except Exception:  # noqa: BLE001
        logger.exception("sent_log: не записал сообщение автору")


def recent(since_iso: str) -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM admin_sent WHERE sent_at >= ? ORDER BY id", (since_iso,))]


class LoggingBot(ExtBot):
    """ExtBot, который журналирует отправку и правку сообщений в чат автора."""

    async def send_message(self, chat_id, text, *args, **kwargs):
        msg = await super().send_message(chat_id, text, *args, **kwargs)
        if _is_admin(chat_id):
            reply_to = kwargs.get("reply_to_message_id")
            rp = kwargs.get("reply_parameters")
            if reply_to is None and rp is not None:
                reply_to = getattr(rp, "message_id", None)
            record("send", text, getattr(msg, "message_id", None), reply_to,
                   kwargs.get("reply_markup"), _source())
        return msg

    async def edit_message_text(self, text, chat_id=None, *args, **kwargs):
        res = await super().edit_message_text(text, chat_id, *args, **kwargs)
        if chat_id is not None and _is_admin(chat_id):
            mid = kwargs.get("message_id", args[0] if args else None)
            record("edit", text, mid, None, kwargs.get("reply_markup"), _source())
        return res

    async def send_document(self, chat_id, document, *args, **kwargs):
        msg = await super().send_document(chat_id, document, *args, **kwargs)
        if _is_admin(chat_id):
            name = kwargs.get("filename") or getattr(document, "name", "") or "файл"
            record("document", f"[файл] {name}\n{kwargs.get('caption') or ''}".strip(),
                   getattr(msg, "message_id", None), None, None, _source())
        return msg
