"""Тесты «Секретаря созвонов»: разбор таблиц, сопоставление, расшифровки, доводка строк и сквозной
прогон дня на фейковых Google / Telegram / Claude (сеть не нужна).

Запуск из корня psybot:  .venv/bin/python -m unittest tests.test_secretary -v
Все имена — выдуманные."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import date, datetime, time
from types import SimpleNamespace

from bot import db

db.DB_PATH = os.path.join(tempfile.mkdtemp(), "secretary_test.db")
db.init_db()

from bot import secretary as S  # noqa: E402
from bot import secretary_bot as SB  # noqa: E402
from bot import secretary_db as sdb  # noqa: E402

sdb.init()


def efiry_grid() -> list[list[str]]:
    """Как в живой таблице: A — день недели, B — тренер, недели по три колонки [дата|время|имя]."""
    w = 14
    rows = [[""] * w for _ in range(12)]
    rows[0][1] = "ТРЕНЕРЫ"
    rows[0][5], rows[0][8] = "НЕДЕЛЯ 23 - 29 ноября", "НЕДЕЛЯ 30 ноября"
    # ЧТ 26 ноября (колонки F,G,H), блок Антона
    rows[1][0], rows[1][1] = "ЧТ", "АНТОН ❤️ ОРАКУЛ ❤️ ПО ДУШАМ"
    rows[1][5], rows[1][6], rows[1][7] = "26 ноября", "8:00", "Глафира"
    rows[2][6], rows[2][7] = "8:15", "Дуся Х"
    rows[3][6], rows[3][7] = "8:30", "Фекла"
    rows[4][6], rows[4][7] = "8:45", ""  # пустой слот
    # тот же день, блок другого тренера
    rows[5][1] = "ЗОЯ ❤️ СКАЗКИ"
    rows[5][6], rows[5][7] = "20:00", "Василиса"
    # ПТ — даты в колонке F нет (выход за начало дня не должен дать дату четверга)
    rows[6][0], rows[6][1] = "ПТ", "АНТОН ❤️"
    rows[6][6], rows[6][7] = "8:30", "Марфа"
    # ВС 30 ноября в следующей неделе (I,J,K), заголовок эфира без времени слева
    rows[8][0], rows[8][1] = "ВС", "АНТОН ❤️ ПОПИЗДЕЛКИ"
    rows[8][8], rows[8][9] = "30 ноября", "Эфир в Психостоматологии"
    rows[9][9], rows[9][10] = "7:07", "@marfa_m"
    return rows


PARTICIPANTS = [
    S.PARTICIPANT_COLUMNS,
    ["@nick", "Дуся", "Персонаж"] + [""] * 15,  # строка подсказок
    ["@glafira_g", "Глафира", "Паулетта", "ж", "текущий", "", "Антон", "46", "46", "", "", "", "", "мама", "", "", "да", ""],
    ["@dusya_one", "Дуся", "", "ж"] + [""] * 14,
    ["@dusya_two", "Евдокия", "", "ж"] + [""] * 14,
    ["@marfa_m", "Марфа", "", "ж"] + [""] * 14,
]


class EfiryTests(unittest.TestCase):
    def test_tab_title_with_trailing_spaces(self):
        titles = ["НОЯБРЬ 2026 ", "ОКТЯБРЬ 2026  ", "НОЯБРЬ "]
        self.assertEqual(S.efiry_tab_title(titles, date(2026, 11, 26)), "НОЯБРЬ 2026 ")
        self.assertIsNone(S.efiry_tab_title(titles, date(2026, 12, 1)))

    def test_grid(self):
        slots = S.parse_efiry_grid(efiry_grid(), 2026, 11)
        got = [(s.day.day, s.hhmm, s.name, s.trainer) for s in slots]
        self.assertIn((26, "08:00", "Глафира", "АНТОН"), got)
        self.assertIn((26, "08:15", "Дуся Х", "АНТОН"), got)
        self.assertIn((26, "20:00", "Василиса", "ЗОЯ"), got)
        self.assertIn((30, "07:07", "@marfa_m", "АНТОН"), got)
        self.assertFalse(any(name == "Марфа" for _, _, name, _ in got), "пятница без даты не должна взять дату четверга")
        self.assertFalse(any("Эфир" in name for _, _, name, _ in got))
        self.assertEqual(sum(1 for g in got if g[0] == 26), 4)  # пустой слот 8:45 пропущен

    def test_day_filter_trainer_and_until(self):
        slots = S.parse_efiry_grid(efiry_grid(), 2026, 11)
        day = S.slots_for_day(slots, date(2026, 11, 26), "АНТОН")
        self.assertEqual([s.hhmm for s in day], ["08:00", "08:15", "08:30"])
        self.assertEqual(len(S.slots_for_day(slots, date(2026, 11, 26), "")), 4)
        early = S.slots_for_day(slots, date(2026, 11, 26), "АНТОН", until_msk=time(8, 10))
        self.assertEqual([s.hhmm for s in early], ["08:00"])

    def test_slot_thai_time(self):
        s = S.Slot(date(2026, 11, 26), time(8, 45), "x")
        self.assertEqual(s.start_th, datetime(2026, 11, 26, 12, 45))

    def test_year_rollover(self):
        self.assertEqual(S._parse_day("1 января", 2026, 12), date(2027, 1, 1))
        self.assertEqual(S._parse_day("31 декабря", 2027, 1), date(2026, 12, 31))


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.ps = S.parse_participants(PARTICIPANTS)

    def test_data_from_third_row(self):
        self.assertEqual([p.row for p in self.ps], [3, 4, 5, 6])
        self.assertNotIn("@nick", [p.nick for p in self.ps])

    def test_surname_in_grid(self):
        ps = self.ps + S.parse_participants([S.PARTICIPANT_COLUMNS, [""] * 18,
                                             ["@anfisa_p", "Анфиса Певучая", "", "ж"] + [""] * 14])
        self.assertEqual(S.match_participant("Певучая", ps).participant.nick, "@anfisa_p")
        self.assertEqual(S.match_participant("Глафира", ps).participant.nick, "@glafira_g")

    def test_exact_and_diminutive(self):
        self.assertEqual(S.match_participant("Глафира", self.ps).participant.nick, "@glafira_g")
        self.assertEqual(S.match_participant("Марфа ❤️", self.ps).participant.nick, "@marfa_m")

    def test_nick(self):
        self.assertEqual(S.match_participant("@dusya_two", self.ps).participant.nick, "@dusya_two")
        self.assertEqual(S.match_participant("dusya_one", self.ps).participant.nick, "@dusya_one")

    def test_ambiguous_not_guessed(self):
        m = S.match_participant("Дуся Х", self.ps)  # «Дуся» и «Евдокия» — одно имя, двое в таблице
        self.assertEqual(m.status, "ambiguous")
        self.assertEqual({p.nick for p in m.candidates}, {"@dusya_one", "@dusya_two"})
        self.assertIsNone(m.participant)

    def test_none(self):
        self.assertEqual(S.match_participant("Фекла", self.ps).status, "none")

    def test_initial_narrows_namesakes(self):
        rows = [S.PARTICIPANT_COLUMNS, [""] * 18,
                ["@glasha_ha", "Глаша", "Хризантема", "ж"] + [""] * 14,
                ["@Glafira_coach", "Глафира", "Паулетта", "ж"] + [""] * 14,
                ["@glafira77", "Глафира", "", "ж"] + [""] * 14]
        ps = S.parse_participants(rows)
        self.assertEqual(S.match_participant("Глаша Х", ps).participant.nick, "@glasha_ha")  # персонаж
        self.assertEqual(S.match_participant("Глаша Ц", ps).participant.nick, "@Glafira_coach")  # ник _coach
        self.assertEqual(S.match_participant("Глаша Б", ps).status, "ambiguous")


class TranscriptTests(unittest.TestCase):
    def test_recording_name(self):
        start, label = S.parse_recording_name("Meeting in Yandex Telemost 26.11.26 12-48-05 — recording.webm")
        self.assertEqual(start, datetime(2026, 11, 26, 12, 48, 5))
        self.assertEqual(label, "")
        start, label = S.parse_recording_name("Глафира 26.11.webm")
        self.assertIsNone(start)
        self.assertEqual(label, "Глафира 26.11")

    def test_whisper_output_and_lines(self):
        out = "[00:00:00.000 --> 00:00:04.200]   Привет.\n[00:01:05.500 --> 00:01:09.000]  Мама говорит: хватит лежать.\nшум\n"
        segs = S.parse_whisper_output(out)
        self.assertEqual(segs, [(0.0, "Привет."), (65.5, "Мама говорит: хватит лежать.")])
        lines = S.format_transcript_lines(segs, datetime(2026, 11, 26, 12, 0, 0))
        self.assertEqual(lines, ["[12:00:00] Привет.", "[12:01:05] Мама говорит: хватит лежать."])

    def test_chunk(self):
        text = "\n".join(["x" * 30] * 10)
        parts = S.chunk_text(text, size=100)
        self.assertTrue(all(len(p) <= 100 for p in parts))
        self.assertEqual("\n".join(parts), text)

    def test_transcripts_from_values_joins_parts(self):
        values = [S.TRANSCRIPTS_HEADER,
                  ["f.webm", "26.11.2026", "12:00:00", "900", "2", "вторая"],
                  ["f.webm", "26.11.2026", "12:00:00", "900", "1", "первая"]]
        [t] = S.transcripts_from_values(values)
        self.assertEqual(t.text, "первая\nвторая")
        self.assertEqual(t.end_th, datetime(2026, 11, 26, 12, 15))

    def _slots(self):
        d = date(2026, 11, 26)
        return [S.Slot(d, time(8, 0), "Глафира"), S.Slot(d, time(8, 15), "Дуся Х"), S.Slot(d, time(8, 30), "Фекла")]

    def test_assign_single_slot(self):
        tr = S.Transcript("Meeting in Yandex Telemost 26.11.26 12-01-00 — recording.webm", datetime(2026, 11, 26, 12, 1), 600, "[12:01:00] а")
        got = S.assign_transcripts(self._slots(), [tr])
        self.assertEqual(list(got), [0])
        self.assertEqual(got[0][0].shared_with, [])

    def test_assign_shared_recording_is_cut(self):
        text = "[12:02:00] про маму\n[12:16:00] про мужа\n[12:31:00] про начальника"
        tr = S.Transcript("Meeting in Yandex Telemost 26.11.26 12-00-00 — recording.webm", datetime(2026, 11, 26, 12, 0), 45 * 60, text)
        got = S.assign_transcripts(self._slots(), [tr], tolerance_min=3)
        self.assertEqual(sorted(got), [0, 1, 2])
        self.assertIn("про маму", got[0][0].text)
        self.assertNotIn("про начальника", got[0][0].text)
        self.assertIn("про мужа", got[1][0].text)
        self.assertEqual({s.name for s in got[1][0].shared_with}, {"Глафира", "Фекла"})

    def test_assign_renamed_file_by_name(self):
        tr = S.Transcript("Фекла созвон.webm", datetime(2026, 11, 26, 18, 0), 600, "текст")
        got = S.assign_transcripts(self._slots(), [tr])
        self.assertEqual(list(got), [2])


class MentionAndBlockTests(unittest.TestCase):
    def test_mentions(self):
        p = S.Participant(3, {"ник_tg": "@glafira_g", "имя": "Глафира"})
        self.assertTrue(S.mentions("Сегодня с Глафирой разобрали маму", "Глафира", p))
        self.assertTrue(S.mentions("@glafira_g молодец", "Глафира", p))
        self.assertFalse(S.mentions("Сегодня с Феклой", "Глафира", p))
        self.assertFalse(S.mentions("мариновать огурцы", "Глафира", p))

    def test_ready_block_by_sheet_header_order(self):
        com_header = S.COMMUNICATION_COLUMNS  # как в живой таблице: реакции в конце
        text = (
            "Строки для таблицы\n"
            "Лист «Калибровки» — вставить в первую пустую строку\n"
            "21.11.2026\t@nick\tуборка с мамой\tмама\tДа, мам\tВиню себя\tМам, я злюсь\t\tсозвон\tчётко\tда\n"
            "Лист «Коммуникации»\n"
            "\t21.11.2026\t@nick\tмама\tгрустный\tХватит лежать\tХорошо\tулыбка\t\t\tНе, не хочу\tшок\t\tда\t46\tсозвон\tда\tМолодец\tЧтооо?\tЧто ты себе позволяешь? / Бессовестная!\n"
        )
        got = S.parse_ready_block(text, {S.TAB_COMMUNICATIONS: com_header, S.TAB_CALIBRATIONS: S.CALIBRATION_COLUMNS})
        self.assertEqual(got[S.TAB_CALIBRATIONS][0]["точка_Б"], "Мам, я злюсь")
        c = got[S.TAB_COMMUNICATIONS][0]
        self.assertEqual(c["ответ_Б"], "Не, не хочу")
        self.assertEqual(c["портал"], "да")
        self.assertEqual(c["реакция_после_Б"], "Чтооо?")
        self.assertTrue(S.has_ready_block(text))
        self.assertFalse(S.has_ready_block("просто заметка"))


class FormattingTests(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(S.sanitize_cell("=SUM(A1)"), " =SUM(A1)")
        self.assertEqual(S.sanitize_cell("- да иди ты"), " - да иди ты")
        self.assertEqual(S.sanitize_cell("+1"), " +1")
        self.assertEqual(S.sanitize_cell("a\tb"), "a b")
        self.assertEqual(S.sanitize_cell(None), "")

    def test_na_sait_only_with_both_paths(self):
        d = date(2026, 11, 26)
        both, _ = S.finalize_communication({"ответ_А": "Да", "ответ_Б": "Нет", "на_сайт": "нет"}, d, "@x", "созвон")
        only_b, _ = S.finalize_communication({"ответ_Б": "Нет", "на_сайт": "да"}, d, "@x", "созвон")
        self.assertEqual(both["на_сайт"], "да")
        self.assertEqual(only_b["на_сайт"], "нет")
        self.assertEqual(both["дата"], "26.11.2026")
        self.assertEqual(both["ник_tg"], "@x")
        self.assertEqual(both["id"], "")

    def test_chain_cleanup(self):
        d = date(2026, 11, 26)
        r, _ = S.finalize_communication({"ответ_А": "a", "ответ_Б": "b", "реакция_после_Б": "злится",
                                         "продолжение_Б": "злится / КИЯ / в шоке / победа / ?"}, d, "@x", "созвон")
        self.assertEqual(r["реакция_после_Б"], "")
        self.assertEqual(r["продолжение_Б"], "злится / КИЯ / в шоке / победа")

    def test_calibration_defaults(self):
        r, _ = S.finalize_calibration({"точка_А": "молчу", "достоверность": "наверное"}, date(2026, 11, 26), "@x", "созвон")
        self.assertEqual(r["достоверность"], "неясно")
        self.assertEqual(r["на_сайт"], "нет")
        self.assertEqual(r["источник"], "созвон")
        self.assertEqual(r["зуб"], "уточнить")
        self.assertEqual(r["техника"], "уточнить")

    def test_calibration_tooth_and_technique(self):
        r, _ = S.finalize_calibration({"точка_А": "a", "техника": "Чужая_дудка"}, date(2026, 12, 4), "@x", "созвон", "43")
        self.assertEqual((r["зуб"], r["техника"]), ("43", "чужая_дудка"))
        r, _ = S.finalize_calibration({"точка_А": "a", "зуб": "все", "техника": "второсортная"}, date(2026, 12, 4), "@x", "созвон", "43")
        self.assertEqual((r["зуб"], r["техника"]), ("все", "уточнить"))

    def test_build_extraction_questions(self):
        p = S.Participant(3, {"ник_tg": "@glafira_g", "имя": "Глафира"})
        data = {
            "калибровки": [{"точка_А": "молчу", "точка_Б": "говорю"}, {"название": "пусто"}],
            "коммуникации": [{"адресат_роль": "начальник", "ответ_Б": "Нет", "фраза_адресата": "Сделай"}],
            "участник": {"имя": "Глафира"},
            "вопросы": ["Какой зуб: 43 или 33?"],
        }
        ex = S.build_extraction(data, date(2026, 11, 26), p, "созвон")
        self.assertEqual(len(ex.calibrations), 1)  # строка без точек выброшена
        self.assertEqual(ex.communications[0]["на_сайт"], "нет")
        self.assertIsNone(ex.participant_row)  # участник уже есть — строку не даём
        self.assertEqual(ex.questions, ["Какой зуб: 43 или 33?"])  # механических вопросов нет

    def test_dictated_nicks_and_day_mark(self):
        cal = [["дата", "ник_tg", "название"], ["ДД.ММ.ГГГГ", "чья", ""], ["26.11.2026", "@Glafira_G", "x"], ["25.11.2026", "@zoya", "y"]]
        com = [["id", "дата", "ник_tg"], ["7", "26.11.2026", "@marfa"]]
        self.assertEqual(S.dictated_nicks(date(2026, 11, 26), cal, com, []), {"glafira_g", "marfa"})
        text = S.day_list_text(date(2026, 11, 26), [S.DayItem("Глафира", "10:00", status="dictated")])
        self.assertIn("✅ Глафира 10:00 — надиктовано", text)
        story = S.story_text("Зоя", "ж", [], 0, ["один", "два", "три"])
        self.assertEqual(story.count("❓"), 2)

    def test_foreign_handle_flagged(self):
        r, q = S.finalize_calibration({"точка_А": "как @other_girl сказала"}, date(2026, 11, 26), "@me", "созвон")
        self.assertTrue(q)

    def test_row_values_and_positions(self):
        header = ["id", "дата", "ник_tg", "", "на_сайт"]
        self.assertEqual(S.row_values(header, {"id": "5", "дата": "1", "на_сайт": "да", "лишнее": "x"}), ["5", "1", "", "", "да"])
        values = [["id"], ["подсказка"], ["3"], ["x"], [""], ["12"], ["", ""]]
        self.assertEqual(S.next_comm_id(values, ["id"]), 13)
        self.assertEqual(S.first_empty_row(values), 7)
        self.assertEqual(S.first_empty_row([["h"], ["hint"]]), 3)

    def test_parse_llm_json(self):
        self.assertEqual(S.parse_llm_json('```json\n{"a": "}"}\n```'), {"a": "}"})
        self.assertEqual(S.parse_llm_json('Вот: {"a": {"b": 1}} и всё'), {"a": {"b": 1}})
        with self.assertRaises(ValueError):
            S.parse_llm_json("нет json")

    def test_texts(self):
        text = S.day_list_text(date(2026, 11, 26), [
            S.DayItem("Глафира", "10:00", rec="ok", note=False, story="full"),
            S.DayItem("Марфа", "10:15", rec="other", note=True, story="partial"),
            S.DayItem("Фекла", "10:30"),
            S.DayItem("Зоя", "10:45", status="no_call"),
        ])
        self.assertIn("Глафира 10:00   🎙✅ 💬▫️ 📖✅", text)
        self.assertIn("Марфа 10:15   🎙⚠️ 💬✅ 📖⚠️", text)
        self.assertIn("Фекла 10:30   🎙▫️ 💬▫️ 📖▫️", text)
        self.assertIn("➖ Зоя 10:45 — не было", text)
        self.assertIn("другой человек", text)
        lines = S.summary_lines("Хуанита", [{}, {}], [{"адресат_роль": "мама", "ответ_А": "Да, хорошо", "ответ_Б": "Нет, не хочу"},
                                                       {"адресат_роль": "начальник", "ответ_Б": "Нет"}], None)
        self.assertIn("• Хуанита — 2 калибровки", lines)

    def test_story_text_like_antons_report(self):
        c = {"адресат_роль": "папа", "адресат_слово": "батя", "фраза_адресата": "приходит домой", "зуб": "43",
             "ответ_А": "надо подстроиться, стать маленьким",
             "ответ_Б": "папа пришёл! буду ещё больше бегать",
             "продолжение_Б": "злится, машет кулаком / подбегает: КИЯ / в шоке, но уже не злится / с криком «победа» бежит строить вигвам"}
        t = S.story_text("Глеб", "м", [c], 1, ["Какой зуб?"])
        self.assertEqual(t.splitlines()[:9], [
            "ПО ГЛЕБУ",
            "🐲 БАТЯ приходит домой   (🦷43)",
            "👦 надо подстроиться, стать маленьким",
            "",
            "👦🦷 папа пришёл! буду ещё больше бегать",
            "🐲 БАТЯ злится, машет кулаком",
            "",
            "👦🦷 подбегает: КИЯ",
            "🐲 БАТЯ в шоке, но уже не злится",
        ])
        self.assertIn("👦🦷 с криком «победа» бежит строить вигвам", t)
        self.assertIn("＋ 1 калибровка", t)
        self.assertIn("❓ Какой зуб?", t)
        self.assertIn("точка Б — ❓ нет", S.story_text("Зоя", "ж", [{"адресат_роль": "мама", "ответ_А": "молчу"}]))
        intro = S.story_text("Зоя", "ж", [{"адресат_роль": "папа", "до_триггера": "гуляет / Чё-то поныть хочется",
                                           "фраза_адресата": "Ты чё ноешь?", "ответ_А": "сдерживаюсь"}])
        self.assertEqual(intro.splitlines()[1:3], ["👧 гуляет / Чё-то поныть хочется", "🐲 ПАПА Ты чё ноешь?"])
        row, _ = S.finalize_communication({"до_триггера": "гуляет", "ответ_А": "a", "ответ_Б": "b"}, date(2026, 11, 27), "@zoya", "созвон")
        self.assertEqual(row["до_триггера"], "гуляет")
        self.assertEqual(S.row_values(S.COMMUNICATION_COLUMNS, row)[-1], "гуляет")
        self.assertEqual(S.dative("Гульназ", "ж"), "Гульназ")
        self.assertEqual(S.dative("Ксения"), "Ксении")

    def test_recording_and_story_state(self):
        self.assertEqual(S.recording_state(0, {"Зоя": 3}, False), "other")
        self.assertEqual(S.recording_state(0, {"Зоя": 1}, False), "ok")  # одно упоминание — не повод
        self.assertEqual(S.recording_state(0, {"Зоя": 5}, True), "ok")
        self.assertEqual(S.story_state([{"адресат_роль": "мама", "ответ_А": "a", "ответ_Б": "b"}]), "full")
        self.assertEqual(S.story_state([{"адресат_роль": "мама", "ответ_А": "a"}]), "partial")
        self.assertEqual(S.story_state([]), "")


# ---------------------------------------------------------------- сквозной прогон на фейках

class FakeWS:
    def __init__(self, title, values):
        self.title = title
        self.values = [list(r) for r in values]
        self.row_count = max(len(self.values), 100)

    def get_all_values(self):
        last = 0
        for i, r in enumerate(self.values, 1):
            if any(c for c in r):
                last = i
        return [list(r) for r in self.values[:last]]

    def row_values(self, n):
        return list(self.values[n - 1]) if n <= len(self.values) else []

    def add_rows(self, n):
        self.row_count += n

    def update(self, range_name, values, value_input_option=None):
        start = int(range_name[1:])
        for i, row in enumerate(values):
            idx = start - 1 + i
            while len(self.values) <= idx:
                self.values.append([])
            self.values[idx] = list(row)

    def append_rows(self, rows, value_input_option=None, table_range=None):
        self.values = self.get_all_values() + [list(r) for r in rows]


class FakeBook:
    def __init__(self, tabs):
        self.tabs = {t: FakeWS(t, v) for t, v in tabs.items()}

    def worksheets(self):
        return list(self.tabs.values())

    def worksheet(self, title):
        import gspread
        if title not in self.tabs:
            raise gspread.WorksheetNotFound(title)
        return self.tabs[title]

    def add_worksheet(self, title, rows, cols):
        self.tabs[title] = FakeWS(title, [])
        return self.tabs[title]


class FakeClient:
    def __init__(self, books, by_name):
        self.books, self.by_name = books, by_name

    def open_by_key(self, key):
        return self.books[key]

    def open(self, title):
        return self.by_name[title]


class FakeBot:
    def __init__(self):
        self.sent = []
        self._id = 100

    async def send_message(self, chat_id, text, reply_markup=None):
        self._id += 1
        self.sent.append(SimpleNamespace(message_id=self._id, text=text, markup=reply_markup))
        return SimpleNamespace(message_id=self._id)


class FakeQueryMessage:
    def __init__(self, bot):
        self.bot = bot

    async def reply_text(self, text, **kw):
        return await self.bot.send_message(0, text)


def buttons(msg):
    return [b.callback_data for row in (msg.markup.inline_keyboard if msg.markup else []) for b in row]


class EndToEndTests(unittest.TestCase):
    DAY = date(2026, 11, 26)

    def setUp(self):
        with db.get_conn() as conn:
            for t in ("sec_days", "sec_slots", "sec_materials", "sec_chat_posts", "sec_inbox", "sec_drafts", "sec_questions", "sec_aliases"):
                conn.execute(f"DELETE FROM {t}")
        header_c = S.COMMUNICATION_COLUMNS
        self.book = FakeBook({
            S.TAB_PARTICIPANTS: PARTICIPANTS,
            S.TAB_CALIBRATIONS: [S.CALIBRATION_COLUMNS, ["подсказка"] * 11],
            S.TAB_COMMUNICATIONS: [header_c, ["подсказка"] * len(header_c), ["7", "20.11.2026", "@glafira_g"]],
            S.TAB_FACES: [["код"], ["улыбка"], ["шок"]],
            S.TAB_ROLES: [["роль"], ["мама"], ["начальник"]],
        })
        efiry = FakeBook({"НОЯБРЬ 2026 ": efiry_grid()})
        transcripts = FakeBook({S.TRANSCRIPTS_TAB: [
            S.TRANSCRIPTS_HEADER,
            ["Meeting in Yandex Telemost 26.11.26 12-01-00 — recording.webm", "26.11.2026", "12:01:00", "700", "1", "[12:02:00] Мама: хватит лежать. Я: хорошо. А из Б: не, не хочу."],
        ]})
        SB.google._client = FakeClient(
            {SB.PARTICIPANTS_SPREADSHEET_ID: self.book, SB.EFIRY_SPREADSHEET_ID: efiry, SB.TRANSCRIPTS_SPREADSHEET_ID: transcripts},
            {S.TRANSCRIPTS_SPREADSHEET_NAME: transcripts},
        )
        SB.ADMIN_CHAT_ID = "1"
        SB.SECRETARY_TRAINER = "АНТОН"
        self.llm_calls = []

        async def fake_ask(system, user_text, model, max_tokens=500):
            self.llm_calls.append(user_text)
            return json.dumps({
                "калибровки": [{"название": "уборка с мамой", "адресат_роль": "мама", "точка_А": "хорошо", "точка_Б": "не, не хочу", "достоверность": "чётко"}],
                "коммуникации": [{"адресат_роль": "мама", "лицо_адресата": "злой", "фраза_адресата": "Хватит лежать", "ответ_А": "Хорошо", "ответ_Б": "Не, не хочу", "лицо_после_Б": "шок"}],
                "участник": None,
                "вопросы": [],
            }, ensure_ascii=False)

        self._orig_ask = SB.llm._ask
        SB.llm._ask = fake_ask
        self.bot = FakeBot()

    def tearDown(self):
        SB.llm._ask = self._orig_ask

    def run_async(self, coro):
        return asyncio.run(coro)

    def press(self, data):
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1),
            callback_query=SimpleNamespace(
                data=data, answer=_anoop, edit_message_reply_markup=_anoop, message=FakeQueryMessage(self.bot)
            ),
        )
        ctx = SimpleNamespace(bot=self.bot)
        from telegram.ext import ApplicationHandlerStop
        with self.assertRaises(ApplicationHandlerStop):
            self.run_async(SB.callback(update, ctx))

    def reply(self, to_msg_id, text):
        msg = SimpleNamespace(
            text=text, caption=None, message_id=self.bot._id + 1000,
            reply_to_message=SimpleNamespace(message_id=to_msg_id), forward_origin=None,
            reply_text=FakeQueryMessage(self.bot).reply_text,
        )
        update = SimpleNamespace(effective_message=msg, effective_chat=SimpleNamespace(id=1))
        from telegram.ext import ApplicationHandlerStop
        with self.assertRaises(ApplicationHandlerStop):
            self.run_async(SB.admin_message(update, SimpleNamespace(bot=self.bot)))

    def test_day_flow_add_all_and_no_duplicates(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        texts = [m.text for m in self.bot.sent]
        day_list = texts[0]
        self.assertIn("Созвоны 26.11: 3", day_list)
        self.assertIn("Глафира 08:00   🎙✅ 💬▫️ 📖✅", day_list)
        self.assertIn("Фекла (нет в «Участниках») 08:30   🎙▫️ 💬▫️ 📖▫️", day_list)
        self.assertTrue(any(t.startswith("Кто это: «Дуся Х»") for t in texts), "неоднозначное — вопрос с кнопками")
        q_irina = next(m for m in self.bot.sent if m.text.startswith("Фекла 08:30 — ничего нет"))
        self.assertIn("sec:nocall:", " ".join(buttons(q_irina)))
        story = next(m for m in self.bot.sent if "ПО ГЛАФИРЕ" in m.text)
        self.assertIn("🐲 МАМА Хватит лежать", story.text)
        self.assertIn("👧🦷 Не, не хочу", story.text)
        self.assertTrue(any(b.startswith("sec:sadd:") for b in buttons(story)))
        self.assertFalse(any(t.startswith("❓") for t in texts), "вопросы — внутри истории, не отдельными сообщениями")
        self.assertEqual(len(self.llm_calls), 1)
        self.assertIn("[12:02:00]", self.llm_calls[0])
        self.assertNotIn("Фекла", self.llm_calls[0])  # в запрос по Глафире чужие созвоны не попали

        self.press(f"sec:all:{self.DAY.isoformat()}")
        cal = self.book.tabs[S.TAB_CALIBRATIONS].get_all_values()
        com = self.book.tabs[S.TAB_COMMUNICATIONS].get_all_values()
        self.assertEqual(len(cal), 3)  # заголовок, подсказка, новая строка в третьей
        self.assertEqual(cal[2][:4], ["26.11.2026", "@glafira_g", "уборка с мамой", "мама"])
        self.assertEqual(len(com), 4)
        row = dict(zip(S.COMMUNICATION_COLUMNS, com[3]))
        self.assertEqual(row["id"], "8")
        self.assertEqual(row["на_сайт"], "да")
        self.assertEqual(row["ник_tg"], "@glafira_g")
        journal = self.book.tabs[S.TAB_JOURNAL].get_all_values()
        self.assertEqual(journal[0], S.JOURNAL_HEADER)
        self.assertEqual(journal[1][:3], ["26.11.2026", "08:00", "@glafira_g"])
        self.assertEqual(journal[1][7], "добавлено")

        # повторный запуск того же дня: ничего не дописывается и Claude не зовётся
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        self.assertEqual(len(self.llm_calls), 1)
        self.press(f"sec:all:{self.DAY.isoformat()}")
        self.assertEqual(len(self.book.tabs[S.TAB_CALIBRATIONS].get_all_values()), 3)
        self.assertEqual(len(self.book.tabs[S.TAB_COMMUNICATIONS].get_all_values()), 4)

        # журнал переживает потерю базы: после очистки sec_* слот Глафиры сразу «добавлено»
        with db.get_conn() as conn:
            for t in ("sec_days", "sec_slots", "sec_materials", "sec_drafts", "sec_questions"):
                conn.execute(f"DELETE FROM {t}")
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        self.assertEqual(len(self.llm_calls), 1)

    def test_dictated_slot_is_not_parsed_or_asked(self):
        # Антон уже надиктовал строку по Глафире за этот день — бот её не разбирает и не спрашивает
        self.book.tabs[S.TAB_CALIBRATIONS].update(
            range_name="A3", values=[S.row_values(S.CALIBRATION_COLUMNS, {"дата": "26.11.2026", "ник_tg": "@glafira_g", "название": "сам"})])
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        texts = [m.text for m in self.bot.sent]
        self.assertIn("✅ Глафира 08:00 — надиктовано", texts[0])
        self.assertFalse(any("ПО ГЛАФИРЕ" in t for t in texts), "по надиктованному истории нет")
        self.assertEqual(len(self.llm_calls), 0)
        slot = next(s for s in sdb.slots_of_day(self.DAY.isoformat()) if s["name"] == "Глафира")
        self.assertEqual(slot["status"], "dictated")
        journal = self.book.tabs[S.TAB_JOURNAL].get_all_values()
        self.assertEqual([r[7] for r in journal[1:] if r[2] == "@glafira_g"], ["надиктовано"])
        # повторный прогон не дублирует журнал
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        journal = self.book.tabs[S.TAB_JOURNAL].get_all_values()
        self.assertEqual([r[7] for r in journal[1:] if r[2] == "@glafira_g"], ["надиктовано"])

    def test_close_dictated_drops_pending_drafts_and_questions(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        slot = next(s for s in sdb.slots_of_day(self.DAY.isoformat()) if s["name"] == "Глафира")
        sdb.replace_questions(slot["id"], ["вопрос"])
        self.assertTrue(sdb.drafts_of_slot(slot["id"]))
        self.assertEqual(sdb.close_dictated(self.DAY.isoformat(), "GLAFIRA_G"), [slot["id"]])
        self.assertEqual(sdb.get_slot(slot["id"])["status"], "dictated")
        self.assertFalse(sdb.drafts_of_slot(slot["id"]))
        self.assertFalse(sdb.questions_of_slot(slot["id"], open_only=True))
        self.assertEqual(sdb.close_dictated(self.DAY.isoformat(), "@glafira_g"), [], "уже закрыт")

    def test_ready_block_reply_closes_participant_without_claude(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        calls_before = len(self.llm_calls)
        q_irina = next(m for m in self.bot.sent if m.text.startswith("Фекла 08:30 — ничего нет"))
        block = ("Строки для таблицы\nЛист «Калибровки»\n"
                 "26.11.2026\t\tтелефон бывшего\tмуж\tмолчу\t\tговорю «хватит»\t\tсозвон\tчётко\tнет\n")
        self.reply(q_irina.message_id, block)
        self.assertEqual(len(self.llm_calls), calls_before, "готовый блок разбирается без Claude")
        slot = next(s for s in sdb.slots_of_day(self.DAY.isoformat()) if s["name"] == "Фекла")
        drafts = sdb.drafts_of_slot(slot["id"])
        self.assertEqual(len(drafts), 1)
        self.assertEqual(sdb.draft_row(drafts[0])["источник"], "созвон")
        qs = [q["text"] for q in sdb.questions_of_slot(slot["id"])]
        self.assertTrue(any("ник_tg пустая" in q for q in qs), "новый участник без ника — вопрос, не догадка")

    def test_no_call_button_and_question_answer(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        q_irina = next(m for m in self.bot.sent if m.text.startswith("Фекла 08:30 — ничего нет"))
        slot_id = int(buttons(q_irina)[0].split(":")[2])
        self.press(f"sec:nocall:{slot_id}")
        self.assertEqual(sdb.get_slot(slot_id)["status"], "no_call")
        journal = self.book.tabs[S.TAB_JOURNAL].get_all_values()
        self.assertEqual(journal[-1][7], "не было")

    def test_story_buttons_and_reply_correction(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        story = next(m for m in self.bot.sent if "ПО ГЛАФИРЕ" in m.text)
        self.reply(story.message_id, "зуб 46, мама не злая, а грустная")
        self.assertEqual(len(self.llm_calls), 2)
        self.assertIn("зуб 46, мама не злая, а грустная", self.llm_calls[1])
        again = [m for m in self.bot.sent if "ПО ГЛАФИРЕ" in m.text]
        self.assertEqual(len(again), 2, "после поправки история приходит заново")
        sid = int(next(b for b in buttons(again[-1]) if b.startswith("sec:sadd:")).split(":")[2])
        self.press(f"sec:sadd:{sid}")
        self.assertEqual(len(self.book.tabs[S.TAB_COMMUNICATIONS].get_all_values()), 4)
        self.assertEqual(sdb.get_slot(sid)["status"], "added")

    def test_pick_ambiguous_then_material(self):
        self.run_async(SB.run_day(self.bot, self.DAY, None))
        ask = next(m for m in self.bot.sent if m.text.startswith("Кто это"))
        pick = next(b for b in buttons(ask) if b.endswith(":4"))  # строка 4 — @dusya_one
        self.press(pick)
        slot = next(s for s in sdb.slots_of_day(self.DAY.isoformat()) if s["name"] == "Дуся Х")
        self.assertEqual(slot["nick"], "@dusya_one")
        self.assertEqual(sdb.get_alias(S.norm("Дуся Х"))["nick"], "@dusya_one")


async def _anoop(*a, **k):
    return None


if __name__ == "__main__":
    unittest.main()


class TranscriberUploadTests(unittest.TestCase):
    def test_upload_chunks_and_skips_repeat(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("tt", Path(__file__).resolve().parent.parent / "mac" / "telemost_transcribe.py")
        tt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tt)
        tmp = Path(tempfile.mkdtemp()) / "a.txt"
        tmp.write_text("# файл: a.webm\n# начало\n\n[12:00:00] =привет\n[12:00:05] пока\n", encoding="utf-8")
        meta = {"file": "a.webm", "start": "2026-11-26T12:00:00", "duration_sec": 65}
        ws = FakeWS(S.TRANSCRIPTS_TAB, [S.TRANSCRIPTS_HEADER])
        self.assertEqual(tt.upload(tmp, meta, ws), 1)
        rows = ws.get_all_values()
        self.assertEqual(rows[1][:5], ["a.webm", "26.11.2026", "12:00:00", 65, 1])
        self.assertTrue(rows[1][5].startswith("[12:00:00] =привет"))
        self.assertEqual(tt.upload(tmp, meta, ws), 0)  # повторно не грузит
        [tr] = S.transcripts_from_values([[str(c) for c in r] for r in ws.get_all_values()])
        self.assertEqual(tr.start_th, datetime(2026, 11, 26, 12, 0))


class DriftAndLabelTests(unittest.TestCase):
    """Как 26.11: файлы переименованы с опечатками и уменьшительными, созвоны съезжают по времени,
    в одном слоте двое."""
    D = date(2026, 11, 26)

    def test_split_names(self):
        self.assertEqual(S.split_slot_names("Дуся, Фекла"), ["Дуся", "Фекла"])
        self.assertEqual(S.split_slot_names("Марфа и Глаша"), ["Марфа", "Глаша"])
        self.assertEqual(S.split_slot_names("Дуся Х."), ["Дуся Х."])
        rows = efiry_grid()
        rows[3][7] = "Дуся, Фекла"
        names = [s.name for s in S.parse_efiry_grid(rows, 2026, 11) if s.hhmm == "08:30"]
        self.assertEqual(names, ["Дуся", "Фекла"])

    def test_name_like(self):
        self.assertTrue(S.name_like("Зойка", "Зоя"))
        self.assertTrue(S.name_like("Глафирра", "Глафира"))  # опечатка
        self.assertTrue(S.name_like("Глаша", "Глафира"))  # уменьшительное
        self.assertFalse(S.name_like("Зойка", "Зоряна"))
        self.assertFalse(S.name_like("лево", "Лера"))

    def test_drift_label_and_shared_slot(self):
        d = self.D
        slots = [S.Slot(d, time(10, 30), "Глафира"), S.Slot(d, time(10, 45), "Зоя"), S.Slot(d, time(10, 45), "Фекла")]
        def tr(name, h, m, dur):
            st = datetime(2026, 11, 26, h, m)
            return S.Transcript(name, st, dur * 60, "\n".join(f"[{h:02d}:{(m + k) % 60:02d}:00] x" for k in range(dur)))
        got = S.assign_transcripts(slots, [
            tr("Глафирра боль.webm", 14, 35, 12),   # опечатка, началось на 5 мин позже
            tr("Зойка счастье.webm", 14, 48, 16),   # уменьшительное
            tr("Без имени.webm", 15, 4, 16),         # ни по имени, ни по времени — ближайший свободный слот
        ])
        self.assertEqual(got[0][0].transcript.file, "Глафирра боль.webm")
        self.assertEqual(got[1][0].transcript.file, "Зойка счастье.webm")
        self.assertEqual(got[2][0].transcript.file, "Без имени.webm")
        self.assertTrue(all(not p.shared_with for ps in got.values() for p in ps))

    def test_overrun_calls_keep_whole_files(self):
        """Созвоны затягиваются: хвост записи не уходит следующему, если у него своя запись;
        запись с одним названным именем — целиком тому; две в одно время — по имени."""
        d = self.D
        slots = [S.Slot(d, time(10, 0), "Глафира"), S.Slot(d, time(10, 15), "Марфа"), S.Slot(d, time(10, 30), "Зоя"),
                 S.Slot(d, time(10, 45), "Фекла"), S.Slot(d, time(10, 45), "Дуся")]
        def tr(h, m, dur, who):
            st = datetime(2026, 11, 26, h, m)
            lines = [f"[{h + (m + k) // 60:02d}:{(m + k) % 60:02d}:00] {who} слева от тебя" for k in range(dur)]
            return S.Transcript(f"Meeting in Yandex Telemost 26.11.26 {h:02d}-{m:02d}-00 — recording.webm", st, dur * 60, "\n".join(lines))
        files = [tr(14, 1, 17, "Глафира"), tr(14, 18, 18, "Зойка"),  # в записи Марфы ведущий зовёт её «Зойка»
                 tr(14, 36, 13, "Зойка"), tr(15, 0, 13, "Дуся")]
        got = S.assign_transcripts(slots, files)
        whole = {i: [(p.transcript.start_th.strftime("%H:%M"), p.text == p.transcript.text) for p in ps] for i, ps in got.items()}
        self.assertEqual(whole, {0: [("14:01", True)], 1: [("14:18", True)], 2: [("14:36", True)], 4: [("15:00", True)]})

    def test_post_headed_by_other_nick(self):
        zoya = None  # Зои нет в листе
        post = "@marfa_m\n\nсмотрю на себя, Зоя бы сказала, что я унылая"
        self.assertTrue(S.mentions(post, "Зоя", zoya))
        self.assertFalse(S.mentions(post, "Зоя", zoya, {"marfa_m", "glafira_g"}))
        marfa = S.Participant(5, {"ник_tg": "@marfa_m", "имя": "Марфа"})
        self.assertTrue(S.mentions(post, "Марфа", marfa, {"marfa_m"}))

    def test_match_participant_ka_form(self):
        ps = [S.Participant(5, {"ник_tg": "@marfa_m", "имя": "Марфина"}), S.Participant(6, {"имя": "Марфа"})]
        self.assertEqual(S.match_participant("Марфинка", ps).participant.row, 5)

    def test_far_recording_not_assigned(self):
        slots = [S.Slot(self.D, time(8, 0), "Глафира")]
        tr = S.Transcript("x.webm", datetime(2026, 11, 26, 13, 30), 600, "[13:30:00] x")
        self.assertEqual(S.assign_transcripts(slots, [tr]), {})


class NickTranslitTests(unittest.TestCase):
    def test_unknown_participant_by_latin_nick(self):
        self.assertTrue(S.mentions("@ZoyaPetrova0 21 - мама", "Зоя", None))
        self.assertTrue(S.mentions("@Feklalvova 36", "Фекла", None))
        self.assertFalse(S.mentions("@Feklalvova 36", "Зоя", None))
        self.assertFalse(S.mentions("@zoyana_x", "Зоя", None))  # другое, более длинное имя

    def test_known_nick_is_exact(self):
        p = S.Participant(3, {"ник_tg": "@glafira_g", "имя": "Глафира"})
        self.assertTrue(S.mentions("@glafira_g\n🔴 стараться", "Глафира", p))
        self.assertFalse(S.mentions("@glafira_other про маму", "Глафира", p))


class StaleSlotTests(unittest.TestCase):
    def test_drop_only_empty_pending(self):
        keep = sdb.upsert_slot("2026-12-01", "08:00", "Зоя", "АНТОН")
        stale = sdb.upsert_slot("2026-12-01", "08:15", "Зоя, Фекла", "АНТОН")
        busy = sdb.upsert_slot("2026-12-01", "08:30", "Старое", "АНТОН")
        sdb.add_material(busy, "личка", "x", "заметка")
        self.assertEqual(sdb.drop_stale_slots("2026-12-01", {keep}), 1)
        self.assertEqual({s["id"] for s in sdb.slots_of_day("2026-12-01")}, {keep, busy})
        self.assertIsNone(sdb.get_slot(stale))


class PortraitTests(unittest.TestCase):
    def test_finalize_and_names(self):
        long = "Первое предложение. " * 80
        t = S.finalize_portrait(f"{long}\n\nВторой абзац.\n\nТретий.\n\nЧетвёртый лишний.")
        paras = t.split("\n")
        self.assertEqual(len(paras), 3)
        self.assertLessEqual(len(paras[0]), 1200)
        self.assertTrue(paras[0].endswith("."))
        self.assertEqual(S.name_words("Мама давит, а Глафира молчит. Глашу жалко", ["Глафира", "Зоя"]), ["Глафира", "Глашу"])
        self.assertEqual(S.name_words("Мама давит, зуб 43 болит", ["Глафира"]), [])

    def test_card_row_and_column(self):
        values = [["ник_tg", "зуб", "путь_роста"], ["подсказка", "", ""],
                  ["@zoya_z", "13", ""], ["@zoya_z", "21", "старый"], ["@marfa_m", "", ""]]
        self.assertEqual(S.card_row_index(values, "@Zoya_Z", "21"), 3)
        self.assertEqual(S.card_row_index(values, "@zoya_z", "36"), 2)
        self.assertIsNone(S.card_row_index(values, "@dusya_d"))
        self.assertEqual(S.portrait_column(values[0]), 2)
        self.assertEqual(S.portrait_column(["ник_tg", "портрет_зуба", "путь_роста"]), 1)
        self.assertEqual(S.card_fields(values, "@zoya_z")[1], {"ник_tg": "@zoya_z", "зуб": "21", "путь_роста": "старый"})

    def test_story_shows_portrait(self):
        t = S.story_text("Зоя", "ж", [], 0, [], "Абзац один.\nАбзац два.")
        self.assertIn("🦷 ПОРТРЕТ ЗУБА\nАбзац один.\nАбзац два.", t)
