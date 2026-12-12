"""Pull real commits and diffs out of this repo's git history.

The review panel never invents diffs: it shows actual commits from
`git log` and the actual patch from `git show`.
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - running the local git binary is this module's job
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Full or abbreviated hex object names only — never option-shaped strings.
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


@dataclass(frozen=True)
class Commit:
    """One commit from the real history."""

    sha: str
    subject: str
    date: str
    body: str


GIT = shutil.which("git")


def _git(args: list[str]) -> str:
    if GIT is None:
        raise RuntimeError("git executable not found on this machine")
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell, git in our own repo
        [GIT, *args],
        cwd=ROOT,
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def commit_count() -> int:
    """How many commits are in the history."""
    out = _git(["rev-list", "--count", "HEAD"])
    return int(out.strip() or 0)


def list_commits() -> list[Commit]:
    """All commits, newest first, with body (trailers included)."""
    out = _git(["log", "--pretty=format:%x00%H%x1f%ad%x1f%s%x1f%b", "--date=short"])
    commits: list[Commit] = []
    for record in out.split("\x00"):
        if not record.strip():
            continue
        parts = record.split("\x1f", 3)
        if len(parts) < 3:
            continue
        sha, date, subject = parts[0], parts[1], parts[2]
        body = parts[3].strip() if len(parts) > 3 else ""
        commits.append(Commit(sha=sha, subject=subject, date=date, body=body))
    return commits


def resolve_commit_sha(sha: str, commits: list[Commit] | None = None) -> str:
    """Return a known full SHA, or raise ValueError if the token is not safe/known.

    Client-controlled select values must not reach `git show` as free-form
    argv (option injection). Only hex SHAs that appear in this repo's log.
    """
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise ValueError(f"invalid commit sha: {sha!r}")
    needle = sha.lower()
    known = commits if commits is not None else list_commits()
    matches = [commit.sha for commit in known if commit.sha.lower().startswith(needle)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"unknown commit sha: {sha!r}")
    raise ValueError(f"ambiguous commit sha: {sha!r} matches {len(matches)} commits")


def commit_diff(sha: str, commits: list[Commit] | None = None) -> str:
    """The real unified diff of one commit (SHA must resolve in this history).

    Pass ``commits`` when the caller already has the log, to avoid a second
    `git log` just to validate the SHA.
    """
    resolved = resolve_commit_sha(sha, commits)
    return _git(["show", "--format=", "--unified=3", resolved])


def pick_commit(index: int) -> tuple[Commit, str]:
    """Fetch a commit by index (clamped) plus its diff."""
    commits = list_commits()
    if not commits:
        raise RuntimeError("no commits found")
    clamped = max(0, min(index, len(commits) - 1))
    commit = commits[clamped]
    return commit, commit_diff(commit.sha, commits)
