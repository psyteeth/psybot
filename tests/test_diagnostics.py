import unittest

from bot import diagnostics as D
from bot import secretary as S

ANALYZER = """👤 @newbie_x

🦷 Зуб: 47
🤡 точка А: покоцанная, неполноценная (все молчат)
😎 точка Б: довольная и облегчённая
⚡️ триггер: мама страдает демонстративно
❌ проблемный паттерн: да сколько ж можно
"""

CARDS = [
    ["ник_tg", "зуб", "триггер", "точка_А", "точка_Б", "все_СП", "ОЧЛ", "портрет_зуба"],
    ["подсказка", "", "", "", "", "", "", ""],
    ["@old_one", "21", "уточнить", "", "уже есть", "x", "y", ""],
]


def participants(*nicks):
    header = ["ник_tg", "имя", "персонаж", "статус"]
    rows = [header, ["подсказка", "", "", ""]] + [[n, "Имя" + str(i), "", "текущий"] for i, n in enumerate(nicks)]
    return S.parse_participants(rows)


class DiagnosticsTests(unittest.TestCase):
    def test_parse_analyzer(self):
        d = D.parse_analyzer(ANALYZER)
        self.assertEqual((d.nick, d.tooth), ("@newbie_x", "47"))
        self.assertEqual(d.point_a, "покоцанная, неполноценная (все молчат)")
        self.assertEqual(d.trigger, "мама страдает демонстративно")

    def test_not_analyzer(self):
        self.assertIsNone(D.parse_analyzer("@someone привет, зуб болит"))

    def test_new_person(self):
        p = D.plan(D.parse_analyzer(ANALYZER), participants("@old_one"), CARDS)
        self.assertEqual(p.participant_row["статус"], "после_диагностики")
        self.assertEqual(p.participant_row["показ_на_сайте"], "да")
        self.assertEqual(p.card_new["зуб"], "47")
        full = D.card_row_full(CARDS[0], p.card_new)
        self.assertEqual(full["все_СП"], "уточнить")
        self.assertEqual(full["портрет_зуба"], "")

    def test_existing_person_new_tooth(self):
        d = D.Diagnosis(who="@old_one", tooth="36", point_a="А")
        p = D.plan(d, participants("@old_one"), CARDS)
        self.assertIsNone(p.participant_row)
        self.assertEqual(p.card_new["ник_tg"], "@old_one")

    def test_existing_card_fills_only_empty(self):
        d = D.Diagnosis(who="@old_one", tooth="21", point_a="новая А", point_b="новая Б", trigger="т")
        p = D.plan(d, participants("@old_one"), CARDS)
        self.assertEqual(p.card_fill, {"триггер": "т", "точка_А": "новая А"})
        self.assertEqual(p.card_row, 3)

    def test_name_without_nick_unknown(self):
        p = D.plan(D.Diagnosis(who="Незнакомка Иванова", tooth="11"), participants("@old_one"), CARDS)
        self.assertTrue(p.unknown_person)

    def test_new_person_gets_free_persona_and_link(self):
        ps = participants("@old_one")
        ps[0].fields["персонаж"] = D.POOLS["u"][0]
        p = D.plan(D.parse_analyzer(ANALYZER), ps, CARDS, site_names=[D.POOLS["u"][1]])
        self.assertEqual(p.persona, D.POOLS["u"][2])
        self.assertEqual(p.participant_row["персонаж"], p.persona)
        self.assertEqual(D.card_link("Лусия"), "https://live.psyteeth.ru/#p=%D0%9B%D1%83%D1%81%D0%B8%D1%8F")

    def test_existing_person_link_uses_table_persona(self):
        ps = participants("@old_one")
        ps[0].fields["персонаж"] = "Паулетта"
        p = D.plan(D.Diagnosis(who="@old_one", tooth="21", trigger="т"), ps, CARDS)
        self.assertEqual(p.persona, "Паулетта")

    def test_from_sheet(self):
        vals = [["Timestamp", "Email", "Номер зуба", "Ник", "что", "страшное", "охуенное"],
                ["12/3/2026 8:00:00", "", "зуб 46", "@neo_n", "", "А-текст", "Б-текст"],
                ["", "", "", "", "", "", ""]]
        rows = D.from_sheet(vals)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].nick, rows[0].tooth, rows[0].point_a), ("@neo_n", "46", "А-текст"))
        self.assertEqual(D.sheet_time(rows[0].when).day, 3)


if __name__ == "__main__":
    unittest.main()
