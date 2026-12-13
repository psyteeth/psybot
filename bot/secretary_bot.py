"""«Секретарь созвонов» в боте: ежедневная задача, сообщения Антону, кнопки, запись в таблицу.

Поток дня (ТЗ_секретарь_созвонов.md, раздел 3.2):
  1. 16:00 по Таиланду — список созвонов дня из таблицы эфиров (только блоки SECRETARY_TRAINER),
     сопоставление с листом «Участники» (неоднозначное — кнопками Антону);
  2. материал: расшифровки (таблица «Расшифровки созвонов»), посты тренеров в «Исцелении
     отношений», присланное Антоном (ответом на сообщение участника, пересылкой или блоком
     «Строки для таблицы»);
  3. Антону — список ✅/❓, по каждому ❓ отдельное сообщение с кнопками «Не было созвона» /
     «Пропустить сегодня»; через 3 часа одно напоминание, наутро — ещё одно;
  4. разбор через Claude (готовый блок разбирается без Claude), вопросы — Антону, не наугад;
  5. сводка с кнопками «Добавить всё / По одному / Не добавлять», запись строк с третьей строки;
  6. «Журнал_секретаря» — чтобы один и тот же созвон не обрабатывался дважды.

В логи не пишутся имена участников: только id слотов и счётчики."""
import asyncio
import datetime as dt
import json
import logging
import re

import gspread
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bot import llm
from bot import secretary as S
from bot import zoom
from bot import diagnostics as D
from bot import trainers as T
from bot import secretary_db as sdb
from bot.config import (
    ADMIN_CHAT_ID,
    BASE_DIR,
    EFIRY_SPREADSHEET_ID,
    MODEL_SONNET,
    PARTICIPANTS_SPREADSHEET_ID,
    RELATIONSHIPS_CHAT_ID,
    SECRETARY_ENABLED,
    SECRETARY_HOUR_UTC,
    SECRETARY_MINUTE_UTC,
    SECRETARY_MORNING_HOUR_UTC,
    SECRETARY_REMIND_HOURS,
    SECRETARY_TRAINER,
    SECRETARY_TRAINER_IDS,
    TRANSCRIPTS_SPREADSHEET_ID,
)
from bot.sheets import _build_client

logger = logging.getLogger(__name__)

TZ_DOC_PATH = BASE_DIR / "docs" / "ТЗ_таблица_участников.md"
_lock = asyncio.Lock()


# ================================================================ Google

class SecretaryGoogle:
    """Синхронные вызовы Google (через asyncio.to_thread). Колонки — по заголовку листа."""

    def __init__(self) -> None:
        self._client = None
        self._tab_cache: dict[str, tuple[float, list[list[str]]]] = {}

    @property
    def client(self) -> gspread.Client:
        if self._client is None:
            self._client = _build_client()
            if self._client is None:
                raise RuntimeError("Google не настроен (GOOGLE_SERVICE_ACCOUNT_JSON)")
        return self._client

    def _participants_book(self):
        return self.client.open_by_key(PARTICIPANTS_SPREADSHEET_ID)

    def efiry(self, day: dt.date) -> list[S.Slot]:
        sh = self.client.open_by_key(EFIRY_SPREADSHEET_ID)
        title = S.efiry_tab_title([ws.title for ws in sh.worksheets()], day)
        if not title:
            raise RuntimeError(f"в таблице эфиров нет листа «{S.MONTHS_NOM[day.month]} {day.year}»")
        return S.parse_efiry_grid(sh.worksheet(title).get_all_values(), day.year, day.month)

    def tab_values(self, tab: str, max_age: float = 0) -> list[list[str]]:
        """max_age > 0 — можно взять прочитанное не раньше max_age секунд назад (лимит чтений Sheets)."""
        import time as _t
        hit = self._tab_cache.get(tab)
        if max_age and hit and _t.monotonic() - hit[0] < max_age:
            return hit[1]
        values = self._participants_book().worksheet(tab).get_all_values()
        self._tab_cache[tab] = (_t.monotonic(), values)
        return values

    def cards(self) -> list[list[str]]:
        try:
            return self.tab_values(S.TAB_CARDS, max_age=120)
        except gspread.WorksheetNotFound:
            return []

    def write_portraits(self, rows: list[dict]) -> int:
        """Портрет — целиком в ячейку портрет_зуба (старое имя путь_роста) карточки человека, старый
        текст заменяется. Карточки нет — новая строка: ник, зуб, портрет. Другие колонки не трогаем."""
        if not rows:
            return 0
        ws = self._participants_book().worksheet(S.TAB_CARDS)
        values = ws.get_all_values()
        header = [h.strip() for h in (values[0] if values else [])]
        col = S.portrait_column(header)
        if col is None:
            raise RuntimeError("В «Карточках» нет колонки портрет_зуба")
        n = 0
        for r in rows:
            i = S.card_row_index(values, r["ник_tg"], r.get("зуб", ""))
            if i is None:
                start = S.first_empty_row(values)
                new = [""] * len(header)
                new[header.index("ник_tg")] = r["ник_tg"]
                if "зуб" in header:
                    new[header.index("зуб")] = r.get("зуб", "")
                new[col] = r["портрет_зуба"]
                if start > ws.row_count:
                    ws.add_rows(start - ws.row_count + 50)
                ws.update(range_name=f"A{start}", values=[new], value_input_option="RAW")
                values = values + [[]] * (start - 1 - len(values)) + [new]
            else:
                ws.update_cell(i + 1, col + 1, r["портрет_зуба"])
            n += 1
        self._tab_cache.pop(S.TAB_CARDS, None)
        return n

    def headers(self) -> dict[str, list[str]]:
        out = {}
        book = self._participants_book()
        for tab in (S.TAB_PARTICIPANTS, S.TAB_CALIBRATIONS, S.TAB_COMMUNICATIONS):
            try:
                out[tab] = [h.strip() for h in book.worksheet(tab).row_values(1)]
            except Exception:  # noqa: BLE001
                out[tab] = S.DEFAULT_COLUMNS[tab]
        return out

    def faces_roles(self) -> tuple[list[str], list[str]]:
        book = self._participants_book()
        faces = [r[0].strip() for r in book.worksheet(S.TAB_FACES).get_all_values()[1:] if r and r[0].strip()]
        roles = [r[0].strip() for r in book.worksheet(S.TAB_ROLES).get_all_values()[1:] if r and r[0].strip()]
        return faces, roles

    def transcripts(self, day: dt.date) -> list[S.Transcript]:
        try:
            sh = (
                self.client.open_by_key(TRANSCRIPTS_SPREADSHEET_ID)
                if TRANSCRIPTS_SPREADSHEET_ID else self.client.open(S.TRANSCRIPTS_SPREADSHEET_NAME)
            )
            values = sh.worksheet(S.TRANSCRIPTS_TAB).get_all_values()
        except (gspread.SpreadsheetNotFound, gspread.WorksheetNotFound):
            logger.warning("Секретарь: таблицы расшифровок ещё нет — иду без записей")
            return []
        return [t for t in S.transcripts_from_values(values) if t.start_th.date() == day]

    def _journal_ws(self):
        book = self._participants_book()
        try:
            return book.worksheet(S.TAB_JOURNAL)
        except gspread.WorksheetNotFound:
            ws = book.add_worksheet(title=S.TAB_JOURNAL, rows=500, cols=len(S.JOURNAL_HEADER))
            ws.update(range_name="A1", values=[S.JOURNAL_HEADER], value_input_option="RAW")
            return ws

    def journal(self, day: dt.date) -> dict[tuple[str, str], str]:
        """(время_мск, участник) → последний статус за день."""
        out = {}
        want = S.fmt_date(day)
        for row in self._journal_ws().get_all_values()[1:]:
            row = list(row) + [""] * len(S.JOURNAL_HEADER)
            if row[0].strip() == want:
                out[(row[1].strip(), row[2].strip())] = row[7].strip()
        return out

    def journal_append(self, rows: list[list]) -> None:
        if rows:
            self._journal_ws().append_rows(rows, value_input_option="RAW", table_range="A1")

    def append_rows(self, tab: str, rows: list[dict]) -> int:
        """Дописывает строки в первую пустую строку листа (не выше третьей), колонки по заголовку.
        USER_ENTERED — как вставка руками; ячейки, начинающиеся с «=», «+», «-», заранее получили
        пробел (secretary.sanitize_cell), поэтому формул и #ERROR! не будет."""
        if not rows:
            return 0
        ws = self._participants_book().worksheet(tab)
        values = ws.get_all_values()
        header = [h.strip() for h in (values[0] if values else S.DEFAULT_COLUMNS[tab])]
        start = S.first_empty_row(values)
        if tab == S.TAB_COMMUNICATIONS:
            next_id = S.next_comm_id(values, header)
            for r in rows:
                r["id"] = str(next_id)
                next_id += 1
        out = [S.row_values(header, r) for r in rows]
        need = start + len(out) - 1
        if need > ws.row_count:
            ws.add_rows(need - ws.row_count + 50)
        ws.update(range_name=f"A{start}", values=out, value_input_option="USER_ENTERED")
        return len(out)


    def diagnostics_values(self) -> list[list[str]]:
        sh = self.client.open_by_key(D.DIAG_SPREADSHEET_ID)
        ws = next(w for w in sh.worksheets() if w.id == D.DIAG_SHEET_GID)
        return ws.get_all_values()

    def apply_onboarding(self, plan: "D.Plan") -> None:
        """Пишет то, что решил diagnostics.plan: строку «Участников», новую карточку или
        пустые/«уточнить» ячейки существующей карточки."""
        if plan.participant_row:
            self.append_rows(S.TAB_PARTICIPANTS, [dict(plan.participant_row)])
            self._tab_cache.pop(S.TAB_PARTICIPANTS, None)
        if plan.card_new:
            ws = self._participants_book().worksheet(S.TAB_CARDS)
            header = [h.strip() for h in ws.row_values(1)]
            self.append_rows(S.TAB_CARDS, [D.card_row_full(header, plan.card_new)])
        elif plan.card_fill and plan.card_row:
            ws = self._participants_book().worksheet(S.TAB_CARDS)
            header = [h.strip() for h in ws.row_values(1)]
            ws.batch_update([
                {"range": gspread.utils.rowcol_to_a1(plan.card_row, header.index(k) + 1), "values": [[S.sanitize_cell(v)]]}
                for k, v in plan.card_fill.items()
            ], value_input_option="RAW")
        self._tab_cache.pop(S.TAB_CARDS, None)

    def append_trainer_rows(self, trainer: str, rows: list[dict]) -> int:
        """Вкладка «Тренер_<Имя>»: нет — создаём (заголовок + строка-подсказка), строки дописываем снизу."""
        if not rows:
            return 0
        book = self._participants_book()
        title = T.tab_title(trainer)
        try:
            ws = book.worksheet(title)
        except gspread.WorksheetNotFound:
            ws = book.add_worksheet(title=title, rows=300, cols=len(T.COLUMNS))
            ws.update(range_name="A1", values=[T.COLUMNS, T.HINT], value_input_option="RAW")
            ws.freeze(rows=1)
        values = ws.get_all_values()
        header = [h.strip() for h in (values[0] if values else T.COLUMNS)]
        start = S.first_empty_row(values)
        out = [[S.sanitize_cell(r.get(h, "")) for h in header] for r in rows]
        need = start + len(out) - 1
        if need > ws.row_count:
            ws.add_rows(need - ws.row_count + 50)
        ws.update(range_name=f"A{start}", values=out, value_input_option="RAW")
        return len(out)


