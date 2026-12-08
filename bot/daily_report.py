"""Ежедневный отчёт автору (04.12, решение автора): что было за сутки — сколько людей пришло, сколько
разборов начато / дошло до конца / остановилось и где, что спрашивали в «Концепции», были ли претензии
к боту — и проверка каждого диалога моделью на ошибки бота.

Цифры — из SQLite (relationship_sessions, teeth_sessions, events), тексты диалогов — из листа
«Диалоги» таблицы логов. Тестовые user_id (TEST_USER_IDS) не считаются, сам автор (ADMIN_CHAT_ID)
считается отдельно с пометкой «ты»."""
import asyncio
import datetime as dt
import json
import logging
from collections import defaultdict

from bot import db, llm
from bot.config import ADMIN_CHAT_ID, LOG_SPREADSHEET_ID, REPORT_TZ_OFFSET_HOURS, TEST_USER_IDS
from bot.sheets import _build_client
from bot.stats import _records

logger = logging.getLogger(__name__)

TG_LIMIT = 3900

EXIT_LABELS = {
    "E": "дошёл(а) до конца",
    "bridge": "зуб разобран",
    "cancelled": "вышел(а) сам(а)",
    "crisis": "остановлен: кризис",
    "hostility_closed": "закрыт после выпадов",
    "отказ_самообвинение": "бот закрыл: ответы про себя, а не про другого",
    "отказ_юлит": "бот закрыл: «юлит»",
    "отказ_не_сформулировал": "бот закрыл: не сформулировал(а)",
    "no_belief": "убеждения «должен» нет → отправлен(а) к тебе",
}
OUTCOME_LABELS = {
    "insight": "есть сдвиг",
    "observation": "назвал(а) суть о себе",
    "wants_change": "хочет иначе, но пока не знает как",
    "no_change": "без сдвига",
    "despair": "отчаяние — мягкий финал",
    "bridge_to_person": "→ разбирает человека",
    "bridge_none": "не нашёл(ла), с кем так же",
    "bridge_later": "человека нашёл(ла), разбирать отложил(а)",
}

REVIEW_SYSTEM = (
    "Ты проверяешь работу психостоматологического Telegram-бота для его автора. Бот ведёт разборы "
    "(ветка relationships: что бесит в человеке или что не так с зубом → как должен был → «стрелка вниз» "
    "до вывода о себе → реакция, чувство, тело → для зуба: где с людьми то же самое; для человека: "
    "вопросы D1–D8, шкалы, резюме, финал) и отвечает на вопросы о концепции (ветка concept).\n"
    "Дан диалог: строки «[шаг] кто: текст». Найди ОШИБКИ БОТА — только реальные, которые видны в тексте:\n"
    "- вопрос непонятный, двойной, не по-русски, с жаргоном;\n"
    "- бот переспросил («Я слышу, но не понимаю», «конкретнее») на ответ, где суть уже была;\n"
    "- бот неверно понял ответ (принял не то число, понял «да» как «нет», не тот человек);\n"
    "- бот приписал человеку то, чего тот не говорил (в «Правильно понимаю», резюме, выводе, карточке), "
    "или потерял важную оговорку;\n"
    "- бот проигнорировал прямой вопрос или просьбу человека;\n"
    "- бот ответил колкостью на честный вопрос или жалобу;\n"
    "- бот выдумал факт о концепции, школе, программах; отправил к врачу; описал процедуру диагностики;\n"
    "- последнее сообщение человека осталось без ответа (бот завис).\n"
    "НЕ ошибки (так задумано автором): приглашение в конце на бесплатную диагностику и ссылки; «какой "
    "материал для лечения — вопрос к стоматологу»; строка лога обрезана на 2000 символов — обрыв на "
    "полуслове в длинной реплике бота не ошибка; «Да»/«Дв» с опечаткой — нормальный ответ; бот в "
    "«Концепции» опирается на работы исследователей (Эллис, Готтман и др.) — это материалы бота.\n"
    "Сообщение человека, пришедшее через секунды после нового вопроса и продолжающее прошлый ответ "
    "(«и помочь ребенку»), — хвост прошлого ответа, а не непонятый вопрос.\n"
    "Особенности человека, его грубость, уход из разбора — НЕ ошибки бота. Механический ход разбора по "
    "шагам — не ошибка. Сомневаешься — не пиши.\n"
    "Ответь СТРОГО валидным JSON без markdown: "
    '{"summary": "1-2 фразы простыми словами: о чём был разговор и чем кончился", '
    '"errors": [{"step": "шаг", "what": "что не так, коротко", "quote": "фраза бота или человека, до 15 слов"}]}. '
    "Ошибок нет — пустой список."
)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _local(ts: dt.datetime) -> str:
    return (ts + dt.timedelta(hours=REPORT_TZ_OFFSET_HOURS)).strftime("%d.%m %H:%M")


def _who(user_id, username) -> str:
    if ADMIN_CHAT_ID and str(user_id) == str(ADMIN_CHAT_ID):
        return "ты (тест)"
    return f"@{username}" if username else f"id {user_id}"


