"""Ссылка на созвон в чат «Исцеление отношений» на время эфиров Антона, Яны, Гульназ и Тани.

13.12: автор попросил то же самое для эфиров Яны, Гульназ и Тани (тот же Zoom, тот же чат). Список
тренеров — EFIR_TRAINERS в .env через запятую (по умолчанию АНТОН,ЯНА,ГУЛЬНАЗ,ТАНЯ).

04.12, просьба автора: когда в таблице «Эфиры школы Исцеления» у Антона стоят эфиры, бот кидает в
чат «🔴🟡🟢 Созвон - здесь 🔫» со ссылкой на постоянный Zoom, а после созвона удаляет. Следующий блок
эфиров через час — новая ссылка через час.

Блок = тренер в колонке B и строки с временем под ним (пустые тоже). Пост — в начало блока минута
в минуту (EFIR_LEAD_MIN=0), удаление — за EFIR_DELETE_BEFORE_END_MIN=1 минуту до конца эфира (конец = последний записанный слот +
15 минут; 12:00–12:45 → удаление 12:59, пустые слоты в конце не продлевают). Блок
без записавшихся — без поста. Пересекающиеся окна склеиваются: пост не дублируется.
Воскресенье — в чат «Психостоматология №1» (EFIR_SUNDAY_CHAT_ID), остальные дни — в «Исцеление
отношений».

Время в таблице — московское. Состояние (id поста, когда удалить) — в data/efir_link.json, чтобы
рестарт посреди эфира не дал второй пост и не забыл удалить старый.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes, filters

from bot import secretary as S
from bot.config import (
    ADMIN_CHAT_ID,
    EFIR_CHAT_ID,
    EFIR_SUNDAY_CHAT_ID,
    EFIR_DELETE_BEFORE_END_MIN,
    EFIR_LEAD_MIN,
    EFIR_ZOOM_URL,
    EFIRY_SPREADSHEET_ID,
)

logger = logging.getLogger(__name__)

# Чьи эфиры получают ссылку. EFIR_TRAINER (старое, один тренер) тоже понимаем.
EFIR_TRAINERS = tuple(t.strip().upper() for t in (
    os.environ.get("EFIR_TRAINERS") or "АНТОН,ЯНА,ГУЛЬНАЗ,ТАНЯ").split(",") if t.strip())
if os.environ.get("EFIR_TRAINER") and not os.environ.get("EFIR_TRAINERS"):
    EFIR_TRAINERS = tuple(dict.fromkeys(EFIR_TRAINERS + (os.environ["EFIR_TRAINER"].strip().upper(),)))

MSK = dt.timezone(dt.timedelta(hours=3))
STATE_PATH = Path(__file__).resolve().parent.parent / "data" / "efir_link.json"
CACHE_SECONDS = 600

_cache: dict = {"at": 0.0, "day": None, "blocks": []}


def link_text(url: str) -> str:
    return f'🔴🟡🟢 Созвон - <b><u><a href="{html.escape(url, quote=True)}">здесь</a></u></b> 🔫'


def _chat(raw: str) -> int | str:
    return int(raw) if raw.lstrip("-").isdigit() else raw


def chat_for(post_at: dt.datetime) -> int | str:
    """Воскресенье (по Москве) — чат психостоматологии, остальные дни — «Исцеление отношений»."""
    if post_at.astimezone(MSK).weekday() == 6 and EFIR_SUNDAY_CHAT_ID:
        return _chat(EFIR_SUNDAY_CHAT_ID)
    return _chat(EFIR_CHAT_ID)


@dataclass
class Block:
    """Блок тренера в одном дне: все строки с временем (и пустые), имена записавшихся."""
    day: dt.date
    trainer: str
    times: list[dt.time] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    booked: list[dt.time] = field(default_factory=list)  # строки, где кто-то записан


def parse_blocks(values: list[list[str]], year: int, month: int) -> list[Block]:
    """Сетка эфиров (как secretary.parse_efiry_grid), но блоками: тренер в колонке B открывает
    блок, строки с временем ниже — его слоты, в том числе пустые («10:00 |  »)."""
    block_row: dict[int, int] = {}
    current = -1
    for r in range(len(values)):
        if S._cell(values, r, 1):
            current = r
        block_row[r] = current
    blocks: dict[tuple[dt.date, int], Block] = {}
    for r, row in enumerate(values):
        for c in range(1, len(row)):
            t = S._parse_time(S._cell(values, r, c))
            if t is None:
                continue
            day = None
            for rr in range(r, -1, -1):
                day = S._parse_day(S._cell(values, rr, c - 1), year, month)
                if day or S._cell(values, rr, 0).upper() in S.WEEKDAYS:
                    break
            if day is None or block_row[r] < 0:
                continue
            key = (day, block_row[r])
            b = blocks.setdefault(key, Block(day, S._trainer_label(S._cell(values, block_row[r], 1))))
            b.times.append(t)
            name = S._cell(values, r, c + 1)
            if name and not S._parse_time(name) and not S._parse_day(name, year, month):
                b.names.extend(S.split_slot_names(name))
                b.booked.append(t)
    return sorted(blocks.values(), key=lambda b: (b.day, min(b.times)))


SLOT = dt.timedelta(minutes=15)


def block_end(booked: list[dt.time], day: dt.date) -> dt.datetime:
    """Конец эфира: последний записанный слот + 15 минут. Пустые слоты в конце блока не в счёт
    (04.12, автор: «если после Певучей никого нет — удаляется после её слота»)."""
    return dt.datetime.combine(day, max(booked), tzinfo=MSK) + SLOT


def windows(blocks: list[Block], day: dt.date, trainer: str | tuple[str, ...], lead: dt.timedelta,
            before_end: dt.timedelta) -> list[tuple[dt.datetime, dt.datetime]]:
    """[(когда постить, когда удалить)] на день, aware MSK. Блок без записавшихся пропускается.
    Пост — в начало эфира, удаление — за before_end до его конца (8:00–8:45 → 8:00 и 8:59).
    Перекрытия склеиваются (в том числе эфиры разных тренеров подряд: пост один).
    trainer — один тренер или несколько."""
    who = {trainer} if isinstance(trainer, str) else set(trainer)
    spans = []
    for b in blocks:
        if b.day != day or b.trainer not in who or not b.names:
            continue
        first = dt.datetime.combine(day, min(b.times), tzinfo=MSK)
        spans.append((first - lead, block_end(b.booked, day) - before_end))
    out: list[tuple[dt.datetime, dt.datetime]] = []
    for post, delete in sorted(spans):
        if out and post <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], delete))
        else:
            out.append((post, delete))
    return out


def _load_blocks(day: dt.date) -> list[Block]:
    if _cache["day"] == day and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return _cache["blocks"]
    from bot.sheets import _build_client
    client = _build_client()
    if client is None:
        raise RuntimeError("Google не настроен (GOOGLE_SERVICE_ACCOUNT_JSON)")
    sh = client.open_by_key(EFIRY_SPREADSHEET_ID)
    title = S.efiry_tab_title([ws.title for ws in sh.worksheets()], day)
    blocks = parse_blocks(sh.worksheet(title).get_all_values(), day.year, day.month) if title else []
    _cache.update(at=time.monotonic(), day=day, blocks=blocks)
    return blocks


def _state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if state:
        STATE_PATH.write_text(json.dumps(state, ensure_ascii=False))
    else:
        STATE_PATH.unlink(missing_ok=True)


def _today_windows(now: dt.datetime) -> list[tuple[dt.datetime, dt.datetime]]:
    day = now.astimezone(MSK).date()
    lead, before_end = dt.timedelta(minutes=EFIR_LEAD_MIN), dt.timedelta(minutes=EFIR_DELETE_BEFORE_END_MIN)
    return windows(_load_blocks(day), day, EFIR_TRAINERS, lead, before_end)


async def tick(bot, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc)
    state = _state()
    read_ok = True
    try:
        current = next(((p, d) for p, d in _today_windows(now) if p <= now < d), None)
    except Exception:  # noqa: BLE001 — таблица недоступна: старый пост всё равно удалим по сроку
        logger.exception("efir_link: не прочитал таблицу эфиров")
        current, read_ok = None, False

    if state:
        delete_at = dt.datetime.fromisoformat(state["delete_at"])
        if current and dt.datetime.fromisoformat(state["post_at"]) <= current[0] < delete_at:
            # Тот же (возможно, продлённый в таблице) блок — пост на месте, двигаем срок удаления.
            if current[1] != delete_at:
                state.update(post_at=current[0].isoformat(), delete_at=current[1].isoformat())
                _save(state)
            return
        if now >= delete_at or (read_ok and current is None):
            try:
                await bot.delete_message(chat_id=state["chat_id"], message_id=state["message_id"])
            except Exception:  # noqa: BLE001 — уже удалили руками / старше 48 ч
                logger.warning("efir_link: не удалил пост %s", state.get("message_id"))
            _save({})
            state = {}
    if current and not state:
        msg = await bot.send_message(chat_id=chat_for(current[0]), text=link_text(EFIR_ZOOM_URL),
                                     parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        _save({"chat_id": msg.chat_id, "message_id": msg.message_id,
               "post_at": current[0].isoformat(), "delete_at": current[1].isoformat()})
        logger.info("efir_link: пост %s до %s", msg.message_id, current[1].isoformat())


async def job(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        await tick(context.bot)
    except Exception:  # noqa: BLE001
        logger.exception("efir_link: tick упал")


async def efir_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/efir — окна ссылки на сегодня; /efir test — показать пост сюда, в личку."""
    if context.args and context.args[0] == "test":
        await update.effective_message.reply_text(link_text(EFIR_ZOOM_URL), parse_mode=ParseMode.HTML,
                                                  disable_web_page_preview=True)
        return
    now = dt.datetime.now(dt.timezone.utc)
    _cache["at"] = 0.0
    try:
        wins = _today_windows(now)
    except Exception as e:  # noqa: BLE001
        await update.effective_message.reply_text(f"Не прочитал таблицу эфиров: {e}")
        return
    if not wins:
        text = f"Сегодня (МСК {now.astimezone(MSK):%d.%m}) эфиров ({', '.join(t.title() for t in EFIR_TRAINERS)}) в таблице нет — ссылку не шлю."
    else:
        lines = [f"• {p.astimezone(MSK):%H:%M}–{d.astimezone(MSK):%H:%M} МСК → {chat_for(p)}" for p, d in wins]
        text = "Ссылка в чат сегодня (пост → удаление):\n" + "\n".join(lines)
    state = _state()
    if state:
        text += f"\n\nСейчас висит пост, удалю в {dt.datetime.fromisoformat(state['delete_at']).astimezone(MSK):%H:%M} МСК."
    await update.effective_message.reply_text(text)


def register(application) -> None:
    if not (EFIR_ZOOM_URL and EFIR_CHAT_ID):
        logger.info("Ссылка на эфиры выключена (EFIR_ZOOM_URL/EFIR_CHAT_ID)")
        return
    if ADMIN_CHAT_ID:
        admin = filters.Chat(chat_id=int(ADMIN_CHAT_ID)) & filters.ChatType.PRIVATE
        application.add_handler(CommandHandler("efir", efir_command, filters=admin), group=-6)
    application.job_queue.run_repeating(job, interval=60, first=30, name="efir_link")
    logger.info("Ссылка на эфиры включена: тренеры %s, чат %s", ",".join(EFIR_TRAINERS), EFIR_CHAT_ID)