google = SecretaryGoogle()


def _participant_key(slot) -> str:
    return slot["nick"] or slot["name"]


# ================================================================ сбор дня

def _is_admin(update: Update) -> bool:
    return bool(ADMIN_CHAT_ID) and update.effective_chat is not None and str(update.effective_chat.id) == str(ADMIN_CHAT_ID)


def _participant_for(slot, participants: list[S.Participant]) -> S.Participant | None:
    if slot["match"] != "ok":
        return None
    for p in participants:
        if (slot["nick"] and p.nick == slot["nick"]) or (not slot["nick"] and p.row == slot["part_row"]):
            return p
    return None


async def refresh_day(day: dt.date, until_msk: dt.time | None) -> tuple[list, list[S.Participant]]:
    """Слоты дня в базе + новые материалы. Возвращает (строки sec_slots дня, участники)."""
    dkey = day.isoformat()
    sdb.ensure_day(dkey)
    slots_all = await asyncio.to_thread(google.efiry, day)
    slots = S.slots_for_day(slots_all, day, SECRETARY_TRAINER, until_msk)
    participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    journal = await asyncio.to_thread(google.journal, day)

    ids = []
    for s in slots:
        sid = sdb.upsert_slot(dkey, s.hhmm, s.name, s.trainer)
        ids.append(sid)
        row = sdb.get_slot(sid)
        if row["match"] != "ok":
            alias = sdb.get_alias(S.norm(s.name))
            if alias:
                sdb.update_slot(sid, match="ok", nick=alias["nick"] or "", part_row=alias["part_row"])
            else:
                m = S.match_participant(s.name, participants)
                p = m.participant
                sdb.update_slot(sid, match=m.status, nick=p.nick if p else "", part_row=p.row if p else None)
        row = sdb.get_slot(sid)
        jstatus = journal.get((s.hhmm, _participant_key(row)))
        final = {"добавлено": "added", "не добавлять": "declined", "не было": "no_call", "пропущено": "skipped",
                 "надиктовано": "dictated"}.get(jstatus or "")
        if final and row["status"] not in sdb.FINAL_STATUSES:
            sdb.update_slot(sid, status=final)

    # Антон после эфира сам диктует строки (Калибровки / Коммуникации с ником и датой дня) —
    # такой слот не разбираем и ни о чём не спрашиваем: «✅ надиктовано» в списке и в журнале.
    dictated = S.dictated_nicks(
        day,
        await asyncio.to_thread(google.tab_values, S.TAB_CALIBRATIONS),
        await asyncio.to_thread(google.tab_values, S.TAB_COMMUNICATIONS),
    )
    for sid in ids:
        row = sdb.get_slot(sid)
        if row["match"] == "ok" and row["nick"] and row["nick"].strip().lstrip("@").lower() in dictated:
            sdb.close_dictated(dkey, row["nick"])
    to_journal = {sid for sid in ids if sdb.get_slot(sid)["status"] == "dictated"
                  and (sdb.get_slot(sid)["time_msk"], _participant_key(sdb.get_slot(sid))) not in journal}
    if to_journal:
        await _journal_finished(day, to_journal, "надиктовано")

    # Слот, которого больше нет в таблице эфиров (ячейку поправили — «Яна, Ксения» стали двумя слотами),
    # пустой и не разобранный — убираем, чтобы не висел ❓ в списках и напоминаниях.
    sdb.drop_stale_slots(dkey, keep=set(ids))
    rows = [sdb.get_slot(i) for i in ids]
    by_index = {i: r for i, r in enumerate(rows)}

    transcripts = await asyncio.to_thread(google.transcripts, day)
    # Zoom: облачные расшифровки за тот же день (если ключи заданы). Телемост остаётся для старых записей.
    # Записи других тренеров с той же ссылки (эфиры Гульназ, Яны, Тани) сюда не идут — их пишет trainers_job.
    day_all = S.slots_for_day(slots_all, day)
    zoom_own = [t for t in await asyncio.to_thread(zoom.transcripts, day)
                if not T.is_other_trainer(t, day_all, SECRETARY_TRAINER)]
    transcripts = sorted(transcripts + zoom_own, key=lambda t: t.start_th)
    who_of = _speaker_matcher(slots, by_index, participants)
    assigned = S.assign_transcripts(slots, transcripts, who_of=who_of, staff=_speaker_staff)
    got = {}  # файл записи → слоты, которым достался кусок
    for idx, pieces in assigned.items():
        slot = by_index[idx]
        for piece in pieces:
            got.setdefault(piece.transcript.file, set()).add(slot["id"])
            meta = {"shared_with": [f"{o.name} {o.hhmm}" for o in piece.shared_with], "file_start": piece.transcript.start_th.isoformat()}
            if slot["status"] not in sdb.FINAL_STATUSES and sdb.put_material(slot["id"], "запись", piece.transcript.file, piece.text, meta):
                _mark_new_material(slot["id"])
    # Запись переделили (узнали говорящего) — у слотов, которым она больше не досталась, старый кусок убираем.
    for tr in transcripts:
        for r in rows:
            if r["id"] not in got.get(tr.file, set()) and r["status"] not in sdb.FINAL_STATUSES:
                sdb.drop_material(r["id"], "запись", tr.file)
    _note_unknown_speakers(dkey, transcripts, slots, who_of)

    known = {S.norm(p.nick).lstrip("@") for p in participants if p.nick}
    rows = [sdb.get_slot(i) for i in ids]
    for post in sdb.chat_posts_of_day(dkey):
        hits = [slot for slot in rows if S.mentions(post["text"], slot["name"], _participant_for(slot, participants), known)]
        for slot in _one_slot_per_person(hits):
            if sdb.add_material(slot["id"], "чат", f"{post['chat_id']}:{post['msg_id']}", post["text"]):
                _mark_new_material(slot["id"])

    rows = [sdb.get_slot(i) for i in ids]
    logger.info("Секретарь %s: слотов %d, расшифровок %d", dkey, len(rows), len(transcripts))
    return rows, participants


def _speaker_matcher(slots: list[S.Slot], by_index: dict, participants: list[S.Participant]):
    """(индекс слота, подпись Zoom) → это участник этого слота. Сначала то, что владелец уже
    сказал кнопкой, потом похожесть подписи на имя из эфиров, имя/ник/персонажа из «Участников»."""
    def who_of(i: int, speaker: str) -> bool:
        row = by_index[i]
        rec = sdb.get_speaker(S.norm(speaker))
        if rec and rec["kind"] in ("trainer", "ignore"):
            return False
        if rec and rec["kind"] == "participant":
            return bool(
                (rec["nick"] and rec["nick"] == row["nick"])
                or (rec["part_row"] and rec["part_row"] == row["part_row"])
                or (rec["slot_name_norm"] and rec["slot_name_norm"] == S.norm(slots[i].name))
            )
        p = _participant_for(row, participants)
        names = [slots[i].name] + ([p.name, p.fields.get("персонаж", "")] if p else [])
        return S.speaker_matches(speaker, [n for n in names if n], p.nick if p else "")
    return who_of


