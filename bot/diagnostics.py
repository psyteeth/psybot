"""Новичок после диагностики → «Участники» (статус после_диагностики) и «Карточки».

Два источника:
- таблица диагностик (Google Form «Form Responses 1»): бот раз в час смотрит новые строки;
- сообщение бота-Анализатора, которое Антон пересылает секретарю:
    👤 @nick
    🦷 Зуб: 47
    🤡 точка А: …
    😎 точка Б: …
    ⚡ триггер: …

Правило владельца (03.12.2026): ника нет в «Участниках» — новая строка (ник, зубы/главный_зуб,
статус «после_диагностики», показ_на_сайте «да»); в «Карточках» строка ник+зуб с триггером и
точками А/Б, чего нет — «уточнить». Ник уже есть — статус не трогаем, только карточка зуба.
Сайт по статусу рисует пригласительную карточку.
"""
from __future__ import annotations

import re
from urllib.parse import quote
from dataclasses import dataclass
from datetime import datetime

from bot import secretary as S

STATUS_NEW = "после_диагностики"
UNKNOWN = "уточнить"

# Сайт «Психостоматология вживую»: карточка человека — LIVE_SITE#p=<персонаж>.
LIVE_SITE = "https://live.psyteeth.ru/"
# ники персонажей — те же списки, что у сайта (psylive/apps_script/live.gs, POOLS).
# Новичок после диагностики известен только по @нику, пол не знаем → нейтральные «u», потом f/m.
POOLS = {
  "f": [
    "Паулетта", "Хуетта", "Жоржетта", "Розетта", "Мариэтта", "Бернадетта", "Кончита", "Пепита", "Хуанита",
    "Николетта", "Лауретта", "Каролетта", "Мерседес", "Габриэлла", "Анхелита", "Долорес", "Эсмеральда",
    "Пилар", "Химена", "Лупита", "Марисоль", "Росита", "Палома", "Консуэла", "Хосефина", "Эсперанса",
    "Флоренсия", "Касандра", "Лусия", "Соледад", "Ампаро", "Аурелия", "Беатрис", "Кармелита", "Клементина",
    "Доминга", "Эулалия", "Фелисидад", "Грасиела", "Исабелита", "Хасинта", "Леонор", "Макарена", "Нативидад",
    "Перлита", "Ремедиос", "Сусанита", "Тринидад", "Урсулина", "Ханита", "Жозефина", "Фернанда", "Чикита",
    "Пакита", "Ракель", "Марибель", "Милана",
  ],
  "m": [
    "Хуанито", "Педрито", "Панчо", "Рикардо", "Лоренцо", "Густаво", "Бенито", "Родриго", "Сантьяго",
    "Фернандо", "Альфонсо", "Эрнесто", "Мигелито", "Хорхе", "Диего", "Рамон", "Эмилио", "Фелипе", "Гонсало",
    "Игнасио", "Хоакин", "Леандро", "Мануэло", "Начо", "Орасио", "Пако", "Рафаэль", "Тито", "Умберто",
    "Висенте", "Хавьер", "Альберто", "Карлито", "Эстебан", "Фаусто", "Херардо", "Исидро", "Хасинто",
    "Лусиано", "Марсело", "Норберто", "Октавио", "Пруденсио", "Кирино", "Рамиро", "Сальвадор", "Теодоро",
    "Уго", "Вальдо", "Хенаро", "Аурелио", "Бальтасар", "Касимиро", "Доминго", "Энрике", "Фабрисио", "Гаспар",
  ],
  "u": [
    "Санчес", "Гонсалес", "Родригес", "Мендес", "Лопес", "Перес", "Мартинес", "Эрнандес", "Рамирес",
    "Торрес", "Флорес", "Ривера", "Гомес", "Диас", "Крус", "Моралес", "Ортис", "Гутьеррес", "Чавес", "Рамос",
  ],
}
DIAG_SPREADSHEET_ID = "169GEIC2ZXFzx0s5Foe9QfLk_YL5U-_1pAvt-Y4i9iyc"
DIAG_SHEET_GID = 2032919154

# колонки формы
COL_TS, COL_TOOTH, COL_WHO, COL_A, COL_B = 0, 2, 3, 5, 6


@dataclass
class Diagnosis:
    who: str          # как записано: @ник или имя
    tooth: str
    point_a: str = ""
    point_b: str = ""
    trigger: str = ""
    key: str = ""     # чтобы не обрабатывать дважды
    when: str = ""

    @property
    def nick(self) -> str:
        w = self.who.strip()
        if w.startswith("@"):
            return "@" + w.lstrip("@").split()[0]
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", w):
            return "@" + w  # ник без собачки
        return ""


def _tooth(s: str) -> str:
    m = re.search(r"\b([1-4][1-8])\b", s or "")
    return m.group(1) if m else ""


def from_sheet(values: list[list[str]]) -> list[Diagnosis]:
    out = []
    for row in values[1:]:
        row = list(row) + [""] * 8
        ts, who, tooth = row[COL_TS].strip(), row[COL_WHO].strip(), _tooth(row[COL_TOOTH])
        if not ts or not who or not tooth:
            continue
        out.append(Diagnosis(who=who, tooth=tooth, point_a=row[COL_A].strip(), point_b=row[COL_B].strip(),
                             key=f"sheet:{ts}|{tooth}|{S.norm(who)}", when=ts))
    return out


