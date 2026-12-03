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