def _speaker_staff(speaker: str) -> bool:
    rec = sdb.get_speaker(S.norm(speaker))
    return bool(rec and rec["kind"] in ("trainer", "ignore"))


def _note_unknown_speakers(dkey: str, transcripts: list[S.Transcript], slots: list[S.Slot], who_of) -> None:
    for tr in transcripts:
        for sp in S.speaker_plan(tr, slots, who_of, _speaker_staff).unknown:
            rec = sdb.get_speaker(S.norm(sp))
            if rec and rec["kind"] != "pending":
                continue
            sdb.note_unknown_speaker(S.norm(sp), sp, dkey, S.speaker_counts(tr.text)[sp])


async def _ask_speakers(bot, day: dt.date) -> None:
    """Неузнанные голоса записи Zoom — один вопрос на подпись: кто это из созвонов дня."""
    slots = sdb.slots_of_day(day.isoformat())
    for rec in sdb.speakers_to_ask(day.isoformat()):
        buttons = [[(f"{s['name']} {s['time_msk']}", f"sec:spk:{rec['id']}:{s['id']}")] for s in slots
                   if s["status"] not in sdb.FINAL_STATUSES]
        buttons.append([("Ведущий / тренер", f"sec:spk:{rec['id']}:t"), ("Не участник", f"sec:spk:{rec['id']}:x")])
        await _send(bot, f"🎙 В записи Zoom за {day:%d.%m} говорит «{rec['label']}» ({rec['lines']} реплик). Кто это?",
                    reply_markup=_kb(buttons))
        sdb.set_speaker(rec["id"], asked=1)


def _one_slot_per_person(slots: list) -> list:
    """У участника два слота за день (записался в 09:00, созвонился в 10:15) — пост идёт в тот,
    где есть запись, иначе в первый."""
    out, seen = [], {}
    for s in slots:
        key = s["part_row"] or None
        if key is None:
            out.append(s)
            continue
        has_rec = any(m["source"] == "запись" for m in sdb.materials_of_slot(s["id"]))
        if key not in seen:
            seen[key] = (len(out), has_rec)
            out.append(s)
        elif has_rec and not seen[key][1]:
            out[seen[key][0]] = s
            seen[key] = (seen[key][0], True)
    return out


def _mark_new_material(slot_id: int) -> None:
    slot = sdb.get_slot(slot_id)
    if slot["status"] in ("pending", "material", "extracted"):
        sdb.update_slot(slot_id, status="material")


def _sources(slot_id: int) -> list[str]:
    out = []
    for m in sdb.materials_of_slot(slot_id):
        out.append("блок" if m["source"] == "личка" and S.has_ready_block(m["text"]) else m["source"])
    return out


# ================================================================ разбор (Claude или готовый блок)

def _tz_doc() -> str:
    try:
        text = TZ_DOC_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    return text.split("## 4.", 1)[0]


SYSTEM_PROMPT = """Ты — секретарь школы психостоматологии. По материалам одного созвона тренера с участником готовишь строки для Google-таблицы «Участники психостоматологии» строго по ТЗ ниже.

Правила (обязательны):
1. Не угадывай. Если непонятно, кто сказал, какой зуб, какая точка, какое лицо — не заполняй, а задай вопрос Антону в «вопросы». Лучше пустая колонка и вопрос, чем выдумка.
2. Никаких имён, фамилий, телефонов, адресов и ников третьих лиц: у них только роль («мама», «начальник»). Роль — из списка ролей ниже, лицо — из списка лиц ниже.
3. Слова участника — дословно, мат и сырые слова как есть, без цензуры и пересказа.
4. Телесное и медицинское — только словами участника, без диагнозов.
5. Калибровка — связка точек: А и Б (часто АА) в одной строке; несколько вариантов Б с одним адресатом — отдельные строки.
6. Коммуникация — одна встреча участника с человеком, из-за которого болит зуб: фраза адресата, ответ из А, ответ из Б, лица. Если какого-то пути нет — строку всё равно дай, но задай вопрос.
7. Не повторяй калибровки, которые уже есть в таблице (последние даны ниже).
8. Если в одной записи несколько участников подряд, бери только часть этого участника (по времени его слота и по смыслу). Если граница не ясна — вопрос.
9. Если материал не про этого участника или созвона не было — пустые списки и вопрос.
10. Строку «Участники» давай, только если участника нет в таблице.

Главное — ИСТОРИЯ (лист «Коммуникации»): триггер — человек или группа, которые давят (папа, батя, начальник, мама), что он делает или говорит; реакции участника из точки А (деструктивные: подстроиться, уменьшиться, замереть, молчать, извиняться) и из точки Б (конструктивные: «стараться нельзя, триггерить» — кричать, называть, наступать, радоваться); и как триггер на это отвечает. Каждая отдельная история с триггером — отдельная строка «Коммуникации».
- адресат_роль — роль из списка; адресат_слово — как участник сам его зовёт («батя», «мамка»), это слово бот покажет Антону крупно;
- до_триггера — что участник делает или говорит ДО прихода триггера, завязка сценки: «гуляет по полю / Чё-то поныть хочется», «Ребята, хочу вам рассказать свой план». Это поведение, которое триггер потом давит, — не теряй его. Действие со строчной, реплика с заглавной, несколько — через « / ». Нет вводной — пусто;
- фраза_адресата — что триггер говорит или делает («приходит домой», «умничает»);
- ответ_А — реакция участника из точки А его словами; реакция_после_А — что триггер делает в ответ (если есть);
- ответ_Б — первая реакция из точки Б;
- продолжение_Б — дальнейшая перепалка после ответа из Б через « / », СТРОГО по очереди: триггер / участник / триггер / участник… Начинай с реакции триггера на ответ из Б («злится, краснеет, машет кулаком / подбегает: КИЯ — и по яйцам / в шоке, ему больно, но уже не злится / с криком «победа» бежит строить вигвам»). Если перепалка есть, реакция_после_Б оставь пустой — она уже первой репликой в продолжении; если перепалки нет — реакцию триггера пиши в реакция_после_Б.
- В продолжение_Б идут ТОЛЬКО реакции участника из точки Б (🟢, «(сн,т)») и ответы триггера на них. Реакции из точки А на поздних шагах («(с,нт)»: забиваюсь в угол, извиняюсь) в историю не идут — их можно дать калибровкой.
- История — одна строка «Коммуникации» на одного триггера: вся перепалка в продолжение_Б, не дроби её на несколько строк.
- Пиши коротко и живо, словами участника, в настоящем времени, как сценку: каждая реплика — одно действие или фраза.
- Сайт отличает действие от реплики по первой букве: действие — со строчной («приходит домой», «злится, краснеет, машет кулаком», «подбегает: КИЯ — и по яйцам»), прямая речь — с заглавной («Папа пришёл! Буду ещё больше бегать!»). Удар пиши словами «КИЯ»/«по яйцам», победу — «победа», шок и боль триггера — «в шоке», «больно», покраснение — «краснеет»: по ним сайт рисует сценку.

Как Антон пишет заметки в чате: «@ник 36» или «СПАСИБО (43)» — число это зуб FDI; 🔴 — точка А («стараться, нельзя триггерить»), 🟢 — точка Б («стараться нельзя, триггерить»); «(с,нт)» — реакция из А, «(сн,т)» — из Б; «в АА:» — точка АА; строки без значка между 🔴/🟢 — действия триггера. 🟣 и другие значки — не угадывай, что это за точка: спроси.

У калибровки: зуб — номер FDI, о котором калибровка (или «все»), пусто — подставится главный зуб; техника — ключ
из списка: """ + ", ".join(S.TECHNIQUES) + """. Если техника не из списка или не ясна — «уточнить».

Ответ — ТОЛЬКО JSON без текста вокруг:
{"калибровки": [{"дата": "ДД.ММ.ГГГГ", "название": "", "адресат_роль": "", "точка_А": "", "точка_АА": "", "точка_Б": "", "названия_точек": "", "источник": "", "достоверность": "", "на_сайт": "", "зуб": "", "техника": ""}],
 "коммуникации": [{"дата": "", "адресат_роль": "", "адресат_слово": "", "лицо_адресата": "", "фраза_адресата": "", "ответ_А": "", "лицо_после_А": "", "ответ_АА": "", "лицо_после_АА": "", "ответ_Б": "", "лицо_после_Б": "", "названия_точек": "", "портал": "", "зуб": "", "источник": "", "реакция_после_А": "", "реакция_после_Б": "", "продолжение_Б": "", "до_триггера": ""}],
 "участник": null,
 "вопросы": ["короткий вопрос Антону"]}
ник_tg, id и на_сайт у коммуникаций бот проставит сам. Вопросы — только то, без чего строку не заполнить: максимум 3, каждый одной фразой до 100 символов («Зуб 43 — это про батю?»). Не спрашивай, как оформлять — правила выше.

ТЗ таблицы участников:
"""


def _material_block(materials: list) -> str:
    parts = []
    for m in materials:
        label = {"запись": "Расшифровка записи созвона (время — Таиланд)", "чат": "Пост тренера в чате «Исцеление отношений»", "личка": "Прислал Антон"}.get(m["source"], m["source"])
        meta = sdb_json(m["meta"])
        extra = ""
        if meta.get("shared_with"):
            extra = f" — в этой же записи, возможно, созвоны: {', '.join(meta['shared_with'])}; бери только часть этого участника"
        parts.append(f"### {label}{extra}\n{m['text']}")
    return "\n\n".join(parts)


