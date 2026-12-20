# -*- coding: utf-8 -*-
"""The publish script: which repository it picks, and when it skips an upload.

These run against a fake api object, so they prove the decisions without a network, an account or a
token. The one thing they cannot prove is that Hugging Face accepts the calls, which is what the
build's own probes are for.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.publish_ai_runtime as pub  # noqa: E402


class Entry:
    def __init__(self, path: str, size: int, sha256: str | None = None):
        self.path = path
        self.size = size
        self.lfs = type("Lfs", (), {"sha256": sha256})() if sha256 else None


class FakeApi:
    def __init__(self, whoami: str = "hmzbytes", entries=None, create_error=None,
                 list_error=None, upload_error=None):
        self._whoami = whoami
        self.entries = entries or []
        self.create_error = create_error
        self.list_error = list_error
        self.upload_error = upload_error
        self.created = []
        self.uploaded = []

    def whoami(self):
        return {"name": self._whoami}

    def create_repo(self, repo_id, repo_type="model", private=False, exist_ok=True):
        if self.create_error:
            raise self.create_error
        self.created.append((repo_id, private, exist_ok))
        return f"https://huggingface.co/{repo_id}"

    def get_paths_info(self, repo_id, paths, repo_type="model"):
        if self.list_error:
            raise self.list_error
        return list(self.entries)

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type="model", commit_message=""):
        if self.upload_error:
            raise self.upload_error
        self.uploaded.append((repo_id, path_in_repo))


class TempFiles(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._dir = tempfile.TemporaryDirectory()
        self.dir = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def make(self, name: str, content: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(content)
        return path


class AccountAndRepositoryTests(unittest.TestCase):
    def test_the_account_is_read_from_whoami(self):
        self.assertEqual(pub.account_name(FakeApi("hmzbytes")), "hmzbytes")

    def test_a_whoami_failure_is_a_named_error_not_a_crash(self):
        class Boom(FakeApi):
            def whoami(self):
                raise RuntimeError("401 Invalid username or password")
        with self.assertRaises(pub.PublishError) as caught:
            pub.account_name(Boom())
        self.assertIn("401", str(caught.exception))

    def test_an_empty_account_is_refused(self):
        class Empty(FakeApi):
            def whoami(self):
                return {}
        with self.assertRaises(pub.PublishError):
            pub.account_name(Empty())

    def test_a_matching_account_keeps_the_requested_repository(self):
        repo, matches = pub.effective_repo("hmzbytes/hmz-video-studio-pro-ai-runtime", "hmzbytes")
        self.assertEqual(repo, "hmzbytes/hmz-video-studio-pro-ai-runtime")
        self.assertTrue(matches)

    def test_another_account_publishes_under_itself_and_says_it_does_not_match(self):
        """This is the case that produced a create that reported success and an upload 404."""
        repo, matches = pub.effective_repo("hmzbytes/hmz-video-studio-pro-ai-runtime", "someone-else")
        self.assertEqual(repo, "someone-else/hmz-video-studio-pro-ai-runtime")
        self.assertFalse(matches)

    def test_a_repository_without_an_owner_is_refused(self):
        with self.assertRaises(pub.PublishError):
            pub.effective_repo("hmz-video-studio-pro-ai-runtime", "hmzbytes")


class SkipDecisionTests(TempFiles):
    def test_an_identical_file_is_skipped(self):
        path = self.make("bundle.zip", b"runtime bytes")
        digest = pub.sha256_of(path)
        api = FakeApi(entries=[Entry("bundle.zip", path.stat().st_size, digest)])
        results = pub.publish(api, "hmzbytes/repo", [path])
        self.assertEqual(results, [("bundle.zip", "skipped")])
        self.assertEqual(api.uploaded, [], "an identical file must not be uploaded")

    def test_a_different_file_is_uploaded(self):
        path = self.make("bundle.zip", b"runtime bytes")
        api = FakeApi(entries=[Entry("bundle.zip", 999, "0" * 64)])
        results = pub.publish(api, "hmzbytes/repo", [path])
        self.assertEqual(results, [("bundle.zip", "uploaded")])
        self.assertEqual(api.uploaded, [("hmzbytes/repo", "bundle.zip")])

    def test_a_file_stored_without_a_hash_is_uploaded(self):
        path = self.make("bundle.zip.sha256", b"hash  bundle.zip")
        api = FakeApi(entries=[Entry("bundle.zip.sha256", path.stat().st_size, None)])
        results = pub.publish(api, "hmzbytes/repo", [path])
        self.assertEqual(results, [("bundle.zip.sha256", "uploaded")],
                         "a file with no content hash cannot be proved identical")

    def test_an_unreadable_listing_uploads_rather_than_skipping(self):
        path = self.make("bundle.zip", b"runtime bytes")
        api = FakeApi(list_error=RuntimeError("503 Service Unavailable"))
        results = pub.publish(api, "hmzbytes/repo", [path])
        self.assertEqual(results, [("bundle.zip", "uploaded")])
        self.assertEqual(len(api.uploaded), 1)

    def test_a_missing_file_is_a_named_error(self):
        with self.assertRaises(pub.PublishError):
            pub.publish(FakeApi(), "hmzbytes/repo", [self.dir / "not-there.zip"])

    def test_a_failed_upload_names_the_file(self):
        path = self.make("bundle.zip", b"runtime bytes")
        api = FakeApi(upload_error=RuntimeError("413 too large"))
        with self.assertRaises(pub.PublishError) as caught:
            pub.publish(api, "hmzbytes/repo", [path])
        self.assertIn("bundle.zip", str(caught.exception))
        self.assertIn("413", str(caught.exception))


class EntryPointTests(TempFiles):
    def test_no_token_is_a_clean_exit_2_with_a_reason(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(pub.main(["--repo", "hmzbytes/repo", "--file", "x.zip"]), 2)

    def test_the_repository_id_is_written_for_the_workflow_to_probe(self):
        path = self.make("bundle.zip", b"runtime bytes")
        out = self.dir / "github-output"
        api = FakeApi(whoami="someone-else")
        with mock.patch.dict(sys.modules, {"huggingface_hub": mock.MagicMock(HfApi=lambda token=None: api)}):
            repo = pub.run("hmzbytes/repo", [path], "token", out=out)
        self.assertEqual(repo, "someone-else/repo")
        written = out.read_text(encoding="utf-8")
        self.assertIn("repo_id=someone-else/repo", written)
        self.assertIn("constant_matches=no", written)

    def test_the_repository_id_and_the_match_flag_are_printed_for_the_workflow(self):
        """The workflow reads these two lines from stdout.

        A step cannot read its own output with ${{ steps.<id>.outputs.* }} - that expression is
        filled in before the step runs - so the id has to come back through stdout, and this pins
        the shape the workflow parses.
        """
        import contextlib
        import io
        path = self.make("bundle.zip", b"runtime bytes")
        api = FakeApi(whoami="HMZ-Bytes")
        buffer = io.StringIO()
        with mock.patch.dict(sys.modules, {"huggingface_hub": mock.MagicMock(HfApi=lambda token=None: api)}), \
                contextlib.redirect_stdout(buffer):
            pub.run("hmzbytes/repo", [path], "token")
        out = buffer.getvalue()
        self.assertIn("REPO_ID=HMZ-Bytes/repo", out)
        self.assertIn("CONSTANT_MATCHES=no", out)

    def test_a_create_failure_stops_before_any_upload(self):
        path = self.make("bundle.zip", b"runtime bytes")
        api = FakeApi(create_error=RuntimeError("403 Forbidden"))
        with mock.patch.dict(sys.modules, {"huggingface_hub": mock.MagicMock(HfApi=lambda token=None: api)}):
            with self.assertRaises(pub.PublishError) as caught:
                pub.run("hmzbytes/repo", [path], "token")
        self.assertIn("403", str(caught.exception))
        self.assertEqual(api.uploaded, [])


if __name__ == "__main__":
    unittest.main()
