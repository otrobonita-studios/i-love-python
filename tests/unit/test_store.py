"""Unit tests for review/store.py: SHA allowlisting before git show."""

from __future__ import annotations

import pytest

from review import store
from review.store import Commit


def test_resolve_commit_sha_accepts_known_full_sha() -> None:
    commits = store.list_commits()
    assert commits, "repo must have real history for this test"
    resolved = store.resolve_commit_sha(commits[0].sha, commits)
    assert resolved == commits[0].sha


def test_resolve_commit_sha_accepts_abbreviation() -> None:
    commits = store.list_commits()
    short = commits[0].sha[:7]
    resolved = store.resolve_commit_sha(short, commits)
    assert resolved == commits[0].sha


@pytest.mark.parametrize(
    "bad",
    [
        "-o",
        "--output=/tmp/x",
        "--pretty=format:hax",
        "HEAD",
        "main",
        "../evil",
        "not-a-sha",
        "",
        "123",  # too short
    ],
)
def test_resolve_commit_sha_rejects_option_shaped_and_non_hex(bad: str) -> None:
    with pytest.raises(ValueError, match="invalid commit sha"):
        store.resolve_commit_sha(bad, commits=[])


def test_resolve_commit_sha_rejects_unknown_hex() -> None:
    fake = "deadbeef" + "a" * 32  # 40 hex chars, not in history
    with pytest.raises(ValueError, match="unknown commit sha"):
        store.resolve_commit_sha(
            fake,
            commits=[
                Commit(
                    sha="0123456789abcdef0123456789abcdef01234567",
                    subject="x",
                    date="2026-01-01",
                    body="",
                ),
            ],
        )


def _c(sha: str) -> Commit:
    return Commit(sha=sha, subject="x", date="2026-01-01", body="")


def test_resolve_commit_sha_rejects_ambiguous_prefix() -> None:
    commits = [_c("abcdef1" + "0" * 33), _c("abcdef1" + "1" * 33)]
    with pytest.raises(ValueError, match="ambiguous commit sha"):
        store.resolve_commit_sha("abcdef1", commits)
    # a longer, unique prefix still resolves
    assert store.resolve_commit_sha("abcdef11", commits) == commits[1].sha


def test_commit_diff_reuses_given_log(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_git(args: list[str]) -> str:
        calls.append(args)
        return "diff --git a/x b/x\n"

    monkeypatch.setattr(store, "_git", fake_git)
    sha = "0123456789abcdef0123456789abcdef01234567"
    assert store.commit_diff(sha[:7], [_c(sha)]).startswith("diff --git")
    assert calls == [["show", "--format=", "--unified=3", sha]]  # no extra `git log`


def test_commit_diff_rejects_before_git(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def boom(args: list[str]) -> str:
        calls.append(args)
        raise AssertionError("git must not run for invalid sha")

    monkeypatch.setattr(store, "_git", boom)
    with pytest.raises(ValueError, match="invalid commit sha"):
        store.commit_diff("--output=/tmp/x")
    assert calls == []
