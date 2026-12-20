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


class CueClipTests(unittest.TestCase):
    """The module's decisions, once they are clips on the timeline."""

    def setUp(self):
        import video_studio_core as core
        self.core = core
        self.project = core.VideoStudioProject()

    def test_a_pair_becomes_two_clips_arabic_on_top_and_higher_in_the_frame(self):
        clips = sub.subtitle_clips(self.project, "مرحبا بالعالم", "Hello world", 1.0, 3.0)
        self.assertEqual(len(clips), 2)
        arabic = next(c for c in clips if c.ai_metadata[sub.LANG_KEY] == "rtl")
        english = next(c for c in clips if c.ai_metadata[sub.LANG_KEY] == "ltr")
        self.assertEqual(arabic.text_style.align, "right")
        self.assertEqual(english.text_style.align, "left")
        self.assertLess(arabic.pos_y, english.pos_y, "Arabic is the primary line and sits above")

    def test_english_can_be_the_primary_line(self):
        clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 0.0, 2.0, primary="en")
        arabic = next(c for c in clips if c.ai_metadata[sub.LANG_KEY] == "rtl")
        english = next(c for c in clips if c.ai_metadata[sub.LANG_KEY] == "ltr")
        self.assertLess(english.pos_y, arabic.pos_y)

    def test_one_language_alone_makes_one_clip(self):
        self.assertEqual(len(sub.subtitle_clips(self.project, "مرحبا", "", 0.0, 2.0)), 1)
        self.assertEqual(len(sub.subtitle_clips(self.project, "", "Hello", 0.0, 2.0)), 1)
        self.assertEqual(len(sub.subtitle_clips(self.project, "", "", 0.0, 2.0)), 0)

    def test_both_languages_are_inside_the_frame_in_every_aspect(self):
        import numpy as np
        for aspect in self.core.ASPECT_RATIOS:
            project = self.core.VideoStudioProject(aspect_ratio=aspect)
            clips = sub.subtitle_clips(project, ARABIC, "A fairly long English subtitle line as well", 0.0, 3.0)
            preview = self.core.VideoStudioProject(aspect_ratio=aspect)
            for clip in clips:
                next(t for t in preview.tracks if t.track_type == "text").clips.append(clip)
            frame = preview.render_composite_frame(1.5, 1.0)
            ys, xs = np.nonzero(frame.max(axis=2) > 40)
            self.assertGreater(len(xs), 0, aspect)
            height, width = frame.shape[:2]
            self.assertLess(xs.max(), width - 1, aspect)
            self.assertLess(ys.max(), height - 1, aspect)
            self.assertGreater(ys.min(), 0, aspect)

    def test_the_pair_stays_in_the_lower_part_of_the_frame(self):
        import numpy as np
        clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 0.0, 3.0)
        preview = self.core.VideoStudioProject()
        for clip in clips:
            next(t for t in preview.tracks if t.track_type == "text").clips.append(clip)
        frame = preview.render_composite_frame(1.5, 1.0)
        ys, _xs = np.nonzero(frame.max(axis=2) > 40)
        self.assertGreater(ys.min() / frame.shape[0], 0.55, "subtitles belong near the bottom")

    def test_cues_group_back_into_one_block_per_pair(self):
        clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 2.0, 2.0)
        groups = sub.cue_groups(clips)
        self.assertEqual(len(groups), 1)
        self.assertEqual([lang for lang, _text in groups[0]["lines"]], ["rtl", "ltr"])
        self.assertEqual(groups[0]["start"], 2.0)
        self.assertEqual(groups[0]["end"], 4.0)

    def test_a_plain_text_clip_still_exports(self):
        clip = self.core.TimelineClip(clip_type="text", timeline_start=0.0, duration=1.0,
                                      text_style=self.core.TextStyleSettings(text="عادي"))
        out = sub.export_cues_to_srt([clip])
        self.assertIn("عادي", out)
        self.assertIn("00:00:00,000 --> 00:00:01,000", out)

    def test_bilingual_srt_has_one_block_per_cue(self):
        clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 0.0, 2.0)
        out = sub.export_cues_to_srt(clips)
        self.assertEqual(out.count("-->"), 1, out)
        self.assertIn("مرحبا\nHello", out)