def _real(user_id) -> bool:
    try:
        return int(user_id) not in TEST_USER_IDS
    except (TypeError, ValueError):
        return False


def _db_part(since_iso: str) -> dict:
    with db.get_conn() as conn:
        events = [r for r in conn.execute("select * from events where ts >= ?", (since_iso,)) if _real(r["user_id"])]
        first_seen = {
            r[0] for r in conn.execute("select user_id from events group by user_id having min(ts) >= ?", (since_iso,))
        }
        # сессии, начатые за окно, и те, что начаты раньше, но закончились за окно
        rel = [
            r for r in conn.execute(
                "select * from relationship_sessions where started_at >= ? or ended_at >= ? order by started_at",
                (since_iso, since_iso),
            ) if _real(r["user_id"])
        ]
        teeth = [
            r for r in conn.execute("select * from teeth_sessions where started_at >= ?", (since_iso,))
            if _real(r["user_id"])
        ]
        last_activity = conn.execute("select max(ts) from events").fetchone()[0]
        return {"events": events, "first_seen": first_seen, "rel": rel, "teeth": teeth, "last": last_activity}


def _sheets_part(since_iso: str) -> dict:
    client = _build_client()
    if not client or not LOG_SPREADSHEET_ID:
        return {"dialogs": [], "concept": [], "hostility": []}
    sh = client.open_by_key(LOG_SPREADSHEET_ID)
    out = {}
    for key, tab in (("dialogs", "Диалоги"), ("concept", "Концепция"), ("hostility", "Выпады")):
        try:
            rows = _records(sh.worksheet(tab))
        except Exception:  # noqa: BLE001
            logger.exception("daily_report: лист %s не прочитан", tab)
            rows = []
        out[key] = [
            r for r in rows
            if str(r.get("timestamp", "")) >= since_iso and r.get("тест") != "да" and _real(r.get("user_id"))
        ]
    return out


def _group_dialogs(rows: list[dict]) -> dict:
    """Ключ — session_id для разборов, (user_id, ветка) для концепции и прочего."""
    groups = defaultdict(list)
    for r in rows:
        sid = str(r.get("session_id", "")).strip()
        branch = str(r.get("ветка", "")).strip()
        # «Концепция» пишет отдельный session_id на каждый вопрос — один разговор за день проверяем целиком
        if branch != "relationships" or not sid:
            sid = f"{r.get('user_id')}|{branch}|{str(r.get('timestamp', ''))[:10]}"
        key = sid
        groups[key].append(r)
    for g in groups.values():
        g.sort(key=lambda r: str(r.get("timestamp", "")))
    return groups


def _transcript(rows: list[dict]) -> str:
    return "\n".join(
        f"[{r.get('шаг', '')}] {r.get('кто', '')}: {str(r.get('текст', ''))}" for r in rows
    )


async def _review(transcript: str) -> dict:
    try:
        raw = await llm._ask(REVIEW_SYSTEM, transcript[-14000:], llm.MODEL_SONNET, max_tokens=900)
        data = json.loads(llm._strip_code_fence(raw))
        errors = [e for e in data.get("errors", []) if isinstance(e, dict) and e.get("what")]
        return {"summary": str(data.get("summary", "")).strip(), "errors": errors}
    except Exception:  # noqa: BLE001
        logger.exception("daily_report: проверка диалога упала")
        return {"summary": "", "errors": [], "failed": True}


def _session_line(r, last_step: str) -> str:
    who = _who(r["user_id"], r["username"])
    if r["object_type"] == "tooth":
        what = f"зуб {r['tooth_number'] or '?'}"
    else:
        what = r["other_person_label"] or r["other_person"] or "человек"
    if r["from_tooth_session"]:
        what += " (из разбора зуба)"
    if not r["ended_at"]:
        state = f"ещё идёт / молчит на шаге {last_step or '?'}"
    else:
        state = EXIT_LABELS.get(r["exit_step"], f"остановился на {r['exit_step']}")
        if r["exit_step"] == "cancelled" and last_step:
            state += f" на шаге {last_step}"
    parts = [state]
    if r["e_outcome"] in OUTCOME_LABELS:
        parts.append(OUTCOME_LABELS[r["e_outcome"]])
    if r["discomfort_before"] is not None and r["discomfort_after"] is not None:
        parts.append(f"дискомфорт {r['discomfort_before']}→{r['discomfort_after']}")
    if r["belief_before"] is not None and r["belief_after"] is not None and (r["belief_before"] or r["belief_after"]):
        parts.append(f"вера в «должен» {r['belief_before']}→{r['belief_after']}%")
    if r["core_belief"]:
        parts.append(f"о себе: «{r['core_belief']}»")
    return f"• {who} — {what}: " + "; ".join(parts)


