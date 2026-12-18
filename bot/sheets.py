"""Google Sheets: асинхронное логирование разговоров (запись, с повтором при
ошибке) и кэшированное чтение таблицы концепции (только чтение).

Сбой Google API не должен ронять бота — все методы логируют исключение и
возвращают, ничего не поднимая наверх.
"""
import asyncio
import json
import logging
import re
import time
from typing import Optional

import gspread
from google.oauth2.service_account import Credentials

from bot.config import (
    CONCEPT_REFRESH_SECONDS,
    CONCEPT_SPREADSHEET_ID,
    GOOGLE_SERVICE_ACCOUNT_JSON,
    LIMIT_OVERRIDES_REFRESH_SECONDS,
    LOG_SPREADSHEET_ID,
    TEST_USER_IDS,
    UNLIMITED,
)

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]

RELATIONSHIP_HEADER = [
    "timestamp_start", "user_id", "username", "номер_разбора",
    "A_событие", "B_нарратив_исходный", "B_нарратив_подтверждённый",
    "C_следствие", "D1_логическое", "D2_эмпирическое", "D3_прагматическое",
    "D4_гедонистический", "D5_шкала_катастроф", "D6_историческое",
    "D7_двойной_стандарт", "D8_семантическое", "E_итог", "шаг_выхода",
    "завершён", "число_сообщений", "timestamp_end",
    # ТЗ-доп. №2, раздел 2 — добавлены в конец, чтобы не сломать старые строки
    "событие_до", "кто_другой", "дискомфорт_до", "дискомфорт_после", "сдвиг",
    "отражение_перед_E",
    # ТЗ-доп. №3 — запрос «проблема во мне»
    "запрос_на_себя", "шаг_проверки", "исходный_ответ", "переформулирован", "отказ_самообвинение",
    # ТЗ-доп. №4
    "примечание",
    # ТЗ-доп. №5
    "D5_комментарий", "D5_исходное",
    "выход_из_контакта", "шаг_выхода_из_контакта", "избегание_или_интеграция", "ответ_на_уточнение",
    # ТЗ-доп. №6 — дожим конкретного ответа (заменяет self-target ТЗ-доп. №3) и session_id
    # для склейки с листами «Диалоги»/«Диалоги (матрица)»
    "session_id", "попытки_A", "попытки_B", "исход_проверки",
    # ТЗ 01.10.2026 (строка в relationships._row_for_sheets уже их писала, а шапка — нет)
    "D7_себе", "D7_другу", "сомнение_в_дискомфорте", "дискомфорт_до_дословно",
    "дискомфорт_после_дословно", "исход_E",
    # 02.10
    "кто_другой_дословно", "род_другого",
    # ТЗ-доп. №7
    "D3b_помогает_ли", "D4b_цена", "C_чувство", "E_has_shift",
    # 24.10, методичка ABCDE
    "стрела_самое_плохое", "стрела_что_говорит_обо_мне", "C_тело", "вера_до_%", "вера_после_%",
    "D_альтернатива", "копинг_карточка",
    "центральное_убеждение", "категория_убеждения",
    "A_факт",
    "объект", "зуб",  # 25.10, единый разбор
    "зуб_где_в_общении", "из_разбора_зуба",  # 26.10, мост зуб → отношения
    "тест",
]
TEETH_HEADER = [
    "timestamp", "user_id", "username", "номер_сессии", "номер_зуба",
    "самое_страшное", "как_себя_чувствует", "острые_симптомы", "завершена",
    "session_id",  # ТЗ-доп. №6
    "категория_убеждения",  # 24.10, рабочая карта СМЭР
    "тест",
]
CONCEPT_HEADER = [
    "timestamp", "user_id", "username", "вопрос", "ответ", "спор", "передано_админу",
    "вопрос_уточнённый",
    # доп. ТЗ 30.09 — режим ответа простой/уточнение/углубление
    "режим", "confidence", "число_уточнений", "раздражение", "запутанность", "реакция_клиента",
    "тест",
]
LIMITS_HEADER = ["timestamp", "user_id", "username", "ветка", "событие", "тест"]
HOSTILITY_HEADER = [
    "timestamp", "user_id", "username", "ветка", "шаг", "текст_выпада", "target",
    "confidence", "скрытая_потребность", "категория_панчлайна", "текст_ответа",
    "реакция_пользователя", "номер_выпада_в_сессии", "сессия_закрыта",
    "тест",
]