class StyleTests(unittest.TestCase):
    """Named styles: a look a person can apply, not a wall of sliders."""

    def setUp(self):
        import video_studio_core as core
        self.core = core
        self.project = core.VideoStudioProject()

    def test_the_styles_are_distinct_and_bilingual(self):
        keys = [s.key for s in sub.STYLES]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertGreaterEqual(len(keys), 4)
        for item in sub.STYLES:
            self.assertTrue(item.name_ar and item.name_en, item.key)
            self.assertNotEqual(item.name_ar, item.name_en, item.key)
            self.assertGreater(item.size_fraction, 0.0)
            self.assertGreaterEqual(item.outline_fraction, 0.0)
            self.assertTrue(item.color_hex.startswith("#") and len(item.color_hex) == 7, item.key)

    def test_an_unknown_style_falls_back_to_the_first_instead_of_failing(self):
        self.assertEqual(sub.subtitle_style("nope").key, sub.STYLES[0].key)

    def test_a_style_reaches_the_clips_it_builds(self):
        for item in sub.STYLES:
            clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 0.0, 2.0, style_key=item.key)
            self.assertEqual(len(clips), 2, item.key)
            for clip in clips:
                self.assertEqual(clip.ai_metadata["subtitle_style"], item.key)
                self.assertEqual(clip.text_style.bg_enabled, item.background, item.key)
                expected = max(0, int(round(clip.text_style.font_size * item.outline_fraction)))
                self.assertEqual(clip.text_style.stroke_width, expected, item.key)

    def test_the_box_styles_actually_draw_a_box_and_the_clean_ones_do_not(self):
        """Measured on the layer's alpha: a black box over a black canvas is invisible in RGB.

        A box style must paint more pixels than the text's own bounding box, and its bounding box
        must be wider and taller than the text's: only a box behind the words does that, since the
        words themselves fill part of that rectangle and can never exceed it.

        This used to assert three times the clean style's coverage, and it failed on the Linux
        runner at 2.93x with nothing wrong: the ratio depends on the box's line height, line height
        comes from font metrics, so it was measuring the machine's font rather than the box. The
        comparison above is what the box means, and the margins are wide on both machines: here the
        box paints 22210 pixels against a 6248-pixel text box, and on the Linux runner it painted
        14068 against a clean style that covered 4802.
        """
        import numpy as np
        from video_studio_text import render_text_layer

        coverage = {}
        boxes = {}
        for item in sub.STYLES:
            clips = sub.subtitle_clips(self.project, "مرحبا", "Hello", 0.0, 2.0, style_key=item.key)
            _bgr, alpha = render_text_layer(clips[0].text_style, 1920, 1080)
            mask = alpha > 0.01
            coverage[item.key] = int(mask.sum())
            self.assertGreater(coverage[item.key], 200, item.key)
            ys, xs = np.where(mask)
            boxes[item.key] = (int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))

        text_width, text_height = boxes["clean"]
        text_area = text_width * text_height
        for item in sub.STYLES:
            if not item.background:
                continue
            self.assertGreater(boxes[item.key][0], text_width,
                               f"{item.key}: the box must be wider than the text alone")
            self.assertGreater(boxes[item.key][1], text_height,
                               f"{item.key}: the box must be taller than the text alone")
            self.assertGreater(coverage[item.key], text_area,
                               f"{item.key}: a box must paint more than the text's bounding box "
                               f"({coverage[item.key]} pixels against {text_area})")

    def test_restyling_keeps_the_words_the_timing_and_the_cue(self):
        original = sub.subtitle_clips(self.project, "النص الأصلي", "Original text", 2.0, 3.0)
        restyled = sub.restyle_clips(original, "bold", self.project)
        self.assertEqual([c.text_style.text for c in restyled], [c.text_style.text for c in original])
        self.assertEqual([c.timeline_start for c in restyled], [c.timeline_start for c in original])
        self.assertEqual([c.duration for c in restyled], [c.duration for c in original])
        self.assertEqual([c.ai_metadata[sub.CUE_KEY] for c in restyled],
                         [c.ai_metadata[sub.CUE_KEY] for c in original])
        self.assertTrue(all(c.ai_metadata["subtitle_style"] == "bold" for c in restyled))
        self.assertNotEqual(restyled[0].text_style.font_size, original[0].text_style.font_size)

    def test_the_safe_margin_is_honoured_for_every_style(self):
        import numpy as np
        for item in sub.STYLES:
            clips = sub.subtitle_clips(self.project, "مرحبا بكم", "Welcome", 0.0, 2.0, style_key=item.key)
            preview = self.core.VideoStudioProject()
            for clip in clips:
                next(t for t in preview.tracks if t.track_type == "text").clips.append(clip)
            frame = preview.render_composite_frame(1.0, 1.0)
            ys, xs = np.nonzero(frame.max(axis=2) > 40)
            height, width = frame.shape[:2]
            margin = max(sub.SIDE_MARGIN_FRACTION, item.safe_margin_fraction) * width
            self.assertGreaterEqual(xs.min(), margin - 40, item.key)
            self.assertLessEqual(xs.max(), width - margin + 40, item.key)
            self.assertLess(ys.max(), height, item.key)
