"""Сводка для /stats и еженедельной рассылки админу: агрегация по листам
таблицы логов, учитываются только строки с тест != "да"."""
import asyncio
import datetime as dt
import logging
import statistics

from bot.config import LOG_SPREADSHEET_ID, STATS_SINCE
from bot.sheets import _build_client

logger = logging.getLogger(__name__)

D_COLUMNS = [
    ("D1_логическое", "D1"), ("D2_эмпирическое", "D2"), ("D3_прагматическое", "D3"),
    ("D4_гедонистический", "D4"), ("D6_историческое", "D6"),
    ("D7_двойной_стандарт", "D7"), ("D8_семантическое", "D8"),
    # D5 (шкала катастроф) — теперь число, средняя длина ответа в словах для него
    # бессмысленна (ТЗ-доп. №5).
]


def _records(ws) -> list[dict]:
    """get_all_records без падения на пустых/повторяющихся заголовках (02.11). Флаг теста —
    последняя заполненная ячейка строки: его всегда дописывает sheets_logger.append, а у строк до
    очередного расширения заголовка колонка «тест» стоит левее."""
    values = ws.get_all_values()
    if not values:
        return []
    header = values[0]
    out = []
    for row in values[1:]:
        if not any(row):
            continue
        rec = {h: row[i] if i < len(row) else "" for i, h in enumerate(header) if h}
        filled = [c for c in row if str(c).strip()]
        if filled and filled[-1].strip().lower() in ("да", "нет"):
            rec["тест"] = filled[-1].strip().lower()
        out.append(rec)
    return out


def _real_rows(records: list[dict]) -> list[dict]:
    return [r for r in records if str(r.get("тест", "")).strip().lower() != "да"]


# 13.12: человеческие подписи вместо технических меток
EXIT_RU = {
    "cancelled": "вышли сами", "bridge": "зуб разобран (без перехода к человеку)", "declined_D": "отказались от вопросов D",
    "отказ_самообвинение": "бот закрыл: про себя, не про другого", "отказ_юлит": "бот закрыл: юлит",
    "отказ_не_сформулировал": "бот закрыл: не сформулировали", "crisis": "кризис", "hostility_closed": "закрыт после выпадов",
    "no_belief": "убеждения нет → к Антону",
}
HOSTILITY_RU = {"1": "к концепции", "2": "к боту", "3": "к автору", "4": "к формату"}
INTENT_RU = {"integration": "интеграция", "avoidance": "избегание", "unclear": "непонятно"}


def _since(rows: list[dict], since: str) -> list[dict]:
    """Строки с отметкой времени (первая колонка timestamp*) не раньше since; без даты — мимо."""
    out = []
    for r in rows:
        ts = str(r.get("timestamp_start") or r.get("timestamp") or "").strip()
        if ts[:4].isdigit() and ts >= since:
            out.append(r)
    return out