ADMIN_MESSAGES_HEADER = ["timestamp", "user_id", "текст", "статус", "тест"]

DIALOGUES_HEADER = [
    # user_id остаётся индексом 1 (см. _test_flag) — session_id встал после него, не перед.
    "timestamp", "user_id", "session_id", "username", "ветка", "номер_разбора", "шаг", "кто",
    "текст", "тип", "тест",
]

SECRETS_HEADER = [
    # «Секреты из таблицы», мини-ТЗ 29.09 — user_id индекс 1, см. _test_flag.
    "timestamp", "user_id", "username", "ветка", "chunk_id", "лист", "показанный_текст",
    "реакция", "тест",
]
SECRETS_TAB = "Секреты"

LIMIT_OVERRIDES_HEADER = ["user_id", "ветка", "лимит", "комментарий"]
LIMIT_OVERRIDES_TAB = "Лимиты (ручные)"

RELATIVES_HEADER = ["user_id", "комментарий"]
RELATIVES_TAB = "Родственники"

# ТЗ-доп. №8: «не знаю → уточню у автора»
AUTHOR_QUESTIONS_TAB = "Вопросы автору"
AUTHOR_QUESTIONS_HEADER = [
    "timestamp_вопроса", "user_id", "username", "ветка", "вопрос", "контекст",
    "timestamp_ответа", "ответ_автора", "доставлено", "тест",
]
AUTHOR_ANSWERS_TAB = "Ответы автора"
AUTHOR_ANSWERS_HEADER = ["timestamp", "user_id", "username", "категория", "вопрос", "ответ", "тест"]

SHEET_TABS = {
    "Отношения": RELATIONSHIP_HEADER,
    "Зубы": TEETH_HEADER,
    "Концепция": CONCEPT_HEADER,
    "Лимиты": LIMITS_HEADER,
    "Выпады": HOSTILITY_HEADER,
    "Админ-сообщения": ADMIN_MESSAGES_HEADER,
    "Диалоги": DIALOGUES_HEADER,
    SECRETS_TAB: SECRETS_HEADER,
    LIMIT_OVERRIDES_TAB: LIMIT_OVERRIDES_HEADER,
    RELATIVES_TAB: RELATIVES_HEADER,
    AUTHOR_QUESTIONS_TAB: AUTHOR_QUESTIONS_HEADER,
    AUTHOR_ANSWERS_TAB: AUTHOR_ANSWERS_HEADER,
}


def _build_client() -> Optional[gspread.Client]:
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        logger.warning("GOOGLE_SERVICE_ACCOUNT_JSON не задан — логирование в Sheets отключено")
        return None
    try:
        info = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
        creds = Credentials.from_service_account_info(info, scopes=SCOPES)
        return gspread.authorize(creds)
    except Exception:
        logger.exception("Не удалось инициализировать клиент Google Sheets")
        return None


def _test_flag(row: list) -> str:
    """user_id — вторая колонка (индекс 1) во всех пяти лог-листах."""
    try:
        return "да" if int(row[1]) in TEST_USER_IDS else "нет"
    except (IndexError, ValueError, TypeError):
        return "нет"