async def build_report(hours: int = 24) -> list[str]:
    end = _now()
    start = end - dt.timedelta(hours=hours)
    since_iso = start.isoformat()
    dbp = await asyncio.to_thread(_db_part, since_iso)
    try:
        shp = await asyncio.to_thread(_sheets_part, since_iso)
    except Exception:  # noqa: BLE001
        logger.exception("daily_report: таблица не прочитана")
        shp = {"dialogs": [], "concept": [], "hostility": [], "failed": True}

    period = "сутки" if hours == 24 else f"{hours} ч"
    head = f"📊 Бот за {period} ({_local(start)} — {_local(end)})"
    starts = {e["user_id"] for e in dbp["events"] if e["event"] == "start"}
    active = {e["user_id"] for e in dbp["events"]} | {int(r["user_id"]) for r in shp["dialogs"] if r.get("user_id")}
    if not active and not dbp["rel"] and not shp["concept"]:
        last = dbp["last"]
        last_txt = _local(dt.datetime.fromisoformat(last)) if last else "—"
        return [f"{head}\n\nНикто не пользовался ботом. Последняя активность: {last_txt}."]

    new_users = starts & dbp["first_seen"]
    lines = [head, ""]
    lines.append(f"👥 Людей было: {len(active)}; нажали /start: {len(starts)}, из них новых: {len(new_users)}")

    groups = _group_dialogs(shp["dialogs"])
    last_step = {sid: str(g[-1].get("шаг", "")) for sid, g in groups.items()}

    rel = dbp["rel"]
    if rel:
        done = sum(1 for r in rel if r["exit_step"] == "E")
        bridge = sum(1 for r in rel if r["exit_step"] == "bridge")
        running = sum(1 for r in rel if not r["ended_at"])
        stopped = len(rel) - done - bridge - running
        teeth_n = sum(1 for r in rel if r["object_type"] == "tooth")
        lines += [
            "",
            f"🦷💬 Разборов: {len(rel)} (по зубу {teeth_n}, по человеку {len(rel) - teeth_n})",
            f"до конца: {done}; зуб разобран до «где с людьми»: {bridge}; остановились: {stopped}; ещё идут: {running}",
        ]
        for r in rel:
            sid = f"{r['user_id']}_{r['started_at']}"
            lines.append(_session_line(r, last_step.get(sid, "")))
    if dbp["teeth"]:
        lines.append(f"\nСтарая ветка «Зубы»: {len(dbp['teeth'])}")

    if shp["concept"]:
        people = {r.get("user_id") for r in shp["concept"]}
        lines += ["", f"📚 «Концепция»: вопросов {len(shp['concept'])} от {len(people)} чел."]
        for r in shp["concept"][:8]:
            lines.append(f"• {_who(r.get('user_id'), r.get('username'))}: «{str(r.get('вопрос', ''))[:150]}»")

    if shp["hostility"]:
        lines += ["", f"⚡ Претензии/выпады: {len(shp['hostility'])}"]
        for r in shp["hostility"]:
            lines.append(
                f"• {_who(r.get('user_id'), r.get('username'))} ({r.get('ветка', '')}): "
                f"«{str(r.get('текст_выпада', ''))[:120]}»"
                + (f" → {cat}" if (cat := str(r.get('категория_панчлайна', ''))) and not cat.isdigit() else "")
            )

    # проверка каждого диалога на ошибки бота
    review_lines = ["", "🔎 Проверка диалогов на ошибки бота:"]
    ok = bad = 0
    usernames = {}
    for g in groups.values():
        for r in g:
            if r.get("username"):
                usernames[str(r.get("user_id"))] = r.get("username")
    reviews = await asyncio.gather(*[_review(_transcript(g)) for g in groups.values() if len(g) >= 2])
    for g, rv in zip([g for g in groups.values() if len(g) >= 2], reviews):
        uid = str(g[0].get("user_id"))
        who = _who(uid, usernames.get(uid))
        branch = str(g[0].get("ветка", ""))
        if rv.get("failed"):
            review_lines.append(f"• {who} ({branch}): проверка не удалась")
            continue
        if not rv["errors"]:
            ok += 1
            review_lines.append(f"✅ {who} ({branch}): {rv['summary']}")
            continue
        bad += 1
        review_lines.append(f"⚠️ {who} ({branch}): {rv['summary']}")
        for e in rv["errors"][:5]:
            quote = f" — «{e['quote']}»" if e.get("quote") else ""
            review_lines.append(f"   – [{e.get('step', '')}] {e['what']}{quote}")
    if ok or bad:
        review_lines.insert(2, f"без ошибок: {ok}, с ошибками: {bad}")
        lines += review_lines
    if shp.get("failed"):
        lines.append("\n(таблица логов не прочиталась — тексты диалогов не проверены)")

    return _split("\n".join(lines))


def _split(text: str) -> list[str]:
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > TG_LIMIT and cur:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks


async def send(bot, chat_id, hours: int = 24) -> None:
    try:
        parts = await build_report(hours)
    except Exception:  # noqa: BLE001
        logger.exception("daily_report упал")
        parts = ["📊 Ежедневный отчёт не собрался — см. логи бота."]
    for part in parts:
        await bot.send_message(chat_id=chat_id, text=part, disable_web_page_preview=True)


async def daily_job(context) -> None:
    if not ADMIN_CHAT_ID:
        return
    await send(context.bot, ADMIN_CHAT_ID)