def sdb_json(raw) -> dict:
    try:
        return json.loads(raw or "{}")
    except ValueError:
        return {}


def _ready_questions(text: str) -> list[str]:
    out, on = [], False
    for line in text.splitlines():
        if "вопросы антону" in line.lower():
            on = True
            continue
        if on:
            m = re.match(r"^\s*(?:[-•*]|\d+[.)])\s*(.+)$", line)
            if m:
                out.append(m.group(1).strip())
    return out


async def extract_slot(slot_id: int, participants: list[S.Participant] | None = None) -> S.Extraction:
    slot = sdb.get_slot(slot_id)
    day = dt.date.fromisoformat(slot["day"])
    if participants is None:
        participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    participant = _participant_for(slot, participants)
    materials = sdb.materials_of_slot(slot_id)
    headers = await asyncio.to_thread(google.headers)

    ready = [m for m in materials if m["source"] == "личка" and S.parse_ready_block(m["text"], headers)]
    if ready:
        data = {"калибровки": [], "коммуникации": [], "участник": None, "вопросы": []}
        for m in ready:
            parsed = S.parse_ready_block(m["text"], headers)
            data["калибровки"] += parsed.get(S.TAB_CALIBRATIONS, [])
            data["коммуникации"] += parsed.get(S.TAB_COMMUNICATIONS, [])
            if parsed.get(S.TAB_PARTICIPANTS):
                data["участник"] = parsed[S.TAB_PARTICIPANTS][0]
            data["вопросы"] += _ready_questions(m["text"])
        ex = S.build_extraction(data, day, participant, "Claude-чат")
    else:
        faces, roles = await asyncio.to_thread(google.faces_roles)
        recent = []
        if participant:
            _, cal = S.records_from_values(await asyncio.to_thread(google.tab_values, S.TAB_CALIBRATIONS, 120))
            recent = [f for _, f in cal if f.get("ник_tg", "").strip() == participant.nick][-10:]
        answered = [q for q in sdb.questions_of_slot(slot_id) if q["answer"]]
        user = [
            f"Дата созвона: {S.fmt_date(day)}, время слота: {slot['time_msk']} по Москве "
            f"({(dt.datetime.combine(day, dt.time.fromisoformat(slot['time_msk'])) + S.TH_MINUS_MSK):%H:%M} по Таиланду), 15 минут.",
            f"Участник в таблице эфиров: {slot['name']}",
            "Строка участника из листа «Участники»: " + (
                "\n" + "\n".join(f"{k}: {v}" for k, v in participant.fields.items() if v) if participant
                else "нет в таблице (новый участник или не сопоставлен)"
            ),
            "Последние калибровки участника:\n" + (
                "\n".join(" | ".join(f"{k}: {v}" for k, v in r.items() if v) for r in recent) or "нет"
            ),
            "Лица (лист «Лица»): " + ", ".join(faces),
            "Роли (лист «Роли»): " + ", ".join(roles),
            "Материалы:\n\n" + _material_block(materials),
        ]
        if answered:
            user.append("Ответы Антона на прошлые вопросы (учесть в строках):\n" + "\n".join(f"— {q['text']} → {q['answer']}" for q in answered))
        raw = await llm._ask(SYSTEM_PROMPT + _tz_doc(), "\n\n".join(user), MODEL_SONNET, max_tokens=6000)
        try:
            data = S.parse_llm_json(raw)
        except ValueError:
            logger.warning("Секретарь: слот %s — ответ Claude не JSON", slot_id)
            data = {"вопросы": ["Не смог разобрать материал автоматически — пришли заметки текстом или блок «Строки для таблицы»."]}
        ex = S.build_extraction(data, day, participant, "созвон")

    drafts = [(S.TAB_CALIBRATIONS, r) for r in ex.calibrations] + [(S.TAB_COMMUNICATIONS, r) for r in ex.communications]
    if ex.participant_row:
        drafts.insert(0, (S.TAB_PARTICIPANTS, ex.participant_row))
    if participant and participant.nick:
        try:
            portrait, pq = await _build_portrait(participant, materials, ex, participants)
        except Exception:  # noqa: BLE001 — без портрета история всё равно уходит Антону
            logger.exception("Секретарь: портрет для слота %s не собрался", slot_id)
            portrait, pq = None, []
        if portrait:
            drafts.append((S.TAB_CARDS, portrait))
        ex.questions = pq + ex.questions
    ex.questions = ex.questions[:S.MAX_QUESTIONS]
    sdb.replace_drafts(slot_id, drafts)
    sdb.replace_questions(slot_id, ex.questions)
    sdb.update_slot(slot_id, status="extracted", report_msg_id=None)
    logger.info("Секретарь: слот %s разобран: калибровок %d, коммуникаций %d, вопросов %d",
                slot_id, len(ex.calibrations), len(ex.communications), len(ex.questions))
    return ex


PORTRAIT_PROMPT = """Ты пишешь «Портрет зуба» для карточки участника школы психостоматологии — текст, который человек
читает о себе на сайте и за который готов платить. Это не список успехов и не пересказ созвона, а синтез:
что за зуб, как через него живёт напряжение (триггер, точка А — как сейчас, точка Б — куда идёт), кто его
давит (альфа-жертвы, спарринг-партнёры, роли), какие стычки и атаки уже были, что меняется.

Правила:
- 1–3 абзаца, каждый до 1200 символов, абзацы разделяй пустой строкой. Живой, точный, тёплый и честный язык,
  без канцелярита и диагнозов; можно жёстко и смешно, как говорит тренер.
- НИКАКИХ имён, фамилий, ников и контактов — ни участника, ни других людей. Только роли: мама, папа, муж,
  начальник, подруга. Сам участник — «он»/«она» или «человек с этим зубом».
- Опирайся только на данные ниже, не выдумывай факты. Номер зуба FDI можно называть.
- Если есть прошлый портрет — обнови его целиком с учётом нового, не дописывай хвост.
Ответ — только текст портрета, без заголовка и пояснений."""


def _fetch_attacks() -> list[dict]:
    import urllib.request
    try:
        with urllib.request.urlopen("https://psyteeth.github.io/psylive/data/attacks.json", timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        logger.warning("Секретарь: attacks.json не прочитан")
        return []


async def _build_portrait(participant: S.Participant, materials: list, ex: S.Extraction,
                          participants: list[S.Participant]) -> tuple[dict | None, list[str]]:
    """Портрет зуба по всему, что есть о человеке. Возвращает черновик для «Карточек» и вопросы."""
    nick = participant.nick
    cards_values = await asyncio.to_thread(google.cards)
    if not cards_values:
        return None, []
    cards = S.card_fields(cards_values, nick)
    tooth = (cards[0].get("зуб") if cards else "") or participant.fields.get("главный_зуб", "").strip() \
        or next((c.get("зуб", "").split(",")[0].strip() for c in ex.communications if c.get("зуб")), "")
    _, comms = S.records_from_values(await asyncio.to_thread(google.tab_values, S.TAB_COMMUNICATIONS, 120))
    _, cals = S.records_from_values(await asyncio.to_thread(google.tab_values, S.TAB_CALIBRATIONS, 120))
    mine_c = [f for _, f in comms if f.get("ник_tg", "").strip() == nick][-15:]
    mine_k = [f for _, f in cals if f.get("ник_tg", "").strip() == nick][-25:]
    persona = participant.fields.get("персонаж", "").strip()
    attacks = [a for a in await asyncio.to_thread(_fetch_attacks) if persona and a.get("who") == persona]
    old = next((c.get(k, "") for c in cards for k in S.PORTRAIT_KEYS if c.get(k)), "")
    def rows(rs, skip=("ник_tg", "id", "дата", "источник", "на_сайт", "достоверность")):
        return "\n".join(" | ".join(f"{k}: {v}" for k, v in r.items() if v and k not in skip) for r in rs) or "нет"
    mats = "\n\n".join(f"### {m['source']}\n{m['text']}" for m in materials)[:40000]
    user = "\n\n".join([
        "Строка из «Участники»: " + rows([{k: v for k, v in participant.fields.items() if k not in ("имя", "ник_tg", "персонаж")}]),
        "Карточки (по зубам): " + rows(cards, skip=("ник_tg",) + S.PORTRAIT_KEYS),
        "Стычки (лист «Коммуникации»): " + rows(mine_c + ex.communications),
        "Калибровки: " + rows(mine_k + ex.calibrations),
        "Атаки (с сайта): " + rows([{k: v for k, v in a.items() if k != "who"} for a in attacks]),
        "Прошлый портрет: " + (old or "нет"),
        "Материалы нового созвона:\n" + mats,
    ])
    text = S.finalize_portrait(await llm._ask(PORTRAIT_PROMPT, user, MODEL_SONNET, max_tokens=3000))
    if not text:
        return None, []
    # механических вопросов («похоже на имя», «карточки нет — заведу») Антону не шлём:
    # имена сайт и так выкидывает, карточка заводится при «Добавить».
    return {"ник_tg": nick, "зуб": tooth, "портрет_зуба": text}, []


async def process_pending(day: dt.date, participants=None) -> int:
    n = 0
    for slot in sdb.slots_of_day(day.isoformat()):
        # неоднозначное сопоставление ждёт выбора Антона — иначе Claude примет участника за нового
        if slot["status"] == "material" and slot["match"] != "ambiguous":
            try:
                await extract_slot(slot["id"], participants)
                n += 1
            except Exception:  # noqa: BLE001
                logger.exception("Секретарь: разбор слота %s упал", slot["id"])
    return n


# ================================================================ сообщения Антону

def _kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row] for row in rows])