class SheetsLogger:
    def __init__(self) -> None:
        self._client = _build_client()
        self._ready = False

    def _ensure_tabs(self) -> None:
        if self._ready or not self._client or not LOG_SPREADSHEET_ID:
            return
        sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
        existing = {ws.title for ws in sh.worksheets()}
        for title, header in SHEET_TABS.items():
            if title not in existing:
                ws = sh.add_worksheet(title=title, rows=1000, cols=len(header) + 2)
                ws.append_row(header)
                continue
            # 02.11: колонки добавили в код, а заголовок листа остался старым — строка стала шире
            # таблицы, Google начал дописывать строки «лесенкой» вправо, а сводка падала на
            # «header row is not unique». Новый заголовок — продолжение старого, дописываем его.
            ws = sh.worksheet(title)
            current = ws.row_values(1)
            if current != header and header[: len(current) - 1] == current[:-1]:
                ws.update(range_name="A1", values=[header], value_input_option="RAW")
                logger.info("Заголовок листа %s обновлён: %d → %d колонок", title, len(current), len(header))
        self._ready = True

    def _append_sync(self, tab: str, row: list) -> None:
        if not self._client or not LOG_SPREADSHEET_ID:
            logger.warning("Sheets не настроен, строка потеряна: tab=%s", tab)
            return
        last_err = None
        for attempt in range(3):
            try:
                self._ensure_tabs()
                sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
                ws = sh.worksheet(tab)
                # table_range="A1": строка всегда с колонки A, даже если Google «увидел» таблицу шире
                ws.append_row(row, value_input_option="USER_ENTERED", table_range="A1")
                return
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(1.5 * (attempt + 1))
        logger.exception("Не удалось записать строку в Sheets (tab=%s): %s", tab, last_err)

    async def append(self, tab: str, row: list) -> None:
        try:
            await asyncio.to_thread(self._append_sync, tab, [*row, _test_flag(row)])
        except Exception:  # noqa: BLE001
            logger.exception("append() к Sheets упал, разговор продолжается без лога")

    def _update_secret_reaction_sync(self, chunk_id: str, user_id: int, reaction: str) -> None:
        if not self._client or not LOG_SPREADSHEET_ID:
            return
        try:
            sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
            ws = sh.worksheet(SECRETS_TAB)
            values = ws.get_all_values()
            if not values:
                return
            header = values[0]
            chunk_idx = header.index("chunk_id")
            user_idx = header.index("user_id")
            reaction_idx = header.index("реакция")
            for i in range(len(values) - 1, 0, -1):  # с конца — обычно это самая свежая строка
                row = values[i]
                if (
                    len(row) > max(chunk_idx, user_idx, reaction_idx)
                    and row[chunk_idx] == chunk_id
                    and row[user_idx] == str(user_id)
                    and not row[reaction_idx].strip()
                ):
                    ws.update_cell(i + 1, reaction_idx + 1, reaction)
                    return
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось обновить реакцию на секрет (chunk_id=%s)", chunk_id)

    async def update_secret_reaction(self, chunk_id: str, user_id: int, reaction: str) -> None:
        try:
            await asyncio.to_thread(self._update_secret_reaction_sync, chunk_id, user_id, reaction)
        except Exception:  # noqa: BLE001
            logger.exception("update_secret_reaction() упал")

    def _update_author_question_sync(self, asked_at: str, user_id: int, answered_at: str, answer: str, delivered: bool) -> None:
        if not self._client or not LOG_SPREADSHEET_ID:
            return
        try:
            ws = self._client.open_by_key(LOG_SPREADSHEET_ID).worksheet(AUTHOR_QUESTIONS_TAB)
            values = ws.get_all_values()
            for i in range(len(values) - 1, 0, -1):
                row = values[i]
                if len(row) > 1 and row[0] == asked_at and row[1] == str(user_id):
                    ws.update(range_name=f"G{i + 1}:I{i + 1}", values=[[answered_at, answer, "да" if delivered else "нет"]])
                    return
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось обновить строку «Вопросы автору» (ts=%s)", asked_at)

    async def update_author_question(self, asked_at: str, user_id: int, answered_at: str, answer: str, delivered: bool) -> None:
        try:
            await asyncio.to_thread(self._update_author_question_sync, asked_at, user_id, answered_at, answer, delivered)
        except Exception:  # noqa: BLE001
            logger.exception("update_author_question() упал")

    def _update_concept_reaction_sync(self, timestamp: str, user_id: int, reaction: str) -> None:
        if not self._client or not LOG_SPREADSHEET_ID:
            return
        try:
            sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
            ws = sh.worksheet("Концепция")
            values = ws.get_all_values()
            if not values:
                return
            header = values[0]
            ts_idx = header.index("timestamp")
            user_idx = header.index("user_id")
            reaction_idx = header.index("реакция_клиента")
            for i in range(len(values) - 1, 0, -1):
                row = values[i]
                if (
                    len(row) > max(ts_idx, user_idx, reaction_idx)
                    and row[ts_idx] == timestamp
                    and row[user_idx] == str(user_id)
                ):
                    ws.update_cell(i + 1, reaction_idx + 1, reaction)
                    return
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось обновить реакцию на ответ «Концепция» (ts=%s)", timestamp)

    async def update_concept_reaction(self, timestamp: str, user_id: int, reaction: str) -> None:
        try:
            await asyncio.to_thread(self._update_concept_reaction_sync, timestamp, user_id, reaction)
        except Exception:  # noqa: BLE001
            logger.exception("update_concept_reaction() упал")