def _ru(dist: dict[str, int], names: dict[str, str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for k, v in dist.items():
        label = names.get(k, k)
        out[label] = out.get(label, 0) + v
    return out


def _numbers(rows: list[dict], col: str) -> list[int]:
    out = []
    for r in rows:
        v = str(r.get(col, "")).strip()
        if v.lstrip("-").isdigit():
            out.append(int(v))
    return out


def _distribution(rows: list[dict], col: str) -> dict[str, int]:
    """r.get(col) может прийти int/float — gspread типизирует ячейки по содержимому,
    а не только по заголовку, поэтому всегда приводим к str перед .strip()."""
    dist: dict[str, int] = {}
    for r in rows:
        v = str(r.get(col) or "").strip()
        if v:
            dist[v] = dist.get(v, 0) + 1
    return dist


def _fmt_dist(dist: dict[str, int]) -> str:
    return ", ".join(f"{k}: {v}" for k, v in sorted(dist.items(), key=lambda x: -x[1]))


# Этапы разбора по заполненным полям сессии: до какого шага человек реально дошёл.
STAGES = [
    ("A", "a_event", "рассказал(а), что бесит"),
    ("B", "b_narrative_confirmed", "сформулировал(а) «должен»"),
    ("C", "c_consequence", "описал(а) реакцию"),
    ("D", "d1_logical", "начал(а) вопросы D"),
    ("E", "e_summary", "дошёл(шла) до финала"),
]
OUTCOME_RU = {
    "insight": "есть сдвиг", "observation": "назвал(а) суть о себе", "wants_change": "хочет иначе, не знает как",
    "no_change": "без сдвига", "despair": "отчаяние", "no_belief": "убеждения нет → к Антону",
    "bridge_to_person": "зуб → пошли разбирать человека", "bridge_none": "зуб: не нашли, с кем так же",
    "bridge_later": "зуб: человека нашли, отложили",
}


def _stage(r) -> str:
    reached = "до A"
    for code, field, _ in STAGES:
        if r[field] or (code == "E" and (r["discomfort_after"] is not None or r["belief_after"] is not None)):
            reached = code
    return reached


def _db_block(since: str) -> list[str]:
    from bot import db
    from bot.daily_report import _real
    stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).isoformat()
    with db.get_conn() as conn:
        rel = [r for r in conn.execute(
            "select * from relationship_sessions where started_at >= ? order by started_at", (since,)) if _real(r["user_id"])]
        events = [r for r in conn.execute("select * from events where ts >= ?", (since,)) if _real(r["user_id"])]
        new_users = {r[0] for r in conn.execute(
            "select user_id from events group by user_id having min(ts) >= ?", (since,)) if _real(r[0])}
    starts = {e["user_id"] for e in events if e["event"] == "start"}
    lines = [f"👥 Нажали /start: {len(starts)}, новых: {len(new_users & starts)}; начали разбор: {len({r['user_id'] for r in rel})}"]
    if not rel:
        return lines + ["Разборов не было."]
    tooth = [r for r in rel if r["object_type"] == "tooth"]
    person = [r for r in rel if r["object_type"] != "tooth"]
    done = [r for r in person if r["exit_step"] == "E"]
    lines.append(f"🦷💬 Разборов: {len(rel)} — по зубу {len(tooth)}, по человеку {len(person)}")

    if person:
        pct = round(100 * len(done) / len(person))
        lines.append(f"По человеку до конца: {len(done)} из {len(person)} ({pct}%)")
        order = [c for c, _, _ in STAGES]
        funnel = []
        for code, _, label in STAGES:
            n = sum(1 for r in person if _stage(r) in order and order.index(_stage(r)) >= order.index(code))
            funnel.append(f"{code} {n}")
        lines.append("Воронка (сколько дошли до шага): " + " → ".join(funnel))
        dropped: dict[str, int] = {}
        for r in person:
            if r["exit_step"] == "E":
                continue
            st = _stage(r)
            where = st if st == "до A" else f"на {st}"
            if not r["ended_at"]:
                key = f"висит {where}" if r["started_at"] < stale else f"идёт сейчас ({st})"
            else:
                key = f"{EXIT_RU.get(r['exit_step'], r['exit_step'])} {where}"
            dropped[key] = dropped.get(key, 0) + 1
        if dropped:
            lines.append(f"Не дошли: {_fmt_dist(dropped)}")
    if tooth:
        t_out = _distribution([dict(r) for r in tooth], "e_outcome")
        t_open = sum(1 for r in tooth if not r["ended_at"])
        lines.append(f"Зуб: {_fmt_dist(_ru(t_out, OUTCOME_RU)) or '—'}" + (f"; бросили посреди: {t_open}" if t_open else ""))

    outcomes = _distribution([dict(r) for r in person], "e_outcome")
    if outcomes:
        lines.append(f"Чем кончилось: {_fmt_dist(_ru(outcomes, OUTCOME_RU))}")
    pairs = [(r["discomfort_before"], r["discomfort_after"]) for r in done
             if r["discomfort_before"] is not None and r["discomfort_after"] is not None]
    if pairs:
        b = statistics.mean(p[0] for p in pairs)
        a = statistics.mean(p[1] for p in pairs)
        better = sum(1 for p in pairs if p[0] - p[1] >= 2)
        lines.append(f"Дискомфорт у дошедших: {b:.1f} → {a:.1f} из 10; полегчало на 2+ у {better} из {len(pairs)}")
    beliefs = [(r["belief_before"], r["belief_after"]) for r in done
               if r["belief_before"] is not None and r["belief_after"] is not None]
    if beliefs:
        lines.append(f"Вера в «должен»: {statistics.mean(x[0] for x in beliefs):.0f}% → {statistics.mean(x[1] for x in beliefs):.0f}%")
    others = _distribution([dict(r) for r in person], "other_person_label")
    if others:
        lines.append(f"С кем: {_fmt_dist(others)}")
    return lines


def _sheet_block(sh, since: str) -> list[str]:
    lines = []
    hostility = _since(_real_rows(_records(sh.worksheet("Выпады"))), since)
    if hostility:
        cat = _ru(_distribution(hostility, "категория_панчлайна"), HOSTILITY_RU)
        lines.append(f"⚡ Выпадов: {len(hostility)}" + (f" ({_fmt_dist(cat)})" if cat else ""))
    try:
        concept = _since(_real_rows(_records(sh.worksheet("Концепция"))), since)
        if concept:
            lines.append(f"📚 Вопросов в «Концепции»: {len(concept)} от {len({r.get('user_id') for r in concept})} чел.")
    except Exception:  # noqa: BLE001
        pass
    return lines


def _compute_sync() -> str:
    week = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
    since = STATS_SINCE
    client = _build_client()
    sh = client.open_by_key(LOG_SPREADSHEET_ID) if client and LOG_SPREADSHEET_ID else None
    since_label = f"{STATS_SINCE[8:10]}.{STATS_SINCE[5:7]}"
    out = []
    for title, start in (("За неделю", max(week, since)), (f"Всего с {since_label}", since)):
        block = _db_block(start)
        if sh is not None:
            block += _sheet_block(sh, start)
        out.append(f"{title}:\n" + "\n".join(block))
    return "\n\n".join(out)


async def compute_summary() -> str:
    try:
        return await asyncio.to_thread(_compute_sync)
    except Exception:  # noqa: BLE001
        logger.exception("compute_summary упал")
        return "Не удалось построить сводку — см. логи бота."


def _render_dialog_sync(query_arg: str) -> str:
    """ТЗ-доп. №6, ч.1 — /dialog <session_id или username>: полный текст сессии из «Диалоги».
    Если query_arg совпадает с session_id — берём её. Иначе ищем последнюю сессию с таким
    username (без учёта регистра)."""
    client = _build_client()
    if not client or not LOG_SPREADSHEET_ID:
        return ""
    sh = client.open_by_key(LOG_SPREADSHEET_ID)
    records = sh.worksheet("Диалоги").get_all_records()
    if not records:
        return ""

    session_ids = {str(r.get("session_id", "")) for r in records}
    if query_arg in session_ids:
        target_session_id = query_arg
    else:
        matching = [
            r for r in records
            if str(r.get("username", "")).strip().lower() == query_arg.strip().lower()
        ]
        if not matching:
            return ""
        matching.sort(key=lambda r: str(r.get("timestamp", "")))
        target_session_id = str(matching[-1].get("session_id", ""))
        if not target_session_id:
            return ""

    session_rows = [r for r in records if str(r.get("session_id", "")) == target_session_id]
    if not session_rows:
        return ""
    session_rows.sort(key=lambda r: str(r.get("timestamp", "")))

    lines = [f"session_id: {target_session_id}"]
    for r in session_rows:
        who = str(r.get("кто", ""))
        step = str(r.get("шаг", ""))
        text = str(r.get("текст", ""))
        lines.append(f"[{step}] {who}: {text}")
    return "\n".join(lines)


async def render_dialog(query_arg: str) -> str:
    try:
        return await asyncio.to_thread(_render_dialog_sync, query_arg)
    except Exception:  # noqa: BLE001
        logger.exception("render_dialog упал")
        return ""