async def _send(bot, text: str, reply_markup=None):
    parts = S.split_message(text)
    msg = None
    for i, part in enumerate(parts):
        msg = await bot.send_message(
            chat_id=ADMIN_CHAT_ID, text=part, reply_markup=reply_markup if i == len(parts) - 1 else None
        )
    return msg


def _current_ids(day: dt.date, slot_rows: list | None) -> list[int]:
    return [r["id"] for r in (slot_rows if slot_rows is not None else sdb.slots_of_day(day.isoformat()))]


def _day_items(day: dt.date, slot_rows: list, participants: list[S.Participant]) -> list[S.DayItem]:
    """Три отметки на участника: 🎙 запись (совпала ли с расписанием), 💬 заметка, 📖 история."""
    items = []
    for s in slot_rows:
        p = _participant_for(s, participants)
        mats = sdb.materials_of_slot(s["id"])
        rec = ""
        for m in (x for x in mats if x["source"] == "запись"):
            label = S.parse_recording_name(m["ref"])[1]
            own = S.count_mentions(m["text"], s["name"], p)
            others = {
                o["name"]: S.count_mentions(m["text"], o["name"], _participant_for(o, participants))
                for o in slot_rows if o["id"] != s["id"]
            }
            state = S.recording_state(own, others, bool(label) and S._label_mentions(label, s["name"]))
            rec = "other" if state == "other" and rec != "ok" else "ok"
        comms = [sdb.draft_row(d) for d in sdb.drafts_of_slot(s["id"], None)
                 if d["sheet"] == S.TAB_COMMUNICATIONS and d["status"] in ("pending", "added")]
        name = s["name"] + (" (нет в «Участниках»)" if s["match"] == "none" else "")
        items.append(S.DayItem(
            name=name, hhmm=s["time_msk"], rec=rec,
            note=any(m["source"] in ("чат", "личка") for m in mats),
            story=S.story_state(comms), status=s["status"],
        ))
    return items


async def send_day_list(bot, day: dt.date, slot_rows: list, participants: list[S.Participant] | None = None) -> None:
    if participants is None:
        participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    msg = await _send(bot, S.day_list_text(day, _day_items(day, slot_rows, participants)))
    sdb.update_day(day.isoformat(), list_msg_id=msg.message_id)

    for s in slot_rows:
        if s["match"] == "ambiguous" and not s["msg_id"]:
            cands = S.match_participant(s["name"], participants).candidates[:6]
            buttons = [[(f"{p.name} {p.nick}".strip(), f"sec:pick:{s['id']}:{p.row}")] for p in cands]
            buttons.append([("Нет в таблице", f"sec:pick:{s['id']}:0")])
            m = await _send(bot, f"Кто это: «{s['name']}» {s['time_msk']}? Несколько похожих в листе «Участники».", reply_markup=_kb(buttons))
            sdb.update_slot(s["id"], msg_id=m.message_id)
        # отдельное сообщение — только тем, по кому совсем ничего нет: на него отвечают заметкой
        if s["status"] == "pending" and not _sources(s["id"]) and not s["msg_id"]:
            m = await _send(
                bot,
                f"{s['name']} {s['time_msk']} — ничего нет. Ответь на это сообщение заметкой.",
                reply_markup=_kb([[("Не было созвона", f"sec:nocall:{s['id']}"), ("Пропустить", f"sec:skip:{s['id']}")]]),
            )
            sdb.update_slot(s["id"], msg_id=m.message_id)


async def send_summary(bot, day: dt.date, participants: list[S.Participant] | None = None) -> int:
    """По одному сообщению на участника — история в формате Антона («ПО СЕРЕГЕ»), до трёх вопросов
    внутри и кнопки «Добавить / Изменить / Не добавлять». Уже показанные не повторяются: после
    пересборки слота (ответ Антона) report_msg_id сбрасывается и история приходит заново."""
    if participants is None:
        participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    dkey = day.isoformat()
    sent = 0
    for s in sdb.slots_of_day(dkey):
        drafts = sdb.drafts_of_slot(s["id"])
        if not drafts or s["report_msg_id"]:
            continue
        p = _participant_for(s, participants)
        com = [sdb.draft_row(d) for d in drafts if d["sheet"] == S.TAB_COMMUNICATIONS]
        cal = sum(1 for d in drafts if d["sheet"] == S.TAB_CALIBRATIONS)
        qs = [q["text"] for q in sdb.questions_of_slot(s["id"], open_only=True)]
        gender = (p.fields.get("пол") if p else "") or ""
        portrait = next((sdb.draft_row(d).get("портрет_зуба", "") for d in drafts if d["sheet"] == S.TAB_CARDS), "")
        text = (f"По {S.dative(s['name'], gender)} ты ничего не говорил — вот что нашёл в записи.\n\n"
                + S.story_text(s["name"], gender, com, cal, qs, portrait))
        m = await _send(bot, text, reply_markup=_kb([[
            ("Добавить", f"sec:sadd:{s['id']}"), ("Изменить", f"sec:sedit:{s['id']}"), ("Не добавлять", f"sec:sdrop:{s['id']}"),
        ]]))
        sdb.update_slot(s["id"], report_msg_id=m.message_id)
        sent += 1
    if sent > 1:
        await _send(bot, f"Историй на проверку: {sent}.", reply_markup=_kb([[
            ("Добавить всё", f"sec:all:{dkey}"), ("Не добавлять", f"sec:none:{dkey}"),
        ]]))
    return sent


async def run_day(bot, day: dt.date, until_msk: dt.time | None, job_queue=None) -> None:
    async with _lock:
        first = sdb.get_day(day.isoformat()) is None or not sdb.get_day(day.isoformat())["list_msg_id"]
        try:
            rows, participants = await refresh_day(day, until_msk)
        except Exception as e:  # noqa: BLE001
            logger.exception("Секретарь: не смог собрать день %s", day)
            await _send(bot, f"Секретарь: не смог прочитать таблицы ({type(e).__name__}: {str(e)[:200]}).")
            return
        if not rows:
            await _send(bot, f"Секретарь: в таблице эфиров на {day:%d.%m} созвонов нет.")
            return
        await _ask_speakers(bot, day)
        # сначала разбор — чтобы в списке уже стояли отметки 📖
        await process_pending(day, participants)
        rows = [sdb.get_slot(r["id"]) for r in rows]
        await send_day_list(bot, day, rows, participants)
        await send_summary(bot, day, participants)
    if first and job_queue is not None:
        job_queue.run_once(remind_job, when=dt.timedelta(hours=SECRETARY_REMIND_HOURS), data=day.isoformat(), name=f"sec_remind_{day}")


def _open_items(day: dt.date) -> tuple[list, int]:
    slots = sdb.slots_of_day(day.isoformat())
    waiting = [s for s in slots if s["status"] == "pending"]
    pending_rows = len(sdb.drafts_of_day(day.isoformat()))
    return waiting, pending_rows


# ================================================================ задачи по расписанию

async def daily_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    day = S.today_th(now)
    await run_day(context.bot, day, now.astimezone(S.TZ_MSK).time().replace(tzinfo=None), context.job_queue)


async def remind_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    day = dt.date.fromisoformat(context.job.data)
    rec = sdb.get_day(day.isoformat())
    if not rec or rec["reminded_3h"]:
        return
    async with _lock:
        try:
            _, participants = await refresh_day(day, None)  # могли догрузиться расшифровки
            if await process_pending(day, participants):
                await send_summary(context.bot, day)
        except Exception:  # noqa: BLE001
            logger.exception("Секретарь: обновление перед напоминанием упало")
    waiting, _ = _open_items(day)
    if waiting:
        await _send(context.bot, "Напоминаю: по этим созвонам ничего нет — " + ", ".join(f"{s['name']} {s['time_msk']}" for s in waiting)
                    + ".\nОтветь на сообщение с именем: заметки, блок из Claude-чата или «не было».")
    sdb.update_day(day.isoformat(), reminded_3h=1)


async def morning_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    day = S.today_th() - dt.timedelta(days=1)
    rec = sdb.get_day(day.isoformat())
    if not rec or rec["reminded_morning"]:
        return
    waiting, pending_rows = _open_items(day)
    if waiting or pending_rows:
        parts = []
        if waiting:
            parts.append(f"без материала: {len(waiting)}")
        if pending_rows:
            parts.append(f"строк ждут решения: {pending_rows}")
        await _send(context.bot, f"Вчерашний день ({day:%d.%m}) не закрыт — {', '.join(parts)}. "
                    f"Ответь на сообщения ❓ или нажми кнопки в сводке. Повторить сводку: /secretary {day:%d.%m}")
    sdb.update_day(day.isoformat(), reminded_morning=1)


# ================================================================ запись в таблицу

