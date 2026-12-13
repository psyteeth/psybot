import unittest
from datetime import date, datetime, time

from bot import secretary as S
from bot import trainers as T

DAY = date(2026, 12, 4)


def slot(hhmm, name, trainer):
    h, m = map(int, hhmm.split(":"))
    return S.Slot(day=DAY, time_msk=time(h, m), name=name, trainer=trainer)


SLOTS = [
    slot("08:45", "Аня", "АНТОН"), slot("09:00", "Камила", "АНТОН"),
    slot("15:00", "Оля", "ГУЛЬНАЗ"), slot("15:15", "Вика", "ГУЛЬНАЗ"),
]


def lines(start_h, start_m, seq):
    out, s = [], start_m * 60
    for who, n in seq:
        for _ in range(n):
            out.append(f"[{start_h:02d}:{s // 60 % 60:02d}:{s % 60:02d}] {who}: реплика {who} номер {s}")
            s += 10
    return "\n".join(out)


class TrainerOfTests(unittest.TestCase):
    def tr(self, h, m, minutes, text="x"):
        return S.Transcript(file="Zoom", start_th=datetime(2026, 12, 4, h, m), duration_sec=minutes * 60, text=text)

    def test_recording_in_other_trainer_block(self):
        tr = self.tr(19, 0, 40)  # 15:00 МСК = 19:00 Таиланд
        self.assertEqual(T.trainer_of(tr, SLOTS), "ГУЛЬНАЗ")
        self.assertTrue(T.is_other_trainer(tr, SLOTS, "АНТОН"))

    def test_own_recording_stays(self):
        tr = self.tr(12, 40, 30)
        self.assertEqual(T.trainer_of(tr, SLOTS), "АНТОН")
        self.assertFalse(T.is_other_trainer(tr, SLOTS, "Антон"))

    def test_recording_outside_any_block_stays_with_secretary(self):
        tr = self.tr(22, 0, 30)
        self.assertEqual(T.trainer_of(tr, SLOTS), "")
        self.assertFalse(T.is_other_trainer(tr, SLOTS, "АНТОН"))

    def test_tab_title(self):
        self.assertEqual(T.tab_title("ГУЛЬНАЗ"), "Тренер_Гульназ")


class PiecesTests(unittest.TestCase):
    def test_group_efir_interleaved(self):
        text = "\n".join([
            "[19:01:00] Анна: привет", "[19:01:10] Яна: и я тут", "[19:02:00] Гуля: Аня, что у тебя?",
            "[19:02:10] Анна: свекровь", "[19:02:20] Гуля: что чувствуешь?", "продолжение мысли",
            "[19:03:00] Яна: а у меня муж", "[19:03:10] Гуля: Яна, расскажи", "[19:04:00] Анна: ещё про свекровь",
            "[19:04:10] Гуля: да, Аня",
        ])
        got = T.dialogues(text, {0: {"Анна"}, 1: {"Яна"}}, "Гуля")
        self.assertEqual(got[0].splitlines(), ["[19:01:00] Анна: привет", "[19:02:10] Анна: свекровь",
                                                "[19:02:20] Гуля: что чувствуешь?", "продолжение мысли",
                                                "[19:04:00] Анна: ещё про свекровь", "[19:04:10] Гуля: да, Аня"])
        self.assertEqual(got[1].splitlines(), ["[19:01:10] Яна: и я тут", "[19:02:00] Гуля: Аня, что у тебя?",
                                                "[19:03:00] Яна: а у меня муж", "[19:03:10] Гуля: Яна, расскажи"])

    def test_find_participant_by_similar_name(self):
        ps = [S.Participant(5, {"ник_tg": "@Irralvova", "имя": "Ира", "персонаж": "Уставашка"}),
              S.Participant(6, {"ник_tg": "@krosman_k", "имя": "Ксюха", "персонаж": "Ариэль"})]
        p = T.find_participant("Ирра", ps)
        self.assertEqual(p.nick if p else None, "@Irralvova")

    def test_split_by_name_and_unknown_voice(self):
        text = lines(19, 0, [("Гульназ", 20), ("Оля Петрова", 15), ("Гульназ", 20), ("iPhone", 12), ("Гульназ", 10)])
        tr = S.Transcript(file="Zoom 04.12 19-00", start_th=datetime(2026, 12, 4, 19, 0), duration_sec=40 * 60, text=text)
        g = [s for s in SLOTS if s.trainer == "ГУЛЬНАЗ"]
        ps = T.pieces(tr, g)
        self.assertEqual([p.who for p in ps], ["Оля", "Вика"])  # второй голос — по порядку во второй слот
        self.assertIn("Оля Петрова:", ps[0].text)
        self.assertNotIn("iPhone:", ps[0].text)
        self.assertIn("iPhone:", ps[1].text)
        self.assertNotEqual(ps[0].key, ps[1].key)

    def test_unknown_when_counts_differ(self):
        text = lines(19, 0, [("Гульназ", 20), ("Икс", 12), ("Гульназ", 5), ("Игрек", 12), ("Гульназ", 5), ("Зет", 12)])
        tr = S.Transcript(file="Z", start_th=datetime(2026, 12, 4, 19, 0), duration_sec=30 * 60, text=text)
        ps = T.pieces(tr, [s for s in SLOTS if s.trainer == "ГУЛЬНАЗ"])
        self.assertEqual([p.who for p in ps], ["Икс", "Игрек", "Зет"])
        self.assertTrue(all(p.slot is None for p in ps))

    def test_row_for_fills_unknown(self):
        tr = S.Transcript(file="Z", start_th=datetime(2026, 12, 4, 19, 0), duration_sec=60, text="")
        row = T.row_for(T.Piece(SLOTS[2], "Оля", "t", "k"), {"что_делали": "калибровка"}, None, tr)
        self.assertEqual(row["время_мск"], "15:00")
        self.assertEqual(row["что_делали"], "калибровка")
        self.assertEqual(row["куда_ведёт"], "уточнить")
        self.assertEqual(row["дата"], S.fmt_date(DAY))


if __name__ == "__main__":
    unittest.main()


class MissingEfirTests(unittest.TestCase):
    """13.12: через час после эфира другого тренера без записи Zoom — вопрос автору."""

    def tr(self, h, m, minutes):
        return S.Transcript(file="Zoom", start_th=datetime(2026, 12, 4, h, m), duration_sec=minutes * 60, text="x")

    def test_no_recording_hour_after_end(self):
        # Гульназ 15:00–15:30 МСК = 19:00–19:30 Таиланд; через час — 20:30
        miss = T.missing_efirs(SLOTS, [], "АНТОН", datetime(2026, 12, 4, 20, 31))
        self.assertEqual([(t, a.hhmm, b.hhmm) for t, a, b in miss], [("ГУЛЬНАЗ", "15:00", "15:15")])

    def test_too_early(self):
        self.assertEqual(T.missing_efirs(SLOTS, [], "АНТОН", datetime(2026, 12, 4, 20, 20)), [])

    def test_recording_found(self):
        self.assertEqual(T.missing_efirs(SLOTS, [self.tr(19, 2, 25)], "АНТОН", datetime(2026, 12, 4, 21, 0)), [])
