# -*- coding: utf-8 -*-
"""First-pass text correction: proposes, never applies, and only to transcribed text.

Two boundaries are tested harder than the rules themselves, because they are the ones that would
hurt: it must never touch text a person typed, and it must never change a number, a unit or an
expression.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_textfix as fix  # noqa: E402


class RuleTests(unittest.TestCase):
    def rules(self, text):
        return [s.rule for s in fix.suggest(text)]

    def test_a_common_misspelling_is_proposed_with_its_span(self):
        items = fix.suggest("هاذا النص")
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0].start, items[0].end), (0, 4))
        self.assertEqual(items[0].after, "هذا")

    def test_tatweel_is_proposed_for_removal(self):
        items = fix.suggest("جميـــل")
        self.assertEqual([s.rule for s in items], ["tatweel"])
        self.assertEqual(fix.apply_suggestions("جميـــل", items), "جميل")

    def test_spacing_around_punctuation(self):
        self.assertIn("space_before_punct", self.rules("كلمة , أخرى"))
        self.assertIn("space_after_punct", self.rules("كلمة,أخرى"))
        self.assertIn("double_space", self.rules("كلمة  أخرى"))

    def test_a_thousand_separator_is_not_a_missing_space(self):
        """1,000 must not become 1, 000."""
        self.assertNotIn("space_after_punct", self.rules("المبلغ 1,000 جنيه"))

    def test_an_already_correct_text_gets_no_proposals(self):
        self.assertEqual(fix.suggest("هذا نص عربي سليم، ولا يحتاج تعديلاً."), [])

    def test_proposals_never_overlap(self):
        items = fix.suggest("هاذا  , النص")
        spans = sorted((s.start, s.end) for s in items)
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            self.assertLessEqual(e1, s2, spans)


class BoundaryTests(unittest.TestCase):
    def test_typed_text_is_never_proposed_to(self):
        self.assertEqual(fix.suggest_for_transcript("هاذا النص", "typed"), [])
        self.assertEqual(fix.suggest_for_transcript("هاذا النص", ""), [])
        self.assertEqual(fix.suggest_for_transcript("هاذا النص", None), [])

    def test_transcribed_text_is(self):
        self.assertTrue(fix.suggest_for_transcript("هاذا النص", fix.TRANSCRIBED))

    def test_numbers_units_and_expressions_are_left_alone(self):
        for text in ("المساحة = ٢ × ٣ ,", "النسبة 50% ,", "السرعة 2x ,", "١٠ + ٥ = ١٥ ,"):
            rules = [s.rule for s in fix.suggest(text)]
            self.assertNotIn("space_before_punct", rules, text)
            self.assertNotIn("space_after_punct", rules, text)

    def test_a_misspelling_far_from_a_formula_is_still_proposed(self):
        """The guard is local: it protects the expression, not the whole line."""
        items = fix.suggest("المساحة = ٢ × ٣ و هاذا صحيح")
        self.assertEqual([s.after for s in items], ["هذا"])


class ApplyTests(unittest.TestCase):
    def test_accepting_all_gives_the_corrected_text(self):
        text = "هاذا  النص لاكن فيه مشكلة ,"
        self.assertEqual(fix.apply_suggestions(text, fix.suggest(text)),
                         "هذا النص لكن فيه مشكلة,")

    def test_accepting_none_changes_nothing(self):
        text = "هاذا النص"
        self.assertEqual(fix.apply_suggestions(text, []), text)

    def test_accepting_one_applies_only_that_one(self):
        text = "هاذا النص لاكن"
        items = fix.suggest(text)
        first = [i for i in items if i.before == "هاذا"]
        self.assertEqual(fix.apply_suggestions(text, first), "هذا النص لاكن")

    def test_a_stale_suggestion_is_skipped_rather_than_misapplied(self):
        """If the text moved under a proposal, it is dropped instead of landing in the wrong place."""
        items = fix.suggest("هاذا النص")
        self.assertEqual(fix.apply_suggestions("تغيّر النص", items), "تغيّر النص")

    def test_applying_is_idempotent(self):
        text = "هاذا  النص , لاكن"
        once = fix.apply_suggestions(text, fix.suggest(text))
        self.assertEqual(fix.apply_suggestions(once, fix.suggest(once)), once)


if __name__ == "__main__":
    unittest.main()
