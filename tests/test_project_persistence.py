# -*- coding: utf-8 -*-
"""Saving and reopening a project must never lose the customer's work.

Two failures are covered here:
  * a crash or power cut during a save leaving a truncated .hvsp (the file was written in place);
  * opening a project written by a newer build and saving it, which used to relabel the file as
    this build's schema and drop every field this build did not understand.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import video_studio_core as core  # noqa: E402
from video_studio_core import (  # noqa: E402
    PROJECT_SCHEMA_VERSION,
    SCHEMA_VERSION_KEY,
    TimelineClip,
    VideoStudioProject,
)


def _project_with_one_clip(name: str = "clip") -> VideoStudioProject:
    project = VideoStudioProject()
    project.tracks[0].clips.append(
        TimelineClip(name=name, clip_type="video", timeline_start=1.0, duration=2.0))
    return project


class AtomicSaveTests(unittest.TestCase):
    def test_a_save_replaces_the_file_and_keeps_the_previous_one_as_backup(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "project.hvsp"
            first = _project_with_one_clip("first")
            first.save_project_file(str(path))
            self.assertTrue(path.is_file())

            second = _project_with_one_clip("second")
            second.save_project_file(str(path))

            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["tracks"][0]["clips"][0]["name"], "second")
            backup = Path(str(path) + ".bak")
            self.assertTrue(backup.is_file(), "the previous good version must be kept")
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["tracks"][0]["clips"][0]["name"], "first")
            self.assertFalse(Path(str(path) + ".tmp").exists(), "no temporary file may be left behind")

    def test_a_failed_replace_leaves_the_original_file_untouched(self):
        """The failure that matters: the swap fails after the bytes were written to the temp file."""
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "project.hvsp"
            _project_with_one_clip("original").save_project_file(str(path))
            before = path.read_text(encoding="utf-8")

            with patch.object(core.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    _project_with_one_clip("half-written").save_project_file(str(path))

            self.assertEqual(path.read_text(encoding="utf-8"), before, "the saved project must be unchanged")
            self.assertFalse(Path(str(path) + ".tmp").exists(), "the temporary file must be cleaned up")

    def test_a_failed_write_leaves_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "project.hvsp"
            real_open = open

            def exploding_open(file, *args, **kwargs):
                handle = real_open(file, *args, **kwargs)
                if str(file).endswith(".tmp"):
                    class Exploding:
                        def __enter__(self_inner):
                            return self_inner

                        def __exit__(self_inner, *exc):
                            handle.close()
                            return False

                        def write(self_inner, _data):
                            handle.write("{truncated")
                            raise OSError("no space left on device")

                        def flush(self_inner):
                            raise OSError("no space left on device")

                        def fileno(self_inner):
                            return handle.fileno()
                    return Exploding()
                return handle

            with patch("builtins.open", side_effect=exploding_open):
                with self.assertRaises(OSError):
                    _project_with_one_clip("x").save_project_file(str(path))
            self.assertFalse(path.exists(), "nothing may be created when the write itself fails")
            self.assertFalse(Path(str(path) + ".tmp").exists())


class NewerSchemaTests(unittest.TestCase):
    def _future_file(self) -> dict:
        data = json.loads(_project_with_one_clip("keep").to_json_string())
        data["future_flag"] = {"anything": [1, 2, 3]}
        data["tracks"][0]["colour_tag"] = "blue"
        data["tracks"][0]["clips"][0]["future_clip_field"] = 42
        data["tracks"][0]["clips"][0]["color"]["future_grade"] = 1.5
        data[SCHEMA_VERSION_KEY] = PROJECT_SCHEMA_VERSION + 7
        return data

    def test_unknown_fields_survive_a_load_and_save_round_trip(self):
        loaded = VideoStudioProject()
        loaded.load_from_json_string(json.dumps(self._future_file()))
        again = json.loads(loaded.to_json_string())

        self.assertEqual(again["future_flag"], {"anything": [1, 2, 3]})
        self.assertEqual(again["tracks"][0]["colour_tag"], "blue")
        self.assertEqual(again["tracks"][0]["clips"][0]["future_clip_field"], 42)
        self.assertEqual(again["tracks"][0]["clips"][0]["color"]["future_grade"], 1.5)

    def test_a_newer_file_is_not_relabelled_as_this_builds_schema(self):
        loaded = VideoStudioProject()
        loaded.load_from_json_string(json.dumps(self._future_file()))
        self.assertEqual(json.loads(loaded.to_json_string())[SCHEMA_VERSION_KEY], PROJECT_SCHEMA_VERSION + 7)

    def test_a_normal_project_still_writes_this_builds_schema(self):
        project = _project_with_one_clip()
        self.assertEqual(json.loads(project.to_json_string())[SCHEMA_VERSION_KEY], PROJECT_SCHEMA_VERSION)

    def test_unknown_fields_do_not_leak_between_projects(self):
        future = VideoStudioProject()
        future.load_from_json_string(json.dumps(self._future_file()))
        plain = VideoStudioProject()
        self.assertNotIn("future_flag", json.loads(plain.to_json_string()))


if __name__ == "__main__":
    unittest.main()
