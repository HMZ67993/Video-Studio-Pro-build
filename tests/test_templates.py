# -*- coding: utf-8 -*-
"""The template library: what a template carries, and what happens on a different shape or language.

The library ships no art. Every template is built from the app's own text renderer, sticker set,
transitions and animations, so there is no stock licence to honour and no asset to lose. These tests
pin the two decisions the library rests on: geometry is normalised so a template lays out in any of
the four project aspects, and text is filled in the project's language at apply time with Arabic
alignment where the position calls for it.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

import video_studio_core as core  # noqa: E402
import video_studio_stickers as stickers  # noqa: E402
import video_studio_templates as templates  # noqa: E402

from conftest import pro_snapshot_patch


class TemplateTableTests(unittest.TestCase):
    def test_every_review_category_has_at_least_one_template(self):
        wanted = {"intro_outro", "reels_shorts", "product", "educational", "photo_show",
                  "lower_third", "animated_title"}
        self.assertEqual({item.category for item in templates.TEMPLATES}, wanted)
        for key, _ar, _en in templates.categories():
            self.assertTrue(templates.by_category(key), key)

    def test_every_accent_sticker_exists(self):
        """A sticker id that is not in the set draws nothing, silently."""
        for item in templates.TEMPLATES:
            if item.accent_sticker:
                self.assertIn(item.accent_sticker, stickers.STICKERS, item.id)

    def test_every_template_has_bilingual_defaults_and_a_role(self):
        for item in templates.TEMPLATES:
            self.assertTrue(item.text_slots, item.id)
            for slot in item.text_slots:
                self.assertTrue(slot.default_ar and slot.default_en, f"{item.id}/{slot.key}")
                self.assertIn(slot.role, templates.ROLE_SCALE, f"{item.id}/{slot.key}")
                self.assertNotEqual(slot.default_ar, slot.default_en, f"{item.id}/{slot.key} needs a real translation")
                self.assertGreater(slot.duration, 0.0)
                self.assertGreaterEqual(slot.start, 0.0)
                self.assertTrue(0.0 <= slot.x <= 1.0 and 0.0 <= slot.y <= 1.0)

    def test_ids_are_unique_and_unknown_ids_raise(self):
        ids = [item.id for item in templates.TEMPLATES]
        self.assertEqual(len(ids), len(set(ids)))
        with self.assertRaises(KeyError):
            templates.apply_template("no_such_template", core.VideoStudioProject())


class ApplyTests(unittest.TestCase):
    def test_applying_does_not_touch_the_project(self):
        project = core.VideoStudioProject()
        before = project.to_dict()
        templates.apply_template("intro_bold", project)
        self.assertEqual(project.to_dict(), before, "apply must be pure; insert is the mutation")

    def test_text_is_filled_in_the_project_language(self):
        project = core.VideoStudioProject()
        ar = templates.apply_template("intro_bold", project, lang="ar")
        en = templates.apply_template("intro_bold", project, lang="en")
        self.assertEqual(ar.text_values()["title"], "عنوان الفيديو")
        self.assertEqual(en.text_values()["title"], "Your video title")

    def test_user_values_win_over_defaults(self):
        project = core.VideoStudioProject()
        result = templates.apply_template("intro_bold", project, values={"title": "مراجعة ٢٠٢٦"}, lang="ar")
        self.assertEqual(result.text_values()["title"], "مراجعة ٢٠٢٦")
        self.assertEqual(result.text_values()["subtitle"], "سطر توضيحي قصير")

    def test_a_lower_third_sits_on_the_right_in_arabic_and_the_left_in_english(self):
        project = core.VideoStudioProject()
        ar = templates.apply_template("lower_third_name", project, lang="ar")
        en = templates.apply_template("lower_third_name", project, lang="en")
        self.assertEqual({c.clip.text_style.align for c in ar.clips}, {"right"})
        self.assertEqual({c.clip.text_style.align for c in en.clips}, {"left"})
        # Both lines of the plate share the side, or the second line drifts under the middle.
        self.assertGreater(len(ar.clips), 1)

    def test_arabic_mirrors_a_side_placed_slot_and_leaves_a_centred_one_alone(self):
        lower = templates.get("lower_third_name").slot("name")
        self.assertAlmostEqual(templates.slot_x(lower, "en"), 0.24, places=3)
        self.assertAlmostEqual(templates.slot_x(lower, "ar"), 0.76, places=3)
        title = templates.get("intro_bold").slot("title")
        self.assertEqual(templates.slot_x(title, "ar"), 0.5)
        self.assertEqual(templates.slot_x(title, "en"), 0.5)

    def test_a_centred_title_stays_centred_in_both_languages(self):
        for lang in ("ar", "en"):
            result = templates.apply_template("intro_bold", core.VideoStudioProject(), lang=lang)
            self.assertEqual({c.clip.text_style.align for c in result.clips}, {"center"}, lang)

    def test_geometry_adapts_to_a_vertical_project(self):
        """Same template, four aspects: everything stays inside the frame and legible."""
        for aspect, (w, h) in core.ASPECT_RATIOS.items():
            project = core.VideoStudioProject(aspect_ratio=aspect)
            result = templates.apply_template("reels_hook", project, lang="en")
            self.assertTrue(result.clips, aspect)
            for placed in result.clips:
                clip = placed.clip
                self.assertGreaterEqual(clip.text_style.font_size, templates.LEGIBILITY_FLOOR, aspect)
                # pos_x/pos_y are offsets from the centre, so half the frame is the bound.
                self.assertLessEqual(abs(clip.pos_x), w / 2, f"{aspect} {clip.name}")
                self.assertLessEqual(abs(clip.pos_y), h / 2, f"{aspect} {clip.name}")
                self.assertLessEqual(clip.timeline_end, result.template.duration_s + 0.01, f"{aspect} {clip.name}")

    def test_the_preferred_aspect_is_a_recommendation_not_a_requirement(self):
        project = core.VideoStudioProject(aspect_ratio="16:9")
        result = templates.apply_template("reels_hook", project, lang="ar")
        self.assertEqual(result.template.preferred_aspect, "9:16")
        self.assertTrue(result.clips, "a vertical template must still lay out in a wide project")

    def test_every_inserted_clip_can_actually_draw(self):
        """A clip with no source and no text is a clip that renders nothing, silently."""
        for item in templates.TEMPLATES:
            result = templates.apply_template(item.id, core.VideoStudioProject())
            for placed in result.clips:
                self.assertEqual(placed.clip.clip_type, "text", item.id)
                self.assertTrue(placed.clip.text_style.text.strip(), item.id)
                self.assertEqual(placed.track_type, "text", item.id)

    def test_media_slots_are_declared_not_invented(self):
        """A template never puts a clip on the timeline that points at no media."""
        for item in templates.TEMPLATES:
            result = templates.apply_template(item.id, core.VideoStudioProject())
            for placed in result.clips:
                if placed.clip.clip_type == "video":
                    self.assertTrue(placed.clip.source_path, item.id)
            if item.media_slots:
                self.assertTrue(any("media needed" in w for w in result.warnings), item.id)

    def test_text_lands_where_the_template_says_it_does(self):
        """The renderer draws at its own anchor, so this measures the rendered frame, not the fields."""
        import numpy as np
        for aspect, (w, h) in core.ASPECT_RATIOS.items():
            for item in templates.TEMPLATES:
                application = templates.apply_template(item.id, core.VideoStudioProject(aspect_ratio=aspect),
                                                       lang="en")
                for placed in application.clips:
                    slot = item.slot(placed.clip.ai_metadata["template_slot"])
                    project = core.VideoStudioProject(aspect_ratio=aspect)
                    text_track = next(t for t in project.tracks if t.track_type == "text")
                    text_track.clips.append(placed.clip)
                    frame = project.render_composite_frame(
                        placed.clip.timeline_start + placed.clip.duration / 2.0, 1.0)
                    mask = frame.max(axis=2) > 40
                    ys, xs = np.nonzero(mask)
                    self.assertGreater(len(xs), 0, f"{item.id}/{slot.key} drew nothing at {aspect}")
                    self.assertAlmostEqual(xs.mean() / w, templates.slot_x(slot, "en"), delta=0.06,
                                           msg=f"{item.id}/{slot.key} x at {aspect}")
                    self.assertAlmostEqual(ys.mean() / h, slot.y, delta=0.04,
                                           msg=f"{item.id}/{slot.key} y at {aspect}")

    def test_template_layout_measurement_uses_a_reduced_surface(self):
        """Placement needs bounds, not a full-HD pixel buffer for every text slot."""
        import numpy as np
        from unittest import mock

        style = core.TextStyleSettings(text="Performance check", font_size=80)
        observed = {}

        def fake_render(_style, width, height):
            observed["size"] = (width, height)
            alpha = np.zeros((height, width), dtype=np.float32)
            alpha[20:40, 30:90] = 1.0
            return np.zeros((height, width, 3), dtype=np.uint8), alpha

        with mock.patch.object(templates, "render_text_layer", side_effect=fake_render):
            bounds = templates._rendered_text_bounds(style, 1920, 1080)

        self.assertIsNotNone(bounds)
        sample_width, sample_height = observed["size"]
        self.assertLess(sample_width, 1920)
        self.assertLess(sample_height, 1080)
        self.assertAlmostEqual(bounds[0], 30 * 1920 / sample_width, places=5)
        self.assertAlmostEqual(bounds[1], 20 * 1080 / sample_height, places=5)
        self.assertAlmostEqual(bounds[2], 90 * 1920 / sample_width, places=5)
        self.assertAlmostEqual(bounds[3], 40 * 1080 / sample_height, places=5)

    def test_the_name_plate_lines_share_a_right_edge(self):
        """Two lines aligned to the frame margin by their own font size do not line up."""
        import numpy as np
        for lang in ("ar", "en"):
            project = core.VideoStudioProject()
            application = templates.apply_template("lower_third_name", project, lang=lang)
            edges = []
            for placed in application.clips:
                single = core.VideoStudioProject()
                next(t for t in single.tracks if t.track_type == "text").clips.append(placed.clip)
                frame = single.render_composite_frame(1.0, 1.0)
                ys, xs = np.nonzero(frame.max(axis=2) > 40)
                self.assertGreater(len(xs), 0, f"{lang} {placed.clip.name} drew nothing")
                edges.append((int(xs.max()), int(xs.min())))
            if lang == "ar":
                self.assertLessEqual(max(e[0] for e in edges) - min(e[0] for e in edges), 8, edges)
            else:
                self.assertLessEqual(max(e[1] for e in edges) - min(e[1] for e in edges), 8, edges)

    def test_start_at_shifts_the_whole_template(self):
        project = core.VideoStudioProject()
        result = templates.apply_template("intro_bold", project, start_at=10.0)
        self.assertTrue(all(c.clip.timeline_start >= 10.0 for c in result.clips))

    def test_insert_adds_clips_to_tracks_of_the_right_kind(self):
        project = core.VideoStudioProject()
        result = templates.apply_template("intro_bold", project, lang="ar")
        added = templates.insert_template(project, result)
        self.assertEqual(len(added), len(result.clips))
        placed_text = [c for t in project.tracks if t.track_type == "text" for c in t.clips]
        self.assertEqual(len(placed_text), len([c for c in result.clips if c.track_type == "text"]))

    def test_insert_is_undoable(self):
        project = core.VideoStudioProject()
        project.push_undo_snapshot()
        before = len([c for t in project.tracks for c in t.clips])
        templates.insert_template(project, templates.apply_template("intro_bold", project))
        self.assertGreater(len([c for t in project.tracks for c in t.clips]), before)
        project.undo()
        self.assertEqual(len([c for t in project.tracks for c in t.clips]), before)


class TemplatesDialogTests(unittest.TestCase):
    """The dialog is where a user meets the library, so it is built for real, not mocked."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        import video_studio as vs
        import video_studio_entitlements as entitlements
        from unittest import mock
        self.vs = vs
        self.entitlements = entitlements
        self.tmp = tempfile.TemporaryDirectory()
        self.controller = vs.StudioAppController(custom_data_dir=Path(self.tmp.name))
        # The library is a Pro feature; these tests are about the dialog and the undo behaviour, so
        # they run as a Pro copy. The free copy's refusal has its own test below.
        patcher = mock.patch.object(entitlements, "plan", lambda: entitlements.PRO)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Pro now means a signed snapshot, not the local plan.
        snapshot = pro_snapshot_patch()
        snapshot.start()
        self.addCleanup(snapshot.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def _count_clips(self):
        return len([c for t in self.controller.project.tracks for c in t.clips])

    def test_the_dialog_lists_templates_and_fills_slots_in_the_project_language(self):
        self.controller.settings.data["lang"] = "en"
        dialog = self.vs.TemplatesDialog(self.controller)
        self.assertGreater(dialog.lst.count(), 0)
        self.assertTrue(dialog.btn_insert.isEnabled())
        dialog.cmb_cat.setCurrentIndex(dialog.cmb_cat.findData("lower_third"))
        self.app.processEvents()
        self.assertEqual(dialog.lst.count(), 1)
        field = dialog.findChild(QLineEdit, "TemplateSlot_name")
        self.assertIsNotNone(field)
        self.assertEqual(field.text(), "Full name")
        dialog.close()

    def test_inserting_puts_the_template_on_the_timeline_in_one_undo_step(self):
        self.controller.settings.data["lang"] = "ar"
        before = self._count_clips()
        dialog = self.vs.TemplatesDialog(self.controller)
        dialog.cmb_cat.setCurrentIndex(dialog.cmb_cat.findData("intro_outro"))
        self.app.processEvents()
        dialog._insert()
        self.app.processEvents()
        after = self._count_clips()
        self.assertGreater(after, before)
        self.controller.project.undo()
        self.assertEqual(self._count_clips(), before, "one undo must remove the whole template")
        dialog.close()

    def test_a_typed_slot_replaces_the_default(self):
        self.controller.settings.data["lang"] = "en"
        dialog = self.vs.TemplatesDialog(self.controller)
        dialog.cmb_cat.setCurrentIndex(dialog.cmb_cat.findData("animated_title"))
        self.app.processEvents()
        dialog._fields["title"].setText("My own words")
        dialog._insert()
        self.app.processEvents()
        texts = [c.text_style.text for t in self.controller.project.tracks for c in t.clips
                 if c.clip_type == "text"]
        self.assertIn("My own words", texts)
        dialog.close()

    def test_the_list_row_has_no_stray_unit_letter(self):
        """The row used to end with a lone "ث", which reads as a typo."""
        self.controller.settings.data["lang"] = "ar"
        dialog = self.vs.TemplatesDialog(self.controller)
        rows = [dialog.lst.item(i).text() for i in range(dialog.lst.count())]
        self.assertTrue(rows)
        for row in rows:
            self.assertIn("ثانية", row, row)
            self.assertFalse(row.rstrip().endswith(" ث"), row)
        dialog.close()

    def test_cancel_leaves_the_project_alone(self):
        before = self._count_clips()
        dialog = self.vs.TemplatesDialog(self.controller)
        dialog.reject()
        self.assertEqual(self._count_clips(), before)


if __name__ == "__main__":
    unittest.main()
