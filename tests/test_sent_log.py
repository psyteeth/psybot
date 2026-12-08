"""bot/sent_log.py: всё, что уходит в чат автора, пишется в admin_sent; чужие чаты — нет."""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ExtBot

from bot import db, sent_log


class SentLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.patches = [
            mock.patch.object(db, "DB_PATH", self.tmp.name),
            mock.patch.object(sent_log, "ADMIN_CHAT_ID", "111"),
            mock.patch.object(ExtBot, "send_message",
                              new=mock.AsyncMock(return_value=SimpleNamespace(message_id=42))),
            mock.patch.object(ExtBot, "edit_message_text", new=mock.AsyncMock(return_value=True)),
        ]
        for p in self.patches:
            p.start()
        sent_log.init()
        self.bot = sent_log.LoggingBot(token="1:x")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.unlink(self.tmp.name)

    def test_admin_message_logged_with_buttons(self):
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("Добавить", callback_data="a")]])
        asyncio.run(self.bot.send_message(chat_id=111, text="ПО СЕРЕГЕ\n🐲 ГРОМКОСТЬ", reply_markup=kb))
        rows = sent_log.recent("2000")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "ПО СЕРЕГЕ\n🐲 ГРОМКОСТЬ")
        self.assertEqual(rows[0]["msg_id"], 42)
        self.assertEqual(rows[0]["kind"], "send")
        self.assertIn("Добавить", rows[0]["buttons"])

    def test_other_chat_not_logged(self):
        asyncio.run(self.bot.send_message(chat_id=222, text="участнику"))
        self.assertEqual(sent_log.recent("2000"), [])

    def test_edit_logged(self):
        asyncio.run(self.bot.edit_message_text(text="список дня", chat_id="111", message_id=7))
        rows = sent_log.recent("2000")
        self.assertEqual((rows[0]["kind"], rows[0]["msg_id"]), ("edit", 7))

    def test_log_failure_does_not_break_send(self):
        with mock.patch.object(sent_log, "get_conn", side_effect=RuntimeError("db down")):
            msg = asyncio.run(self.bot.send_message(chat_id=111, text="x"))
        self.assertEqual(msg.message_id, 42)


if __name__ == "__main__":
    unittest.main()