def _slot_transcript(slot_id: int, nick: str) -> str:
    """Кусок записи Zoom этого слота для столбца «расшифровка» (подписи: «Тренер», @ники)."""
    slot = sdb.get_slot(slot_id)
    day = dt.date.fromisoformat(slot["day"])
    parts = []
    for m in sdb.materials_of_slot(slot_id):
        if m["source"] != "запись":
            continue
        others = [(o["nick"] or "", om["text"]) for o in sdb.slots_of_day(slot["day"]) if o["id"] != slot_id
                  for om in sdb.materials_of_slot(o["id"]) if om["source"] == "запись" and om["ref"] == m["ref"]]
        names = S.transcript_names(m["text"], others, nick, _speaker_staff)
        parts.append(S.transcript_cell(day, m["text"], names))
    return "\n\n".join(p for p in parts if p)[:S.TRANSCRIPT_CELL_MAX]


async def _write_drafts(day: dt.date, drafts: list) -> tuple[int, int, int]:
    """Пишет черновики в листы; по каждому слоту, у которого больше нет черновиков, — строка журнала."""
    journal = await asyncio.to_thread(google.journal, day)
    by_tab: dict[str, list] = {}
    skipped_dupes = []
    for d in drafts:
        slot = sdb.get_slot(d["slot_id"])
        if journal.get((slot["time_msk"], _participant_key(slot))) == "добавлено":  # уже писали этот созвон
            skipped_dupes.append(d)
            continue
        by_tab.setdefault(d["sheet"], []).append(d)
    counts = {S.TAB_CALIBRATIONS: 0, S.TAB_COMMUNICATIONS: 0, S.TAB_PARTICIPANTS: 0}
    cards = by_tab.get(S.TAB_CARDS, [])
    if cards:
        await asyncio.to_thread(google.write_portraits, [sdb.draft_row(d) for d in cards])
        for d in cards:
            sdb.update_draft(d["id"], status="added")
    for tab in (S.TAB_PARTICIPANTS, S.TAB_CALIBRATIONS, S.TAB_COMMUNICATIONS):
        items = by_tab.get(tab, [])
        if not items:
            continue
        rows = [sdb.draft_row(d) for d in items]
        if tab == S.TAB_CALIBRATIONS:
            for d, r in zip(items, rows):
                if not str(r.get("расшифровка") or "").strip():
                    r["расшифровка"] = _slot_transcript(d["slot_id"], r.get("ник_tg", ""))
        await asyncio.to_thread(google.append_rows, tab, rows)
        for d in items:
            sdb.update_draft(d["id"], status="added")
        counts[tab] = len(items)
    for d in skipped_dupes:
        sdb.update_draft(d["id"], status="skipped")
    await _journal_finished(day, {d["slot_id"] for d in drafts})
    return counts[S.TAB_CALIBRATIONS], counts[S.TAB_COMMUNICATIONS], counts[S.TAB_PARTICIPANTS]


async def _journal_finished(day: dt.date, slot_ids: set[int], status_override: str | None = None) -> None:
    rows = []
    stamp = dt.datetime.now(S.TZ_TH).strftime("%d.%m.%Y %H:%M")
    for sid in sorted(slot_ids):
        if sdb.drafts_of_slot(sid, "pending"):
            continue
        slot = sdb.get_slot(sid)
        done = sdb.drafts_of_slot(sid, "added")
        cal = sum(1 for d in done if d["sheet"] == S.TAB_CALIBRATIONS)
        com = sum(1 for d in done if d["sheet"] == S.TAB_COMMUNICATIONS)
        prow = "да" if any(d["sheet"] == S.TAB_PARTICIPANTS for d in done) else ""
        if status_override:
            status, new_status = status_override, {"не добавлять": "declined", "не было": "no_call", "пропущено": "skipped",
                                                   "надиктовано": "dictated"}[status_override]
        elif done:
            status, new_status = "добавлено", "added"
        else:
            status, new_status = "не добавлять", "declined"
        sdb.update_slot(sid, status=new_status)
        sources = ", ".join(dict.fromkeys(S.SOURCE_LABELS.get(s, s) for s in _sources(sid)))
        rows.append([S.fmt_date(day), slot["time_msk"], _participant_key(slot), sources, cal, com, prow, status, stamp])
    await asyncio.to_thread(google.journal_append, rows)


# ================================================================ кнопки

async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(update):
        await query.answer()
        raise ApplicationHandlerStop
    await query.answer()
    parts = query.data.split(":")
    action = parts[1]
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    bot = context.bot

    if action in ("nocall", "skip"):
        sid = int(parts[2])
        slot = sdb.get_slot(sid)
        label = "не было" if action == "nocall" else "пропущено"
        sdb.replace_drafts(sid, [])
        await _journal_finished(dt.date.fromisoformat(slot["day"]), {sid}, status_override=label)
        await query.message.reply_text(f"{slot['name']} {slot['time_msk']} — {label}.")

    elif action == "pick":
        sid, row = int(parts[2]), int(parts[3])
        slot = sdb.get_slot(sid)
        if row == 0:
            sdb.update_slot(sid, match="none", nick="", part_row=None)
            sdb.set_alias(S.norm(slot["name"]), None, "")
            await query.message.reply_text("Ок, считаю новым участником.")
        else:
            participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
            p = next((x for x in participants if x.row == row), None)
            if p is None:
                await query.message.reply_text("Эта строка в «Участниках» уже другая — запусти /secretary ещё раз.")
                raise ApplicationHandlerStop
            sdb.update_slot(sid, match="ok", nick=p.nick, part_row=p.row)
            sdb.set_alias(S.norm(slot["name"]), p.row, p.nick)
            await query.message.reply_text(f"Запомнил: «{slot['name']}» — это {p.label}.")
        if sdb.materials_of_slot(sid) and slot["status"] not in sdb.FINAL_STATUSES:
            sdb.update_slot(sid, status="material")
            await process_pending(dt.date.fromisoformat(slot["day"]))
            await send_summary(bot, dt.date.fromisoformat(slot["day"]))

    elif action == "spk":
        rec = sdb.get_speaker_by_id(int(parts[2]))
        if rec is None:
            raise ApplicationHandlerStop
        day = dt.date.fromisoformat(rec["day"])
        if parts[3] in ("t", "x"):
            sdb.set_speaker(rec["id"], kind="trainer" if parts[3] == "t" else "ignore")
            await query.message.reply_text(f"Запомнил: «{rec['label']}» — {'ведущий' if parts[3] == 't' else 'не участник'}.")
        else:
            slot = sdb.get_slot(int(parts[3]))
            sdb.set_speaker(rec["id"], kind="participant", part_row=slot["part_row"], nick=slot["nick"] or "",
                            slot_name_norm=S.norm(slot["name"]))
            await query.message.reply_text(f"Запомнил: «{rec['label']}» в Zoom — это {slot['name']}. Переделяю запись.")
        async with _lock:
            _, participants = await refresh_day(day, None)
            if await process_pending(day, participants):
                await send_summary(bot, day, participants)

    elif action == "inbox":
        iid, sid = int(parts[2]), int(parts[3])
        item = sdb.get_inbox(iid)
        if sid == 0:
            await query.message.reply_text("Ок, не привязываю.")
        else:
            await _attach_material(bot, sid, f"inbox:{iid}", item["text"])
            sdb.assign_inbox(iid, sid)

    elif action in ("all", "each", "none"):
        day = dt.date.fromisoformat(parts[2])
        drafts = sdb.drafts_of_day(day.isoformat())
        if not drafts:
            await query.message.reply_text("Нечего добавлять — всё уже решено.")
        elif action == "all":
            async with _lock:
                cal, com, prt = await _write_drafts(day, drafts)
            extra = f", участников: {prt}" if prt else ""
            await query.message.reply_text(f"Добавил: калибровок {cal}, коммуникаций {com}{extra}.")
        elif action == "none":
            for d in drafts:
                sdb.update_draft(d["id"], status="skipped")
            await _journal_finished(day, {d["slot_id"] for d in drafts})
            await query.message.reply_text("Ничего не добавляю. Отметил в журнале.")
        else:
            for d in drafts:
                await _send_draft(bot, d)

    elif action in ("sadd", "sedit", "sdrop"):
        sid = int(parts[2])
        slot = sdb.get_slot(sid)
        day = dt.date.fromisoformat(slot["day"])
        drafts = sdb.drafts_of_slot(sid)
        if action == "sedit":
            await query.message.reply_text("Ответь на сообщение с историей: что поправить — словами. Пересоберу.")
        elif not drafts:
            await query.message.reply_text("Эта история уже решена.")
        elif action == "sadd":
            async with _lock:
                cal, com, prt = await _write_drafts(day, drafts)
            await query.message.reply_text(f"Добавил {slot['name']}: коммуникаций {com}, калибровок {cal}.")
        else:
            for d in drafts:
                sdb.update_draft(d["id"], status="skipped")
            await _journal_finished(day, {sid})
            await query.message.reply_text(f"{slot['name']}: не добавляю.")

    elif action in ("add", "edit", "drop"):
        draft = sdb.get_draft(int(parts[2]))
        if not draft or draft["status"] != "pending":
            await query.message.reply_text("Эта строка уже решена.")
            raise ApplicationHandlerStop
        day = dt.date.fromisoformat(sdb.get_slot(draft["slot_id"])["day"])
        if action == "add":
            async with _lock:
                await _write_drafts(day, [draft])
            await query.message.reply_text("Добавил.")
        elif action == "drop":
            sdb.update_draft(draft["id"], status="skipped")
            await _journal_finished(day, {draft["slot_id"]})
            await query.message.reply_text("Не добавляю.")
        else:
            m = await query.message.reply_text(
                "Ответь на это сообщение: что поменять (словами) или исправленную строку целиком (через табуляцию, в порядке колонок листа)."
            )
            sdb.update_draft(draft["id"], msg_id=m.message_id)
    raise ApplicationHandlerStop


