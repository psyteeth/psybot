"""Созвоны других тренеров (Гульназ, Яна, Таня…) с той же Zoom-ссылки.

Владелец (04.12.2026): все тренеры ведут эфиры через один Zoom, записи и расшифровки идут в одно
облако. Записи Антона разбирает секретарь (secretary_bot), записи других тренеров — сюда:
каждый созвон с участником — строка во вкладке «Тренер_<Имя>» таблицы участников, чтобы видеть,
как работает тренер, куда ведёт людей и какими они становятся.

Чья запись — по сетке эфиров: тренер, чьи 15-минутные слоты запись перекрывает дольше всех.
Внутри записи — как у Антона: ведущий = подпись с наибольшим числом реплик, участники — по имени
из сетки или по порядку со слотами. Кнопок владельцу нет: неузнанный голос идёт строкой с подписью Zoom.

В логи не пишутся имена: только счётчики и метки тренеров.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from bot import secretary as S

TAB_PREFIX = "Тренер_"
COLUMNS = ["дата", "время_мск", "участник", "ник_tg", "зуб", "что_делали", "куда_ведёт",
           "в_начале", "в_конце", "фразы", "запись"]
HINT = ["дд.мм.гггг", "слот из сетки эфиров", "имя из сетки или подпись Zoom", "если нашёлся в «Участниках»",
        "главный зуб", "техника: калибровка, разбор, диагностика…", "к какому состоянию / решению ведёт тренер",
        "состояние человека в начале", "состояние в конце", "1–2 характерные фразы тренера и участника",
        "файл записи Zoom"]
LLM_FIELDS = ["что_делали", "куда_ведёт", "в_начале", "в_конце", "фразы", "зуб"]


def tab_title(trainer: str) -> str:
    """«ГУЛЬНАЗ» → «Тренер_Гульназ»."""
    return TAB_PREFIX + trainer.strip().capitalize()


def trainer_of(tr: S.Transcript, slots: list[S.Slot]) -> str:
    """Тренер, чьи слоты дня запись перекрывает дольше всех; пусто — ни один слот не задет."""
    score: dict[str, timedelta] = {}
    for s in slots:
        if s.day != tr.start_th.date() or not s.trainer:
            continue
        s_end = s.start_th + timedelta(minutes=S.SLOT_MINUTES)
        ov = min(tr.end_th, s_end) - max(tr.start_th, s.start_th)
        if ov > timedelta(0):
            score[s.trainer] = score.get(s.trainer, timedelta(0)) + ov
    return max(score, key=lambda t: score[t]) if score else ""


def is_other_trainer(tr: S.Transcript, slots: list[S.Slot], own: str) -> bool:
    t = trainer_of(tr, slots)
    return bool(t) and t != own.upper()


@dataclass
class Piece:
    slot: S.Slot | None   # слот сетки; None — голос не сопоставлен
    who: str              # имя из сетки или подпись Zoom
    text: str
    key: str              # файл записи + кто — чтобы не писать дважды


def pieces(tr: S.Transcript, slots: list[S.Slot]) -> list[Piece]:
    """Запись тренера → куски по участникам. slots — слоты этого тренера в этот день."""
    def who_of(i: int, sp: str) -> bool:
        return S.speaker_matches(sp, [slots[i].name])

    counts = S.speaker_counts(tr.text)
    if not counts:  # нет подписей говорящих — одна запись целиком
        s = next((x for x in slots if S._covers(tr, x, timedelta(minutes=5))), None)
        who = s.name if s else "?"
        return [Piece(s, who, tr.text, f"{tr.file}|{S.norm(who)}")]
    plan = S.speaker_plan(tr, slots, who_of)
    groups: dict[int, set[str]] = dict(plan.who)
    for k, sp in enumerate(plan.unknown):
        groups[-(k + 1)] = {sp}  # неузнанный голос — отрицательный ключ
    out = []
    for key, text in S.split_by_speakers(tr.text, groups).items():
        if key >= 0:
            s, who = slots[key], slots[key].name
        else:
            s, who = None, next(iter(groups[key]))
        out.append(Piece(s, who, text, f"{tr.file}|{S.norm(who)}"))
    out.sort(key=lambda p: tr.text.find(p.text[:200]))
    return out


SYSTEM_PROMPT = """Ты — секретарь школы психостоматологии. Перед тобой кусок расшифровки созвона тренера с одним
участником (время — Таиланд). Владелец школы хочет понимать, как работает этот тренер: что он делает с
человеком, куда его ведёт и каким человек становится к концу.

Ответ — только JSON-объект с ключами:
- "что_делали": техника и ход созвона одной-двумя фразами (калибровка — какая, разбор, диагностика, просто разговор);
- "куда_ведёт": к какому состоянию, выводу или решению тренер подводит человека;
- "в_начале": состояние человека в начале (его словами, если есть);
- "в_конце": состояние в конце;
- "фразы": 1–2 характерные фразы тренера и/или участника, дословно, через « / »;
- "зуб": номер зуба FDI, если звучит, иначе "".
Пиши коротко, живым языком, без диагнозов. Не выдумывай: чего нет в записи — "уточнить"."""


def row_for(piece: Piece, data: dict, participant: S.Participant | None, tr: S.Transcript) -> dict:
    s = piece.slot
    tooth = (data.get("зуб") or "").strip() or (participant.fields.get("главный_зуб", "") if participant else "")
    row = {
        "дата": S.fmt_date(tr.start_th.date()),
        "время_мск": s.hhmm if s else (tr.start_th - S.TH_MINUS_MSK).strftime("%H:%M"),
        "участник": piece.who,
        "ник_tg": participant.nick if participant else "",
        "зуб": tooth,
        "запись": tr.file,
    }
    for k in LLM_FIELDS:
        if k != "зуб":
            row[k] = str(data.get(k) or "уточнить").strip()
    return row
