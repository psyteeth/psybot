import unittest
from datetime import date, datetime

from bot import secretary as S
from bot import zoom

VTT = """WEBVTT

1
00:00:01.250 --> 00:00:04.000
Ведущий: Привет, начинаем.

2
00:01:05.000 --> 00:01:09.500
Участник: Ну вот смотри.
"""


class ZoomTests(unittest.TestCase):
    def test_vtt_lines_in_thai_time(self):
        lines = zoom.vtt_to_lines(VTT, datetime(2026, 12, 3, 12, 1, 51))
        self.assertEqual(lines, ["[12:01:52] Ведущий: Привет, начинаем.", "[12:02:56] Участник: Ну вот смотри."])

    def test_cut_transcript_works_on_zoom_text(self):
        text = "\n".join(zoom.vtt_to_lines(VTT, datetime(2026, 12, 3, 12, 1, 51)))
        cut = S.cut_transcript(text, date(2026, 12, 3), datetime(2026, 12, 3, 12, 2), datetime(2026, 12, 3, 13))
        self.assertEqual(cut, "[12:02:56] Участник: Ну вот смотри.")

    def test_default_topic_gives_no_label_name(self):
        start = datetime(2026, 12, 3, 12, 1)
        self.assertEqual(zoom.recording_name("Иван Петров's Zoom Meeting", start), "Zoom 03.12 12-01")
        self.assertEqual(zoom.recording_name("Zoom Meeting", start), "Zoom 03.12 12-01")
        self.assertEqual(zoom.recording_name("Глафира 47", start), "Глафира 47 · Zoom 03.12 12-01")

    def test_utc_to_thai(self):
        self.assertEqual(zoom._to_th("2026-12-03T05:01:51Z"), datetime(2026, 12, 3, 12, 1, 51))

    def test_not_configured_returns_empty(self):
        import os
        saved = {k: os.environ.pop(k, None) for k in ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET")}
        try:
            self.assertEqual(zoom.transcripts(date(2026, 12, 3)), [])
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()


SHARED = "\n".join([
    "[12:00:00] Ведущий: Всем привет.",
    "[12:00:30] Ведущий: Так, Глаша, давай.",
    "[12:01:00] Глаша К: Ну у меня 47.",
    "[12:05:00] Ведущий: Ок, вот точка Б.",
    "[12:06:00] Глаша К: Да.",
    "[12:07:00] Ведущий: Итак, по Глаше итог.",
    "[12:08:00] Ведущий: Следующая.",
    "[12:08:30] Ведущий: Мотя, твоя очередь.",
    "[12:09:00] moti_x: Привет, 21 зуб.",
    "[12:15:00] Ведущий: Всё, спасибо.",
])


class SpeakerSplitTests(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(S.speaker_counts(SHARED), {"Ведущий": 7, "Глаша К": 2, "moti_x": 1})

    def test_split_keeps_intro_and_summary(self):
        parts = S.split_by_speakers(SHARED, {0: {"Глаша К"}, 1: {"moti_x"}})
        a, b = parts[0].splitlines(), parts[1].splitlines()
        self.assertIn("[12:07:00] Ведущий: Итак, по Глаше итог.", a)
        self.assertIn("[12:08:30] Ведущий: Мотя, твоя очередь.", b)
        self.assertNotIn("[12:09:00] moti_x: Привет, 21 зуб.", a)
        self.assertNotIn("[12:01:00] Глаша К: Ну у меня 47.", b)
        self.assertEqual(b[-1], "[12:15:00] Ведущий: Всё, спасибо.")

    def test_speaker_matches(self):
        self.assertTrue(S.speaker_matches("Глаша К", ["Глафира"]))
        self.assertTrue(S.speaker_matches("moti_x", ["Матильда"], "@moti_x"))
        self.assertFalse(S.speaker_matches("Ведущий", ["Глафира"], "@moti_x"))

    def test_assign_shared_recording_by_speakers_ignores_schedule(self):
        d = date(2026, 12, 3)
        # слоты по расписанию далеко от записи — делим всё равно по голосам
        slots = [S.Slot(d, datetime(2026, 12, 3, 4, 0).time(), "Глафира"), S.Slot(d, datetime(2026, 12, 3, 5, 0).time(), "Матильда")]
        tr = S.Transcript("Zoom 03.12 12-00", datetime(2026, 12, 3, 12, 0), 900, SHARED)
        nick = {1: "@moti_x"}
        who = lambda i, sp: S.speaker_matches(sp, [slots[i].name], nick.get(i, ""))
        out = S.assign_transcripts(slots, [tr], who_of=who)
        self.assertEqual(set(out), {0, 1})
        self.assertIn("Глаша К: Ну у меня 47", out[0][0].text)
        self.assertIn("moti_x: Привет", out[1][0].text)
        self.assertEqual([s.name for s in out[0][0].shared_with], ["Матильда"])

    def test_no_speakers_known_falls_back_to_time(self):
        d = date(2026, 12, 3)
        slots = [S.Slot(d, datetime(2026, 12, 3, 8, 0).time(), "Петя")]  # 08:00 МСК = 12:00 Таиланд
        tr = S.Transcript("Zoom 03.12 12-00", datetime(2026, 12, 3, 12, 0), 900, SHARED)
        out = S.assign_transcripts(slots, [tr], who_of=lambda i, sp: False)
        self.assertEqual(out[0][0].text, SHARED)


def _rec(lines):
    return "\n".join(f"[12:{k // 60:02d}:{k % 60:02d}] {sp}: реплика {k}" for k, sp in enumerate(lines))


class SpeakerPlanTests(unittest.TestCase):
    def setUp(self):
        d = date(2026, 12, 3)
        # 08:00 / 08:15 МСК = 12:00 / 12:15 Таиланд; 10:15 — другой созвон, вне записи
        self.slots = [S.Slot(d, datetime(2026, 12, 3, 8, 0).time(), "Глафира"),
                      S.Slot(d, datetime(2026, 12, 3, 8, 15).time(), "Матильда"),
                      S.Slot(d, datetime(2026, 12, 3, 10, 15).time(), "Петя")]
        seq = ["Хост"] * 3 + ["Глаша К"] * 10 + ["Хост"] * 4 + ["Телефон 7"] * 10 + ["Хост"] * 3 + ["Кто-то"] * 2
        self.tr = S.Transcript("Zoom 03.12 12-00", datetime(2026, 12, 3, 12, 0), 1800, _rec(seq))
        self.who = lambda i, sp: S.speaker_matches(sp, [self.slots[i].name])

    def test_host_is_most_lines_and_unknown_paired_by_order(self):
        plan = S.speaker_plan(self.tr, self.slots, self.who)
        self.assertEqual(plan.host, "Хост")
        self.assertEqual(plan.who, {0: {"Глаша К"}, 1: {"Телефон 7"}})
        self.assertEqual(plan.unknown, [])

    def test_unknown_when_counts_differ(self):
        slots = self.slots[:1]  # свободного слота для второго голоса нет
        plan = S.speaker_plan(self.tr, slots, lambda i, sp: S.speaker_matches(sp, [slots[i].name]))
        self.assertEqual(plan.unknown, ["Телефон 7"])

    def test_staff_never_paired(self):
        plan = S.speaker_plan(self.tr, self.slots, self.who, staff=lambda sp: sp == "Телефон 7")
        self.assertEqual(plan.who, {0: {"Глаша К"}})
        self.assertEqual(plan.unknown, [])

    def test_assign_uses_plan(self):
        out = S.assign_transcripts(self.slots, [self.tr], who_of=self.who)
        self.assertEqual(set(out), {0, 1})
        self.assertIn("Телефон 7", out[1][0].text)


class TranscriptCellTests(unittest.TestCase):
    def test_labels_replaced(self):
        from datetime import date
        text = "[12:00:01] Антон Казаков: Привет\n[12:00:05] Ира Л: Привет\nпродолжение"
        cell = S.transcript_cell(date(2026, 12, 4), text, {"Антон Казаков": "Тренер", "Ира Л": "@ira"})
        lines = cell.splitlines()
        self.assertTrue(lines[0].startswith("Созвон 04.12.2026, расшифровка Zoom"))
        self.assertEqual(lines[1], "[12:00:01] Тренер: Привет")
        self.assertEqual(lines[2], "[12:00:05] @ira: Привет")
        self.assertEqual(lines[3], "продолжение")

    def test_long_is_cut(self):
        from datetime import date
        cell = S.transcript_cell(date(2026, 12, 4), "[12:00:01] X: " + "a" * 60000, {})
        self.assertLessEqual(len(cell), S.TRANSCRIPT_CELL_MAX + 20)

    def test_names(self):
        own = "[1] x\n" + "\n".join(["[12:00:01] Олег: a"] * 3 + ["[12:00:02] Антон: b"] * 5 + ["[12:00:03] Ира Л: c"] * 4)
        other = "\n".join(["[11:00:01] Олег: a"] * 20 + ["[11:00:02] Антон: b"] * 30)
        names = S.transcript_names(own, [("@oleg", other)], "@ira")
        self.assertEqual(names, {"Олег": "@oleg", "Антон": "Тренер", "Ира Л": "@ira"})