async def _send_draft(bot, draft) -> None:
    slot = sdb.get_slot(draft["slot_id"])
    text = f"{slot['name']} {slot['time_msk']}\n" + S.draft_preview(draft["sheet"], sdb.draft_row(draft))
    m = await _send(bot, text, reply_markup=_kb([[
        ("Добавить", f"sec:add:{draft['id']}"), ("Изменить", f"sec:edit:{draft['id']}"), ("Не добавлять", f"sec:drop:{draft['id']}"),
    ]]))
    sdb.update_draft(draft["id"], msg_id=m.message_id)


# ================================================================ сообщения Антона

_NO_CALL_RE = re.compile(r"^\s*(не было|не был|не была|не состоялся|отмена|отменили)\W*$", re.I)


async def _attach_material(bot, slot_id: int, ref: str, text: str) -> None:
    slot = sdb.get_slot(slot_id)
    day = dt.date.fromisoformat(slot["day"])
    if _NO_CALL_RE.match(text):
        sdb.replace_drafts(slot_id, [])
        await _journal_finished(day, {slot_id}, status_override="не было")
        await _send(bot, f"{slot['name']} {slot['time_msk']} — отметил «не было».")
        return
    if slot["status"] in ("added", "declined"):
        await _send(bot, f"По {slot['name']} {slot['time_msk']} строки уже решены — добавил материал, но заново не разбираю.")
        sdb.add_material(slot_id, "личка", ref, text)
        return
    sdb.add_material(slot_id, "личка", ref, text)
    sdb.update_slot(slot_id, status="material")
    await _send(bot, f"Записал к {slot['name']} {slot['time_msk']}. Разбираю…")
    async with _lock:
        await process_pending(day)
    await send_summary(bot, day)


async def _correct_slot(bot, slot, text: str) -> None:
    """Ответ Антона на историю: закрывает открытые вопросы и идёт в разбор как поправка."""
    if slot["status"] in ("added", "declined"):
        await _send(bot, f"{slot['name']}: строки уже решены — поправь в таблице руками.")
        return
    open_q = sdb.questions_of_slot(slot["id"], open_only=True)
    for q in open_q:
        sdb.update_question(q["id"], answer=text)
    if not open_q:
        sdb.add_answer(slot["id"], "Поправка Антона к истории", text)
    sdb.update_slot(slot["id"], status="material")
    await _send(bot, f"{slot['name']}: пересобираю с твоей поправкой…")
    day = dt.date.fromisoformat(slot["day"])
    async with _lock:
        await process_pending(day)
    await send_summary(bot, day)


def _latest_day() -> dt.date | None:
    from bot.db import get_conn
    with get_conn() as conn:
        row = conn.execute("SELECT day FROM sec_days ORDER BY day DESC LIMIT 1").fetchone()
    return dt.date.fromisoformat(row["day"]) if row else None


async def admin_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Личка Антона. Перехватывается только то, что адресовано секретарю: ответ на его сообщение,
    пересылка или блок «Строки для таблицы». Остальное идёт дальше — в обычные ветки бота."""
    msg = update.effective_message
    text = (msg.text or msg.caption or "").strip()
    if not text:
        return
    bot = context.bot
    reply = msg.reply_to_message
    if reply is not None:
        rid = reply.message_id
        q = sdb.question_by_msg(rid)
        if q:
            sdb.update_question(q["id"], answer=text)
            slot = sdb.get_slot(q["slot_id"])
            if slot["status"] in ("added", "declined"):
                await msg.reply_text("Записал ответ, но строки по этому созвону уже решены — поправь в таблице руками.")
            else:
                sdb.update_slot(slot["id"], status="material")
                await msg.reply_text("Спасибо, учитываю. Пересобираю строки…")
                async with _lock:
                    await process_pending(dt.date.fromisoformat(slot["day"]))
                await send_summary(bot, dt.date.fromisoformat(slot["day"]))
            raise ApplicationHandlerStop
        rep = sdb.slot_by_report_msg(rid)
        if rep:
            await _correct_slot(bot, rep, text)
            raise ApplicationHandlerStop
        d = sdb.draft_by_msg(rid)
        if d and d["status"] == "pending":
            await _edit_draft(bot, d, text)
            raise ApplicationHandlerStop
        s = sdb.slot_by_msg(rid)
        if s:
            await _attach_material(bot, s["id"], f"msg:{msg.message_id}", text)
            raise ApplicationHandlerStop
        day_rec = sdb.day_by_list_msg(rid)
        if day_rec:
            await _route_inbox(bot, dt.date.fromisoformat(day_rec["day"]), msg.message_id, text)
            raise ApplicationHandlerStop
        return
    diag = D.parse_analyzer(text) if reply is None else None
    if diag and not sdb.diag_seen(diag.key):
        try:
            async with _lock:
                await onboard(bot, diag, "Анализатор")
        except Exception:  # noqa: BLE001
            logger.exception("Секретарь: не смог завести диагностику из Анализатора")
            await _send(bot, "Не смог записать диагностику в таблицу — посмотри лог.")
    if getattr(msg, "forward_origin", None) is not None or S.has_ready_block(text):
        day = _latest_day()
        if day is None:
            return  # секретарь ещё ни разу не запускался — пусть обрабатывает бот как обычно
        await _route_inbox(bot, day, msg.message_id, text)
        raise ApplicationHandlerStop


# ================================================================ новички после диагностики

def _site_names() -> list[str]:
    """Ники персонажей, которые сейчас на сайте (data/live.json); не прочитали — пусто."""
    import urllib.request
    try:
        with urllib.request.urlopen(D.LIVE_SITE + "data/live.json", timeout=10) as r:
            return [str(p.get("n") or "") for p in json.load(r).get("people", [])]
    except Exception:  # noqa: BLE001
        logger.warning("Секретарь: live.json не прочитан — свободный персонаж только по «Участникам»")
        return []


async def onboard(bot, d: "D.Diagnosis", source: str) -> str:
    """Одна диагностика → записи в таблицу + короткий отчёт Антону. Возвращает отчёт."""
    participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    cards = await asyncio.to_thread(google.cards)
    plan = D.plan(d, participants, cards, await asyncio.to_thread(_site_names))
    if plan.unknown_person:
        text = (f"🦷 Диагностика ({source}): «{plan.who_label}», зуб {d.tooth} — ника нет и в «Участниках» не нашёл. "
                "Не завожу. Перешли сообщение Анализатора с @ником — заведу.")
    else:
        await asyncio.to_thread(google.apply_onboarding, plan)
        parts = []
        if plan.participant_row:
            parts.append("завёл в «Участники» (после_диагностики, на сайт)")
        else:
            parts.append("уже в «Участниках», статус не трогаю")
        if plan.card_new:
            parts.append("новая карточка зуба")
        elif plan.card_fill:
            parts.append("в карточке дописал: " + ", ".join(plan.card_fill))
        else:
            parts.append("карточка зуба уже заполнена")
        text = f"🦷 Диагностика ({source}): {plan.who_label}, зуб {d.tooth} — " + "; ".join(parts) + "."
        link = D.card_link(plan.persona)
        text += (f"\nКарточка на сайте ({plan.persona}): {link}" + ("\n(появится после ближайшего обновления сайта, до часа)" if plan.participant_row else "")
                 if link else "\nСсылки на карточку нет: у человека в «Участниках» пустой «персонаж».")
    sdb.mark_diag([d.key])
    await _send(bot, text)
    logger.info("Секретарь: диагностика обработана (%s, новый=%s)", source, bool(plan.participant_row))
    return text


async def diagnostics_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Раз в час: новые строки таблицы диагностик. Первый запуск запоминает всё, что было до
    сегодняшнего дня, — старые диагностики заново не заводим."""
    try:
        rows = D.from_sheet(await asyncio.to_thread(google.diagnostics_values))
    except Exception:  # noqa: BLE001
        logger.exception("Секретарь: не прочитал таблицу диагностик")
        return
    if sdb.diag_count() == 0:
        today = S.today_th()
        old = [d.key for d in rows if (t := D.sheet_time(d.when)) is None or t.date() < today]
        sdb.mark_diag(old)
    for d in rows:
        if sdb.diag_seen(d.key):
            continue
        try:
            async with _lock:
                await onboard(context.bot, d, "таблица диагностик")
        except Exception:  # noqa: BLE001
            logger.exception("Секретарь: не смог завести диагностику из таблицы")


