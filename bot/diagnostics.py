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
from dataclasses import dataclass
from datetime import datetime

from bot import secretary as S

STATUS_NEW = "после_диагностики"
UNKNOWN = "уточнить"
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
    existing: bool = False                # человек уже в «Участниках»
    unknown_person: bool = False          # ни ника, ни совпадения по имени — не заводим


def plan(d: Diagnosis, participants: list[S.Participant], card_values: list[list[str]]) -> Plan:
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
        p.participant_row = {"ник_tg": nick, "зубы": d.tooth, "главный_зуб": d.tooth,
                             "статус": STATUS_NEW, "показ_на_сайте": "да"}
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