def sheet_time(ts: str) -> datetime | None:
    for fmt in ("%m/%d/%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S"):
        try:
            return datetime.strptime(ts.strip(), fmt)
        except ValueError:
            pass
    return None


_FIELD = {
    "point_a": re.compile(r"точка\s*а\s*:\s*(.*)", re.I),
    "point_b": re.compile(r"точка\s*б\s*:\s*(.*)", re.I),
    "trigger": re.compile(r"триггер\s*:\s*(.*)", re.I),
    "tooth": re.compile(r"зуб\s*:?\s*([1-4][1-8])\b", re.I),
}
_NICK = re.compile(r"@([A-Za-z0-9_]{4,})")


def parse_analyzer(text: str) -> Diagnosis | None:
    """Сообщение Анализатора → диагностика. Нужны ник, зуб и хотя бы одна точка."""
    nick = tooth = ""
    got: dict[str, str] = {}
    for line in (text or "").splitlines():
        if not nick:
            m = _NICK.search(line)
            if m:
                nick = "@" + m.group(1)
        for k, rx in _FIELD.items():
            m = rx.search(line)
            if m and k not in got:
                got[k] = m.group(1).strip()
    tooth = got.pop("tooth", "")
    if not nick or not tooth or not (got.get("point_a") or got.get("point_b")):
        return None
    return Diagnosis(who=nick, tooth=tooth, key=f"analyzer:{S.norm(nick)}|{tooth}", **got)


@dataclass
class Plan:
    participant_row: dict | None = None   # новая строка «Участников»
    card_new: dict | None = None          # новая строка «Карточек»
    card_fill: dict | None = None         # колонка → текст для существующей карточки (только пустые/«уточнить»)
    card_row: int | None = None           # номер строки карточки в листе (1-based)
    who_label: str = ""
    persona: str = ""                     # ник персонажа на сайте → ссылка на карточку
    existing: bool = False                # человек уже в «Участниках»
    unknown_person: bool = False          # ни ника, ни совпадения по имени — не заводим


def plan(d: Diagnosis, participants: list[S.Participant], card_values: list[list[str]],
         site_names: list[str] | tuple = ()) -> Plan:
    """site_names — ники, уже занятые на сайте (data/live.json), чтобы новому персонажу не дать чужой."""
    p = Plan()
    nick = d.nick
    person = None
    if nick:
        person = next((x for x in participants if x.nick and S.norm(x.nick).lstrip("@") == S.norm(nick).lstrip("@")), None)
    else:
        m = S.match_participant(d.who, participants)
        person = m.participant if m.status == "ok" else None
        if person is None:
            p.unknown_person = True
            p.who_label = d.who
            return p
        nick = person.nick
    p.existing = person is not None
    p.who_label = nick or d.who
    if person is None:
        taken = [(x.fields.get("персонаж") or "").strip() for x in participants] + list(site_names)
        p.persona = free_persona(taken)
        p.participant_row = {"ник_tg": nick, "зубы": d.tooth, "главный_зуб": d.tooth,
                             "статус": STATUS_NEW, "показ_на_сайте": "да"}
        if p.persona:
            p.participant_row["персонаж"] = p.persona
    else:
        p.persona = (person.fields.get("персонаж") or "").strip().strip("—-").strip()
    fields = {"триггер": d.trigger, "точка_А": d.point_a, "точка_Б": d.point_b}
    key_nick = nick or (person.name if person else d.who)
    i = card_index(card_values, key_nick, d.tooth)
    if i is None:
        p.card_new = {"ник_tg": key_nick, "зуб": d.tooth, **{k: v or UNKNOWN for k, v in fields.items()}}
    else:
        header = [h.strip() for h in card_values[0]]
        row = list(card_values[i]) + [""] * len(header)
        fill = {k: v for k, v in fields.items()
                if v and k in header and row[header.index(k)].strip() in ("", UNKNOWN)}
        if fill:
            p.card_fill, p.card_row = fill, i + 1
    return p


def free_persona(taken) -> str:
    """Первый свободный ник: сначала нейтральные, потом женские и мужские."""
    busy = {S.norm(n) for n in taken if n}
    for g in ("u", "f", "m"):
        for n in POOLS[g]:
            if S.norm(n) not in busy:
                return n
    return ""


def card_link(persona: str) -> str:
    return LIVE_SITE + "#p=" + quote(persona) if persona else ""


def card_index(values: list[list[str]], nick: str, tooth: str) -> int | None:
    """Строка карточки (0-based) ровно с этим ником и зубом — другой зуб того же человека не годится."""
    if not values:
        return None
    header = [h.strip() for h in values[0]]
    if "ник_tg" not in header or "зуб" not in header:
        return None
    ni, ti, key = header.index("ник_tg"), header.index("зуб"), S.norm(nick).lstrip("@")
    for i, row in enumerate(values[1:], 1):
        row = list(row) + [""] * len(header)
        if key and S.norm(row[ni]).lstrip("@") == key and _tooth(row[ti]) == tooth:
            return i
    return None


def card_row_full(header: list[str], partial: dict) -> dict:
    """Новая карточка: всё, что не дали, — «уточнить» (кроме портрета)."""
    return {h: partial.get(h, "" if h in ("портрет_зуба", "путь_роста") else UNKNOWN) for h in header if h}