async def trainers_day(day: dt.date, bot=None) -> dict[str, int]:
    """Записи Zoom других тренеров за день → строки во вкладках «Тренер_<Имя>». Каждый кусок —
    один раз (ключ в sec_diag_seen с приставкой trainer:). Возвращает тренер → сколько строк.
    С bot (13.12, автор): через час после эфира без записи Zoom — вопрос автору; после разбора —
    короткий отчёт автору, кого разобрал (внести в карточки — по его слову)."""
    if not zoom.configured():
        return {}
    day_all = S.slots_for_day(await asyncio.to_thread(google.efiry, day), day)
    all_trs = await asyncio.to_thread(zoom.transcripts, day)
    if bot is not None and ADMIN_CHAT_ID:
        now_th = dt.datetime.now(S.TZ_TH).replace(tzinfo=None)
        for trainer, first, last in T.missing_efirs(day_all, all_trs, SECRETARY_TRAINER, now_th):
            key = f"trainer-miss:{day.isoformat()}:{trainer}:{first.hhmm}"
            if sdb.diag_seen(key):
                continue
            end = (dt.datetime.combine(day, last.time_msk) + dt.timedelta(minutes=S.SLOT_MINUTES)).strftime("%H:%M")
            await _send(bot, f"❓ Эфир {trainer.capitalize()} {S.fmt_date(day)} {first.hhmm}–{end} МСК стоит в таблице, "
                             f"а записи Zoom пока нет. Эфир был? Если перенесли или не было — напиши.")
            sdb.mark_diag([key])
    trs = [t for t in all_trs if T.is_other_trainer(t, day_all, SECRETARY_TRAINER)]
    if not trs:
        return {}
    who: dict[str, list[str]] = {}
    participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS, 300))
    written: dict[str, int] = {}
    for tr in trs:
        trainer = T.trainer_of(tr, day_all)
        slots = [s for s in day_all if s.trainer == trainer]
        rows, keys = [], []
        for piece in T.pieces(tr, slots):
            key = "trainer:" + piece.key
            if sdb.diag_seen(key) or len(piece.text) < 300:
                continue
            participant = T.find_participant(piece.who, participants)
            try:
                raw = await llm._ask(T.SYSTEM_PROMPT, f"Тренер: {trainer.capitalize()}\n\n{piece.text}", MODEL_SONNET, max_tokens=1500)
                data = S.parse_llm_json(raw)
            except Exception:  # noqa: BLE001
                logger.exception("Тренеры: не разобрал кусок записи (%s)", trainer)
                continue
            row = T.row_for(piece, data, participant, tr)
            rows.append(row)
            keys.append(key)
        if rows:
            await asyncio.to_thread(google.append_trainer_rows, trainer, rows)
            sdb.mark_diag(keys)
            written[trainer] = written.get(trainer, 0) + len(rows)
            who.setdefault(trainer, []).extend(r.get("ник_tg") or r.get("участник") or "?" for r in rows)
    if written:
        logger.info("Тренеры %s: %s", day.isoformat(), written)
        if bot is not None and ADMIN_CHAT_ID:
            lines = [f"• {t.capitalize()}: {len(w)} — {', '.join(dict.fromkeys(w))} → вкладка «{T.tab_title(t)}»"
                     for t, w in who.items()]
            await _send(bot, f"📝 Разобрал созвоны тренеров за {S.fmt_date(day)}:\n" + "\n".join(lines)
                             + "\n\nВнести в карточки и «Путь» — скажи секретарю.")
    return written


async def trainers_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Раз в час: созвоны других тренеров за сегодня и вчера (Zoom выкладывает расшифровку не сразу)."""
    today = S.today_th()
    for day in (today - dt.timedelta(days=1), today):
        try:
            async with _lock:
                await trainers_day(day, context.bot)
        except Exception:  # noqa: BLE001
            logger.exception("Тренеры: день %s не разобран", day.isoformat())


async def _route_inbox(bot, day: dt.date, msg_id: int, text: str) -> None:
    slots = [s for s in sdb.slots_of_day(day.isoformat()) if s["status"] not in ("no_call", "skipped")]
    participants = S.parse_participants(await asyncio.to_thread(google.tab_values, S.TAB_PARTICIPANTS))
    hits = [s for s in slots if S.mentions(text, s["name"], _participant_for(s, participants))]
    iid = sdb.add_inbox(day.isoformat(), msg_id, text)
    if len(hits) == 1:
        sdb.assign_inbox(iid, hits[0]["id"])
        await _attach_material(bot, hits[0]["id"], f"inbox:{iid}", text)
        return
    choices = hits or slots
    buttons = [[(f"{s['name']} {s['time_msk']}", f"sec:inbox:{iid}:{s['id']}")] for s in choices[:12]]
    buttons.append([("Не к этому дню", f"sec:inbox:{iid}:0")])
    await _send(bot, f"К кому это ({day:%d.%m})?", reply_markup=_kb(buttons))


EDIT_PROMPT = """Ты правишь одну строку таблицы участников по просьбе Антона. Тебе дан JSON строки и поправка.
Измени только то, о чём просят; ничего не выдумывай; у третьих лиц только роль; мат как есть.
Ответ — ТОЛЬКО исправленный JSON-объект с теми же ключами."""


async def _edit_draft(bot, draft, text: str) -> None:
    sheet = draft["sheet"]
    row = sdb.draft_row(draft)
    slot = sdb.get_slot(draft["slot_id"])
    day = dt.date.fromisoformat(slot["day"])
    if "\t" in text:
        headers = await asyncio.to_thread(google.headers)
        cols = headers.get(sheet) or S.DEFAULT_COLUMNS.get(sheet) or ["ник_tg", "зуб", "портрет_зуба"]
        cells = text.split("\t")
        new = {c: (cells[i].strip() if i < len(cells) else "") for i, c in enumerate(cols)}
    else:
        raw = await llm._ask(EDIT_PROMPT, f"Строка ({sheet}):\n{json.dumps(row, ensure_ascii=False)}\n\nПоправка: {text}", MODEL_SONNET, max_tokens=2000)
        try:
            new = S.parse_llm_json(raw)
        except ValueError:
            await _send(bot, "Не понял поправку — пришли исправленную строку через табуляцию.")
            return
    nick = row.get("ник_tg", "")
    if sheet == S.TAB_CALIBRATIONS:
        new, _ = S.finalize_calibration(new, day, nick, row.get("источник") or "созвон")
    elif sheet == S.TAB_COMMUNICATIONS:
        new, _ = S.finalize_communication(new, day, nick, row.get("источник") or "созвон")
    else:
        new = S.finalize_participant(new)
    sdb.update_draft(draft["id"], row=new)
    await _send_draft(bot, sdb.get_draft(draft["id"]))


# ================================================================ посты тренеров в чате

async def chat_post(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.id not in SECRETARY_TRAINER_IDS:
        return
    text = (msg.text or msg.caption or "").strip()
    if not text:
        return
    day = (msg.date or dt.datetime.now(dt.timezone.utc)).astimezone(S.TZ_TH).date()
    sdb.add_chat_post(msg.chat_id, msg.message_id, day.isoformat(), user.id, text)


# ================================================================ команда и регистрация

async def secretary_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/secretary [ДД.ММ] — собрать день сейчас (без даты — сегодня по Таиланду)."""
    if not _is_admin(update):
        return
    now = dt.datetime.now(dt.timezone.utc)
    day, until = S.today_th(now), now.astimezone(S.TZ_MSK).time().replace(tzinfo=None)
    if context.args:
        try:
            d = dt.datetime.strptime(context.args[0], "%d.%m").date()
            day = d.replace(year=S.today_th(now).year)
            until = None
        except ValueError:
            await update.effective_message.reply_text("Формат: /secretary 26.11")
            return
    await update.effective_message.reply_text(f"Собираю созвоны {day:%d.%m}…")
    await run_day(context.bot, day, until, context.job_queue)


def register(application) -> None:
    """Подключает секретаря к боту. Выключен (SECRETARY_ENABLED не задан) — ничего не делает."""
    if not SECRETARY_ENABLED or not ADMIN_CHAT_ID:
        logger.info("Секретарь созвонов выключен (SECRETARY_ENABLED/ADMIN_CHAT_ID)")
        return
    sdb.init()
    # Группа -3 — раньше author_questions (-1): в одной группе срабатывает только первый подходящий
    # обработчик, а реплай Антона подходит и под «ответ автора». Чужие сообщения admin_message
    # пропускает дальше (без ApplicationHandlerStop).
    admin = filters.Chat(chat_id=int(ADMIN_CHAT_ID)) & filters.ChatType.PRIVATE
    application.add_handler(CallbackQueryHandler(callback, pattern=r"^sec:"), group=-3)
    application.add_handler(CommandHandler("secretary", secretary_command, filters=admin), group=-3)
    application.add_handler(
        MessageHandler(admin & (filters.TEXT | filters.CAPTION) & ~filters.COMMAND, admin_message), group=-4
    )
    if RELATIONSHIPS_CHAT_ID:
        # Посты тренеров в «Исцелении отношений» только запоминаются; бот в чате не отвечает.
        application.add_handler(
            MessageHandler(filters.Chat(chat_id=int(RELATIONSHIPS_CHAT_ID)) & (filters.TEXT | filters.CAPTION), chat_post),
            group=-5,
        )
    jq = application.job_queue
    jq.run_daily(daily_job, time=dt.time(hour=SECRETARY_HOUR_UTC, minute=SECRETARY_MINUTE_UTC, tzinfo=dt.timezone.utc), name="secretary_daily")
    jq.run_repeating(diagnostics_job, interval=3600, first=120, name="secretary_diagnostics")
    jq.run_repeating(trainers_job, interval=3600, first=300, name="secretary_trainers")
    jq.run_daily(morning_job, time=dt.time(hour=SECRETARY_MORNING_HOUR_UTC, minute=0, tzinfo=dt.timezone.utc), name="secretary_morning")
    logger.info("Секретарь созвонов включён: %02d:%02d UTC", SECRETARY_HOUR_UTC, SECRETARY_MINUTE_UTC)
