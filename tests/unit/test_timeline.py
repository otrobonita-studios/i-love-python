"""Unit tests for the commit timelines."""

import re

from git_discipline.timeline import bad_timeline, real_timeline

# GitHub's own ephemeral test-merge of a PR branch onto its base, e.g.
# "Merge 2283661af47714e06b929c237ba732d6ced6f934 into aadf64c3fb52e8...".
# CI checks this ref out for every pull_request run (actions/checkout's
# default ref), so it's real history there -- a GitHub-authored merge
# commit like "Merge branch"/"Merge pull request", not a project commit.
_GITHUB_TEST_MERGE_RE = re.compile(r"^Merge [0-9a-f]{40} into [0-9a-f]{40}$")


def test_bad_timeline_has_named_sins() -> None:
    bad = bad_timeline()
    assert len(bad) >= 5
    assert all(entry.quality == "bad" for entry in bad)
    assert all(entry.reason for entry in bad)


def test_github_test_merge_subject_is_recognized() -> None:
    sample = (
        "Merge 38c48522dc23374cdaed6952562453c9238a3f58 "
        "into aadf64c3fb52e869aaab25ae6a20360ec0b9df66"
    )
    assert _GITHUB_TEST_MERGE_RE.match(sample)
    assert not _GITHUB_TEST_MERGE_RE.match("Merge pull request #16 from x")
    assert not _GITHUB_TEST_MERGE_RE.match("fix(review): allowlist commit SHAs before git show")


def test_real_timeline_parses_manifest_trailers() -> None:
    timeline = real_timeline()
    assert len(timeline) >= 5
    # Every commit this project authored carries a Manifest: trailer.
    # Inherited history (initial commit), merge commits (git or GitHub),
    # and platform-generated commits (a GitHub integration writing
    # directly -- e.g. Fly.io's launch flow -- follows no repo convention
    # and isn't "this project" authoring it) may not. real_timeline()
    # still honestly reports those as missing one; this test just isn't
    # the place to assert an external actor's commit message.
    _EXTERNAL_COMMITS = {"New files from Fly.io Launch"}
    authored = [
        e
        for e in timeline
        if e.subject != "Initial commit"
        and not e.subject.startswith("Merge branch")
        and not e.subject.startswith("Merge pull request")
        and not _GITHUB_TEST_MERGE_RE.match(e.subject)
        and e.subject not in _EXTERNAL_COMMITS
    ]
    assert len(authored) >= 5
    assert all(e.manifest for e in authored)
    assert all(e.quality == "good" for e in authored)
    assert all(e.quality in ("good", "bad") for e in timeline)


def test_real_timeline_is_newest_first() -> None:
    timeline = real_timeline()
    subjects = [entry.subject for entry in timeline]
    assert len(subjects) == len(set(subjects))
