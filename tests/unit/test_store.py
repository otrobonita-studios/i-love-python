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


def test_commit_diff_rejects_before_git(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def boom(args: list[str]) -> str:
        calls.append(args)
        raise AssertionError("git must not run for invalid sha")

    monkeypatch.setattr(store, "_git", boom)
    with pytest.raises(ValueError, match="invalid commit sha"):
        store.commit_diff("--output=/tmp/x")
    assert calls == []