_CITATION_RE = re.compile(r"\b(18|19|20)\d{2}\b|et al|DOI|doi\.org")


class ConceptStore:
    """Кэш таблицы концепции в памяти, обновление раз в час."""

    def __init__(self) -> None:
        self._client = _build_client()
        self._sheets: dict[str, str] = {}
        self._last_refresh = 0.0
        self._lock = asyncio.Lock()

    def _refresh_sync(self) -> dict:
        if not self._client:
            return {}
        sh = self._client.open_by_key(CONCEPT_SPREADSHEET_ID)
        result = {}
        for ws in sh.worksheets():
            rows = ws.get_all_values()
            text = "\n".join(" | ".join(cell for cell in row if cell) for row in rows if any(row))
            result[ws.title] = text
        return result

    async def ensure_fresh(self) -> None:
        stale = (time.time() - self._last_refresh) > CONCEPT_REFRESH_SECONDS
        if self._sheets and not stale:
            return
        async with self._lock:
            stale = (time.time() - self._last_refresh) > CONCEPT_REFRESH_SECONDS
            if self._sheets and not stale:
                return
            try:
                data = await asyncio.to_thread(self._refresh_sync)
                if data:
                    self._sheets = data
                    self._last_refresh = time.time()
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось обновить таблицу концепции, используем старый кэш")

    def titles(self) -> list[str]:
        return list(self._sheets.keys())

    def main_narrative(self) -> str:
        for title in self._sheets:
            if "нарратив" in title.lower():
                return self._sheets[title]
        return next(iter(self._sheets.values()), "")

    def get(self, title: str) -> str:
        return self._sheets.get(title, "")

    def citation_lines(self) -> list[tuple[str, str]]:
        """(лист, ячейка) для всех ячеек, где упомянуто исследование (год, et al., DOI) — каталог
        источников из уже закэшированной таблицы, без дополнительных чтений Sheets."""
        out = []
        for title, text in self._sheets.items():
            for cell in re.split(r"\n| \| ", text):
                if _CITATION_RE.search(cell):
                    out.append((title, cell.strip()))
        return out

    def all_lines(self) -> list[tuple[str, str, bool]]:
        """(лист, строка, есть ли в ней год/DOI) — все строки таблицы. 18.12: «Richard Gardner / Amy
        Childress» без года не попадал в citation_lines, и на «какие учёные за отчуждением» бот его не видел."""
        out = []
        for title, text in self._sheets.items():
            for line in text.split("\n"):
                line = line.strip()
                if line:
                    out.append((title, line, bool(_CITATION_RE.search(line))))
        return out

    def is_loaded(self) -> bool:
        return bool(self._sheets)


BRANCH_LABEL_TO_KEY = {
    "отношения": "relationships",
    "зубы": "teeth",
    "концепция": "concept",
}


