# -*- coding: utf-8 -*-
"""Arabic subtitle logic: direction, line breaking, bilingual pairs, and logical order.

Nothing here needs a model, a video file or a Windows machine, which is the point: the parts that
make Arabic subtitles look wrong on screen are decided by the text, and they can be proved now.
Word-level timing is not covered because it needs the AI runtime.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_subtitles as sub  # noqa: E402

ARABIC = "هذا نص عربي طويل بعض الشيء لكي نختبر تقسيمه على أكثر من سطر في الترجمة"
MIXED = "افتح Settings ثم اضغط OK لإغلاق النافذة"


class DirectionTests(unittest.TestCase):
    def test_the_first_strong_character_decides(self):
        self.assertEqual(sub.base_direction("مرحبا"), "rtl")
        self.assertEqual(sub.base_direction("Hello"), "ltr")
        self.assertEqual(sub.base_direction(MIXED), "rtl")
        self.assertEqual(sub.base_direction("Settings ثم أغلق"), "ltr")

    def test_neutral_text_uses_the_default(self):
        self.assertEqual(sub.base_direction("123 456", default="rtl"), "rtl")
        self.assertEqual(sub.base_direction("", default="rtl"), "rtl")
        self.assertEqual(sub.base_direction("...", default="ltr"), "ltr")

    def test_a_leading_digit_does_not_make_a_line_left_to_right(self):
        self.assertEqual(sub.base_direction("3 نصائح للمونتاج"), "rtl")

    def test_width_counts_columns_not_characters(self):
        self.assertEqual(sub.display_width("مرحبا"), 5)
        self.assertEqual(sub.display_width("hello"), 5)
        # Harakat are combining marks: they add no width on screen.
        self.assertEqual(sub.display_width("مَرْحَبًا"), 5)
        self.assertEqual(sub.display_width("日本"), 4)
        self.assertEqual(sub.display_width("\u200fمرحبا"), 5)

    def test_shaped_text_is_recognised(self):
        """Shaped text in an .srt is unreadable: it must be caught before it is written."""
        self.assertFalse(sub.looks_shaped("مرحبا"))
        self.assertTrue(sub.looks_shaped("\ufee1\ufee0\ufe8e\ufedf"))  # presentation forms


class WrapTests(unittest.TestCase):
    def test_no_word_is_ever_split(self):
        lines = sub.wrap(ARABIC, 24)
        self.assertEqual(" ".join(lines).split(), ARABIC.split())

    def test_every_line_fits(self):
        for width in (18, 24, 30, 42):
            for line in sub.wrap(ARABIC, width):
                self.assertLessEqual(sub.display_width(line), width, line)

    def test_a_word_longer_than_the_line_is_kept_whole(self):
        lines = sub.wrap("كلمة " + "ط" * 30 + " أخرى", 10)
        self.assertTrue(any(len(line) >= 30 for line in lines), lines)

    def test_a_lone_tail_word_is_rebalanced(self):
        text = " ".join(["كلمة"] * 6) + " ختام"
        lines = sub.wrap(text, 20)
        self.assertGreater(len(lines[-1].split()), 1, lines)

    def test_best_break_never_starts_a_line_with_a_connector(self):
        text = "الجملة الأولى كاملة و الثانية تبدأ بحرف عطف"
        left, right = sub.best_break(text, 30)
        self.assertNotIn(right.split(" ")[0], sub._ARABIC_CONNECTORS, (left, right))
        self.assertEqual((left + " " + right).split(), text.split())

    def test_best_break_keeps_both_sides_within_the_width_when_it_can(self):
        text = "هذا نص قصير نسبياً لكي يدخل في سطرين"
        left, right = sub.best_break(text, 24)
        self.assertLessEqual(sub.display_width(left), 24)
        self.assertLessEqual(sub.display_width(right), 24)
        self.assertEqual((left + " " + right).split(), text.split())

    def test_best_break_does_not_cut_when_the_text_needs_three_lines(self):
        """The documented fallback: first line fits, the remainder comes back whole."""
        left, right = sub.best_break(ARABIC, 26)
        self.assertLessEqual(sub.display_width(left), 26)
        self.assertEqual((left + " " + right).split(), ARABIC.split())


class ChunkTests(unittest.TestCase):
    def test_chunks_keep_every_word_in_order(self):
        text = ("الجملة الأولى هنا. والجملة الثانية أطول قليلاً من الأولى حتى نحتاج تقسيمها على سطرين. "
                "ثم جملة ثالثة قصيرة!")
        cues = sub.chunk_caption(text, 30)
        joined = " ".join(" ".join(cue) for cue in cues)
        self.assertEqual(joined.split(), text.split())

    def test_no_cue_exceeds_the_line_budget(self):
        cues = sub.chunk_caption(ARABIC * 2, 28, max_lines=2)
        for cue in cues:
            self.assertLessEqual(len(cue), 2, cue)
            for line in cue:
                self.assertLessEqual(sub.display_width(line), 28, line)

    def test_a_long_sentence_is_balanced_rather_than_greedy(self):
        """Greedy slicing leaves a final cue holding a fragment, which reads as careless."""
        cues = sub.chunk_caption(ARABIC, 30)
        widths = [max(sub.display_width(line) for line in cue) for cue in cues]
        self.assertLessEqual(max(widths) - min(widths), 14, widths)

    def test_punctuation_ends_a_cue(self):
        cues = sub.chunk_caption("جملة قصيرة. جملة ثانية قصيرة.", 40)
        self.assertEqual(len(cues), 2, cues)
        self.assertTrue(cues[0][0].endswith("."))

    def test_empty_text_gives_no_cues(self):
        self.assertEqual(sub.chunk_caption(""), [])
        self.assertEqual(sub.chunk_caption("   "), [])


class BilingualTests(unittest.TestCase):
    def test_arabic_first_by_default_and_each_side_keeps_its_alignment(self):
        cue = sub.bilingual_cue("مرحبا بالعالم", "Hello world")
        self.assertEqual([line.text for line in cue.lines], ["مرحبا بالعالم", "Hello world"])
        self.assertEqual([line.align for line in cue.lines], ["right", "left"])
        self.assertEqual([line.direction for line in cue.lines], ["rtl", "ltr"])

    def test_the_primary_language_can_be_english(self):
        cue = sub.bilingual_cue("مرحبا", "Hello", primary="en")
        self.assertEqual([line.text for line in cue.lines], ["Hello", "مرحبا"])
        self.assertEqual([line.align for line in cue.lines], ["left", "right"])

    def test_a_missing_language_is_simply_absent(self):
        cue = sub.bilingual_cue("مرحبا", "")
        self.assertEqual([line.text for line in cue.lines], ["مرحبا"])

    def test_long_pairs_wrap_on_both_sides(self):
        cue = sub.bilingual_cue(ARABIC, "This is a fairly long English line that needs to wrap as well", max_width=28)
        for line in cue.lines:
            self.assertLessEqual(sub.display_width(line.text), 28, line.text)


class SrtTests(unittest.TestCase):
    def test_srt_carries_logical_text_and_correct_timing(self):
        cue = sub.bilingual_cue("مرحبا", "Hello")
        out = sub.cues_to_srt([(0.0, 2.5, cue.lines), (2.5, 61.25, cue.lines)])
        self.assertIn("00:00:00,000 --> 00:00:02,500", out)
        self.assertIn("00:00:02,500 --> 00:01:01,250", out)
        self.assertIn("مرحبا\nHello", out)
        self.assertFalse(sub.looks_shaped(out), "SRT must never contain shaped text")

    def test_shaped_text_is_refused(self):
        bad = sub.SubtitleLine("\ufee1\ufee0\ufe8e\ufedf", "right", "rtl")
        with self.assertRaises(ValueError):
            sub.cues_to_srt([(0.0, 1.0, [bad])])


if __name__ == "__main__":
    unittest.main()
