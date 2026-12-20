# -*- coding: utf-8 -*-
"""Publish the AI runtime bundle to Hugging Face, and skip an upload that changes nothing.

Why this exists as a script rather than as PowerShell in the workflow: the step used to talk to the
Hugging Face HTTP API by hand, and the hand-rolled version failed in a way that hid its own cause.
The repository create call answered HTTP 200, the upload then answered 404 "Repository not found",
and nothing in the log said which of the two was lying. The client library owns this protocol, and
its errors name the account and the repository instead of a bare status code.

Three things it does that the hand-rolled version did not:

* It asks the API who the token belongs to and prints that, because a token for an account other
  than the one in the repository name is the likeliest reason a create call succeeds and the upload
  then cannot find the repository.
* When the token belongs to a different account, it publishes under the account the token actually
  owns and prints the repository id it used, rather than failing. The workflow probes that id, so
  the check at the end still proves the file a stranger can reach. A mismatch is reported as a
  warning, never silently: the application's constant has to be changed deliberately, in its own
  change, by someone who has seen the real URL.
* It compares each file with what is already there and skips the upload when the bytes match. The
  runtime is identical across most builds; re-uploading hundreds of megabytes on every release tag
  is traffic on his account for no gain. A comparison that cannot be made uploads, never skips: a
  redundant upload is cheap, a stale bundle the app downloads and then rejects is not.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple


class PublishError(RuntimeError):
    """Something the operator has to fix, stated in one line they can act on."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def account_name(api: Any) -> str:
    """The account the token belongs to, as the API reports it."""
    try:
        who = api.whoami()
    except Exception as exc:  # noqa: BLE001 - any failure here means we cannot know the owner
        raise PublishError(f"could not read the token's account: {type(exc).__name__}: {exc}") from exc
    name = ""
    if isinstance(who, dict):
        name = str(who.get("name") or who.get("user") or "")
    if not name:
        raise PublishError("the token's account came back empty, so the owner cannot be checked")
    return name


def effective_repo(requested: str, account: str) -> Tuple[str, bool]:
    """The repository to publish to, and whether it is the one the caller asked for.

    A token can only write inside its own namespace, so when the two disagree the account wins: the
    alternative is a create call that reports success and an upload that cannot find the repository.
    """
    if "/" not in requested:
        raise PublishError(f"the repository name {requested!r} has no owner part")
    owner, name = requested.split("/", 1)
    if account.lower() == owner.lower():
        return requested, True
    return f"{account}/{name}", False


def remote_identity(api: Any, repo: str, name: str) -> Optional[Tuple[int, Optional[str]]]:
    """(size, sha256) of the file already in the repository, or None when it cannot be read.

    Hugging Face reports the sha256 of a file stored through LFS as the LFS object id. A file small
    enough to be stored without LFS has no content hash in the listing, so only its size is known.
    """
    try:
        entries = api.get_paths_info(repo_id=repo, paths=[name], repo_type="model")
    except Exception as exc:  # noqa: BLE001 - an unreadable listing must lead to an upload
        print(f"  could not read the existing {name}: {type(exc).__name__}: {exc}")
        return None
    for entry in entries or []:
        if getattr(entry, "path", None) != name:
            continue
        size = getattr(entry, "size", None)
        lfs = getattr(entry, "lfs", None)
        digest = getattr(lfs, "sha256", None) if lfs is not None else None
        if size is None:
            return None
        return int(size), (str(digest).lower() if digest else None)
    return None


def publish(api: Any, repo: str, files: Iterable[Path], commit_message: str = "") -> List[Tuple[str, str]]:
    """Upload the files that are new or different, and return (name, action) per file."""
    results: List[Tuple[str, str]] = []
    for path in files:
        path = Path(path)
        if not path.is_file():
            raise PublishError(f"{path} does not exist")
        name = path.name
        size = path.stat().st_size
        digest = sha256_of(path)
        existing = remote_identity(api, repo, name)
        if existing is not None and existing[1] is not None:
            remote_size, remote_digest = existing
            if remote_size == size and remote_digest == digest:
                print(f"  {name}: already there and identical (sha256 {digest}, {size} bytes), upload skipped")
                results.append((name, "skipped"))
                continue
        try:
            api.upload_file(
                path_or_fileobj=str(path),
                path_in_repo=name,
                repo_id=repo,
                repo_type="model",
                commit_message=commit_message or f"publish {name} ({digest[:12]})",
            )
        except Exception as exc:  # noqa: BLE001 - any failure is fatal and must name the file
            raise PublishError(f"uploading {name} failed: {type(exc).__name__}: {exc}") from exc
        print(f"  {name}: uploaded (sha256 {digest}, {size} bytes)")
        results.append((name, "uploaded"))
    return results


def run(repo: str, files: Iterable[Path], token: Optional[str], out: Any = None) -> str:
    from huggingface_hub import HfApi  # imported here so the tests can inject a fake api

    api = HfApi(token=token)
    account = account_name(api)
    print(f"whoami: {account}")
    target, matches = effective_repo(repo, account)
    if matches:
        print(f"repository: {target} (the account the token owns, as requested)")
    else:
        print(f"::warning title=AI runtime::the token belongs to {account}, not "
              f"{repo.split('/', 1)[0]}: publishing to {target} instead")
    try:
        created = api.create_repo(repo_id=target, repo_type="model", private=False, exist_ok=True)
        print(f"create_repo: {created}")
    except Exception as exc:  # noqa: BLE001 - a repository we cannot create is a hard stop
        raise PublishError(f"could not create or find {target}: {type(exc).__name__}: {exc}") from exc
    publish(api, target, files)
    print(f"REPO_ID={target}")
    print(f"CONSTANT_MATCHES={'yes' if matches else 'no'}")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"repo_id={target}\n")
            handle.write(f"constant_matches={'yes' if matches else 'no'}\n")
    return target


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Publish the AI runtime bundle to Hugging Face.")
    parser.add_argument("--repo", required=True, help="owner/name on Hugging Face")
    parser.add_argument("--file", action="append", default=[], help="file to publish; repeatable")
    parser.add_argument("--token", default=None, help="defaults to $HF_TOKEN")
    parser.add_argument("--github-output", default=None,
                        help="file to append repo_id and constant_matches to, e.g. $GITHUB_OUTPUT")
    args = parser.parse_args(argv)

    token = args.token or os.environ.get("HF_TOKEN") or None
    if not token:
        print("HF_TOKEN is not set: the AI runtime cannot be published", file=sys.stderr)
        return 2
    try:
        run(args.repo, [Path(f) for f in args.file], token, out=args.github_output)
    except PublishError as exc:
        print(f"publish failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main() in the tests
    raise SystemExit(main())
