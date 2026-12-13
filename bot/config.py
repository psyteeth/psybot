"""Конфиг бота. Все секреты — только из переменных окружения."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GOOGLE_SERVICE_ACCOUNT_JSON = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
LOG_SPREADSHEET_ID = os.environ.get("LOG_SPREADSHEET_ID", "")
CONCEPT_SPREADSHEET_ID = os.environ.get(
    "CONCEPT_SPREADSHEET_ID", "1rKTcsHrcMygqBqwT89uPzSIJ5TPOYpVvuNSf9gc2Xlc"
)
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "")
# ТЗ-доп. №8: куда уходят вопросы «уточню у автора» (Telegram ID Антона). Не задан — в ADMIN_CHAT_ID.
AUTHOR_CHAT_ID = os.environ.get("AUTHOR_CHAT_ID", "") or ADMIN_CHAT_ID

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = str(DATA_DIR / "bot.db")
PERSISTENCE_PATH = str(DATA_DIR / "bot_persistence.pickle")

ASSETS_DIR = BASE_DIR / "assets"
TEETH_CHART_PATH = str(ASSETS_DIR / "teeth_chart.jpg")

# --- Модели ---
MODEL_SONNET = "claude-sonnet-5"
MODEL_HAIKU = "claude-haiku-4-5-20251001"

# --- Лимит сообщений внутри ОДНОГО разбора «Отношения» (не помесячный) ---
LIMIT_RELATIONSHIP_MESSAGES = 50  # 24.10: +стрела, тело, % веры, альтернатива

# --- Ссылки и тексты ---
DIAGNOSTICS_POST_URL = "https://t.me/psy_teeth_official/439"
ROADMAP_URL = "https://psyteeth.github.io/hi/"
TESTS_URL = "https://t.me/psy_teeth_official/701"
ADMIN_USERNAME = "@psyteeth"
# 08.12: личный Telegram Антона — «не знаю, что тут делать, напиши Антону голосовым».
AUTHOR_USERNAME = os.environ.get("AUTHOR_USERNAME", "happinessguy").lstrip("@")
CONCEPT_CHAT_USERNAME = "@psy_teeth"

# --- Доступ по чатам: тариф определяется членством в Telegram-чатах, лимиты помесячные ---
# «Чат исцеления отношений» — рабочий проект автора, участники получают безлимит.
# Приватный чат без публичного @username — id узнать через /chatid (см. menu.py),
# вписать в .env после того, как бота добавят туда участником.
RELATIONSHIPS_CHAT_ID = os.environ.get("RELATIONSHIPS_CHAT_ID", "")
# «Чат психостоматологии» — публичный чат, тот же, куда бот шлёт офф-топик редиректы.
PSYTEETH_CHAT_ID = os.environ.get("PSYTEETH_CHAT_ID", "") or CONCEPT_CHAT_USERNAME
MEMBERSHIP_CACHE_SECONDS = 10 * 60  # не дёргать getChatMember на каждое сообщение

UNLIMITED = float("inf")

TIER_DEFAULTS = {
    # участник «чата исцеления отношений» — безлимит везде
    "chat_unlimited": {"relationships": UNLIMITED, "teeth": UNLIMITED, "concept": UNLIMITED},
    # родственник участника — ручной список в листе «Родственники»
    "relative": {"relationships": 10, "teeth": 10, "concept": 30},
    # участник публичного чата психостоматологии
    "chat_member": {"relationships": 10, "teeth": 30, "concept": 50},
    # ни в одном чате и не в списке родственников — бот не работает
    "none": {"relationships": 0, "teeth": 0, "concept": 0},
}

NO_ACCESS_TEXT = (
    "Бот сейчас доступен только участникам чата психостоматологии. Чтобы получить доступ, напиши "
    f"{ADMIN_USERNAME} — добавят в чат {CONCEPT_CHAT_USERNAME}, и бот заработает."
)

VALID_TEETH_NUMBERS = {
    n
    for quadrant in (range(11, 19), range(21, 29), range(31, 39), range(41, 49))
    for n in quadrant
}

CONCEPT_REFRESH_SECONDS = 60 * 60  # раз в час
LIMIT_OVERRIDES_REFRESH_SECONDS = 5 * 60  # раз в 5 минут — ручные лимиты должны подхватываться быстро

# --- «Секреты из таблицы» в ветке «Концепция» (мини-ТЗ от 29.09) ---
SECRETS_INDEX_REFRESH_SECONDS = 30 * 60  # раз в 30 минут + вручную по /reload
SECRETS_FOR_BOT_TAB = "Для бота"  # лист доступа/стоп-слов в CONCEPT_SPREADSHEET_ID
SECRETS_MAX_CHUNK_CHARS = 1200
SECRETS_MAX_PER_SESSION = 3
SECRETS_MIN_GAP_ANSWERS = 2  # не чаще 1 раза на 2 ответа
SECRETS_PAUSE_AFTER_IGNORED = 2  # 2 подряд без отклика — пауза до конца сессии
SECRETS_ACCESS_DEFAULTS = {
    "Концепция психостоматологии (нарратив)": "основной",
    "Разрушение и регенерация": "да",
    "Диагностика АЖ vs СП": "да",
    "Транспоколенческая коалиция": "да",
    "Кохут": "да",
    "Сводная модель": "да",
    "Типы привязанности при провале": "да",
    "Реальные научные звенья": "да",
    "Почему биды СП и АЖ разные": "да",
    "Реализация vs Валидация АЖ": "да",
    "Окситоцин — связь и порча": "да",
    "Четыре всадника (Готтман)": "да",
    "АБСДЕ — работа с убеждениями": "да",
    "ACT — работа с избеганием": "да",
    "Доказательная база (фундамент)": "да",
    "Катализатор роста vs Стабилизатор инфантильности": "да",
    "Оговорка": "с оговоркой",
    "Научная модель — полная карта": "с оговоркой",
    "Параллельные механизмы": "с оговоркой",
}
SECRETS_EXCLUSION_MARKERS = [
    "[не для бота]", "ЧЕРНОВИК", "ЖУРНАЛ ПРАВОК",
    "РЕЗУЛЬТАТЫ ВЕРИФИКАЦИИ", "ПРОПАВШИЕ И ПЕРЕНЕСЁННЫЕ ПУНКТЫ",
]

# --- Ветка «Концепция»: режим ответа простой/уточнение/углубление (доп. ТЗ 30.09) ---
# BM25-скор — шумный сигнал релевантности (короткие запросы с редкими словами могут набрать
# высокий скор, даже будучи не по теме, см. README) — порог тут низкий, отсекает только
# «пересечений по словам вообще нет», а не тонко разделяет по теме/не по теме. Основной сигнал —
# confidence самой модели-роутера. Все три параметра переопределяются листом «Для бота» без
# деплоя (колонка H, key=value), см. bot/secrets_index.py::ForBotConfig.params.
CONCEPT_ROUTER_RELEVANCE_THRESHOLD = 3.0
CONCEPT_ROUTER_CONFIDENCE_THRESHOLD = 0.6
CONCEPT_ROUTER_MAX_CLARIFICATIONS = 2

# --- Аналитика воронки рекламы, ветка «Отношения» (ТЗ 30.09) ---
# Флаг вкл/выкл A/B-экрана перед первым вопросом разбора (direct — сразу вопрос, как сейчас;
# intro — 2 строки о методе + кнопка «Разобрать»). Выключен по умолчанию — включать явно, когда
# реклама готова к A/B; текущий сценарий (сразу Q_A) не меняется, пока флаг False.
AB_TESTING_ENABLED = False
# Метки для /links — админ правит руками, без деплоя смысла нет (сами ссылки собираются из
# username бота в момент вызова команды, тут только список меток кампаний).
AD_CAMPAIGN_LABELS = ["psy_v1", "kids_v1"]
# ТЗ 01.10.2026: «Консультация»/«Канал» убраны (не работали) — остался только «Интенсив»,
# ведёт на ROADMAP_URL (см. ниже, уже есть).

# --- Модуль «Скрытая потребность + SET-панчлайн» ---
HOSTILITY_CONFIDENCE_THRESHOLD = 0.7
HOSTILITY_MAX_PUNCHLINES = 3

# --- Объединение подряд идущих сообщений перед обработкой шага ---
DEBOUNCE_SECONDS = 2.5

# --- Тестовые user_id: помечаются "тест=да" в логах, /stats их не считает ---
TEST_USER_IDS = {8001, 9001, 1234, 333, 444, 555, 0}

# --- Ветка «Отношения»: новые поля (ТЗ-доп. №2) ---
# Выключатель по умолчанию — вопрос "что было до этого?" после шага A.
ENABLE_PRIOR_EVENT_QUESTION = False

OTHER_PERSON_OPTIONS = [
    "муж", "жена", "партнёр", "мама", "папа", "ребёнок",
    "родственник", "начальник", "коллега", "друг", "другое",
]

# --- Ветка «Отношения»: дожим конкретного ответа на A и B (ТЗ-доп. №6, ч.2 — заменяет
# разделы 2-3 ТЗ-доп. №3 целиком: там был один общий счётчик и мягкая переформулировка,
# теперь — своя лестница из 3 попыток на A и своя на B, с разными закрывающими текстами
# для «юлит» и «сам виноват»). Порог по числу попыток зашит в самой лестнице (3), не в конфиге.
# Разбор, закрытый любым из двух отказов («юлит» или «сам виноват») — по сути не начался,
# по умолчанию НЕ считается в месячный лимит.
COUNT_SELF_REFUSED_TOWARD_LIMIT = False
# Разбор, закрытый проверкой суицид/самоповреждение (ТЗ-доп. №4) — та же логика:
# по умолчанию НЕ считается в месячный лимит.
COUNT_CRISIS_TOWARD_LIMIT = False

# --- Ветка «Отношения»: «избегание или интеграция» (ТЗ-доп. №5) ---
EXIT_INTENT_CONFIDENCE_THRESHOLD = 0.7

# --- /stats: часовой пояс автосводки для админа (понедельник 10:00 Бангкок = 03:00 UTC) ---
STATS_WEEKLY_WEEKDAY = 0  # 0 = понедельник (Monday в датах JobQueue)
STATS_WEEKLY_HOUR_UTC = 3
STATS_WEEKLY_MINUTE_UTC = 0
# 04.12: ежедневный отчёт автору — 03:05 UTC (10:05 по Бангкоку), окно — прошедшие 24 часа
DAILY_REPORT_HOUR_UTC = 3
DAILY_REPORT_MINUTE_UTC = 5
REPORT_TZ_OFFSET_HOURS = int(os.environ.get("REPORT_TZ_OFFSET_HOURS", "7"))


# --- «Секретарь созвонов» (docs/ТЗ_секретарь_созвонов.md, bot/secretary*.py) ---
# Выключен, пока владелец не скажет «включай» (SECRETARY_ENABLED=1 в .env на сервере).
SECRETARY_ENABLED = os.environ.get("SECRETARY_ENABLED", "").strip().lower() in ("1", "true", "yes", "да")
# 16:00 по Таиланду = 09:00 UTC — через час после последних созвонов
SECRETARY_HOUR_UTC = int(os.environ.get("SECRETARY_HOUR_UTC", "9"))
SECRETARY_MINUTE_UTC = int(os.environ.get("SECRETARY_MINUTE_UTC", "0"))
SECRETARY_REMIND_HOURS = 3  # одно напоминание, если по ❓ так ничего и не пришло
SECRETARY_MORNING_HOUR_UTC = int(os.environ.get("SECRETARY_MORNING_HOUR_UTC", "3"))  # 10:00 по Таиланду
# Чьи созвоны собирать: первое слово блока в колонке B таблицы эфиров («АНТОН ❤️ ОРАКУЛ…»). Пусто — все.
SECRETARY_TRAINER = os.environ.get("SECRETARY_TRAINER", "АНТОН").strip().upper()
# Чьи посты в «Исцелении отношений» считать постами тренеров (Telegram user_id через запятую)
SECRETARY_TRAINER_IDS = {
    int(x) for x in (os.environ.get("SECRETARY_TRAINER_IDS", "") or ADMIN_CHAT_ID).replace(" ", "").split(",")
    if x.lstrip("-").isdigit()
}
EFIRY_SPREADSHEET_ID = os.environ.get("EFIRY_SPREADSHEET_ID", "1p-Qw2ibqJLJUzZBRIbcHU7xgKyjQ0vpL2xHJqHVCi-M")
PARTICIPANTS_SPREADSHEET_ID = os.environ.get(
    "PARTICIPANTS_SPREADSHEET_ID", "1ZVLStap4vQI3R3B_kpKohpFsW65mGA6CxK4rGMVFIWY"
)
# Таблица «Расшифровки созвонов» в папке «Созвоны — расшифровки» (создана владельцем 26.11).
TRANSCRIPTS_SPREADSHEET_ID = os.environ.get("TRANSCRIPTS_SPREADSHEET_ID", "1aPaKLHeiMP-fUe0nl7eJAMeGasgbUAxDxDd_pCfISTI")


def limit_exhausted_text(branch_label: str) -> str:
    return (
        f"Лимит по «{branch_label}» на этот месяц закончился. Обновится в начале следующего "
        f"месяца. Если нужно больше — пиши {ADMIN_USERNAME}."
    )


RELATIONSHIP_LIMIT_TEXT = limit_exhausted_text("Отношения")


# 04.12: ссылка на Zoom в «Исцеление отношений» на время эфиров тренера (bot/efir_link.py).
# Пустой EFIR_ZOOM_URL — выключено.
EFIR_ZOOM_URL = os.environ.get("EFIR_ZOOM_URL", "").strip()
EFIR_CHAT_ID = os.environ.get("EFIR_CHAT_ID", "").strip() or RELATIONSHIPS_CHAT_ID
EFIR_TRAINER = os.environ.get("EFIR_TRAINER", "АНТОН").strip().upper()
# 04.12, автор: ссылка — минута в минуту к началу эфира, удаление — за минуту до его конца.
EFIR_LEAD_MIN = int(os.environ.get("EFIR_LEAD_MIN", "0"))
EFIR_DELETE_BEFORE_END_MIN = int(os.environ.get("EFIR_DELETE_BEFORE_END_MIN", "1"))
# Воскресный эфир идёт в чате «Психостоматология №1».
EFIR_SUNDAY_CHAT_ID = os.environ.get("EFIR_SUNDAY_CHAT_ID", "").strip() or PSYTEETH_CHAT_ID


# 13.12, решение автора: статистику «с нуля» — сводка считает только строки не раньше этой даты (UTC).
# Старые строки в таблице остаются; перезапустить отсчёт — поменять дату в .env.
STATS_SINCE = os.environ.get("STATS_SINCE", "2026-12-13").strip()