class LimitOverridesStore:
    """Персональные лимиты из листа «Лимиты (ручные)» в LOG_SPREADSHEET_ID.

    Формат листа: user_id | ветка (Отношения/Зубы/Концепция) | лимит | комментарий.
    Админ правит таблицу руками, бот подхватывает изменения раз в
    LIMIT_OVERRIDES_REFRESH_SECONDS. Пустой/некорректный лист = нет переопределений,
    это НЕ ошибка (в отличие от ConceptStore, где пусто = отдельный сигнал сбоя)."""

    def __init__(self) -> None:
        self._client = _build_client()
        self._overrides: dict[tuple[int, str], int] = {}
        self._last_refresh = 0.0
        self._lock = asyncio.Lock()

    def _refresh_sync(self) -> dict[tuple[int, str], int]:
        if not self._client or not LOG_SPREADSHEET_ID:
            return {}
        sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
        try:
            ws = sh.worksheet(LIMIT_OVERRIDES_TAB)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(
                title=LIMIT_OVERRIDES_TAB, rows=500, cols=len(LIMIT_OVERRIDES_HEADER) + 1
            )
            ws.append_row(LIMIT_OVERRIDES_HEADER)
            return {}

        result: dict[tuple[int, str], float] = {}
        for record in ws.get_all_records():
            try:
                user_id = int(record.get("user_id"))
                branch_key = BRANCH_LABEL_TO_KEY.get(str(record.get("ветка", "")).strip().lower())
            except (TypeError, ValueError):
                continue
            if branch_key is None:
                continue
            raw_limit = str(record.get("лимит", "")).strip().lower()
            if raw_limit in ("безлимит", "unlimited", "инф", "inf", "∞"):
                limit = UNLIMITED
            else:
                try:
                    limit = int(raw_limit)
                except ValueError:
                    continue
            result[(user_id, branch_key)] = limit
        return result

    async def ensure_fresh(self) -> None:
        if (time.time() - self._last_refresh) <= LIMIT_OVERRIDES_REFRESH_SECONDS and self._last_refresh:
            return
        async with self._lock:
            if (time.time() - self._last_refresh) <= LIMIT_OVERRIDES_REFRESH_SECONDS and self._last_refresh:
                return
            try:
                self._overrides = await asyncio.to_thread(self._refresh_sync)
                self._last_refresh = time.time()
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось обновить лист ручных лимитов, используем старый кэш")

    def get(self, user_id: int, branch: str, default=None):
        return self._overrides.get((user_id, branch), default)

    def has_any(self, user_id: int) -> bool:
        return any(uid == user_id for uid, _branch in self._overrides)


class RelativesStore:
    """Список user_id «родственников» из листа «Родственники» — тариф не определить
    автоматически (нет членства в чате), поэтому это ручной список, админ вписывает id.
    Формат листа: user_id | комментарий."""

    def __init__(self) -> None:
        self._client = _build_client()
        self._ids: set[int] = set()
        self._last_refresh = 0.0
        self._lock = asyncio.Lock()

    def _refresh_sync(self) -> set[int]:
        if not self._client or not LOG_SPREADSHEET_ID:
            return set()
        sh = self._client.open_by_key(LOG_SPREADSHEET_ID)
        try:
            ws = sh.worksheet(RELATIVES_TAB)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=RELATIVES_TAB, rows=500, cols=len(RELATIVES_HEADER) + 1)
            ws.append_row(RELATIVES_HEADER)
            return set()

        result: set[int] = set()
        for record in ws.get_all_records():
            try:
                result.add(int(record.get("user_id")))
            except (TypeError, ValueError):
                continue
        return result

    async def ensure_fresh(self) -> None:
        if (time.time() - self._last_refresh) <= LIMIT_OVERRIDES_REFRESH_SECONDS and self._last_refresh:
            return
        async with self._lock:
            if (time.time() - self._last_refresh) <= LIMIT_OVERRIDES_REFRESH_SECONDS and self._last_refresh:
                return
            try:
                self._ids = await asyncio.to_thread(self._refresh_sync)
                self._last_refresh = time.time()
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось обновить лист «Родственники», используем старый кэш")

    def contains(self, user_id: int) -> bool:
        return user_id in self._ids


sheets_logger = SheetsLogger()
concept_store = ConceptStore()
limit_overrides = LimitOverridesStore()
relatives = RelativesStore()
