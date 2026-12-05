"""quire.git_diff against real repositories made in a temp folder."""

import shutil

import pytest

from quire import git, git_diff
from quire.files import PathError

from .test_git import commit_all, repo, run_git  # noqa: F401  (repo is a fixture)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def shown(diff: git_diff.FileDiff) -> list[str]:
    """The hunks as text: "@@ old new", then each line with its sign."""
    signs = {"same": " ", "add": "+", "del": "-"}
    return [
        text
        for hunk in diff.hunks
        for text in (
            f"@@ {hunk.old_start} {hunk.new_start}",
            *(signs[line.kind] + line.text for line in hunk.lines),
        )
    ]


def test_hunks_have_three_lines_around_each_change():
    before = [f"line {n}" for n in range(1, 21)]
    after = [*before[:4], "five", *before[5:15], "new", *before[15:]]
    hunks = git_diff.hunks_of(before, after)
    assert [(hunk.old_start, hunk.new_start, len(hunk.lines)) for hunk in hunks] == [(2, 2, 8), (13, 13, 7)]
    assert [line.text for line in hunks[0].lines if line.kind != "same"] == ["line 5", "five"]
    assert [(line.kind, line.text) for line in hunks[1].lines if line.kind != "same"] == [("add", "new")]


def test_the_file_on_disk_against_the_last_commit(repo):  # noqa: F811
    (repo / "a.py").write_text("one\ntwo\nthree\n")
    (repo / "gone.txt").write_text("was here\n")
    (repo / "same.txt").write_text("same\n")
    (repo / "crlf.txt").write_text("a\nb\n")
    (repo / "data.bin").write_bytes(b"\x00\x01")
    (repo / "sub").mkdir()
    (repo / "sub" / "b c.txt").write_text("in sub\n")
    commit_all(repo)

    (repo / "a.py").write_text("one\n2\nthree\nfour\n")
    (repo / "gone.txt").unlink()
    (repo / "new.txt").write_text("fresh\nlines")
    (repo / "empty.txt").write_text("")
    (repo / "crlf.txt").write_bytes(b"a\r\nb")
    (repo / "data.bin").write_bytes(b"\x00\x02")
    (repo / "sub" / "b c.txt").write_text("in sub\nmore\n")

    changed = git_diff.file_diff(repo, "a.py")
    assert (changed.state, changed.added, changed.removed) == ("changed", 2, 1)
    assert (changed.old_lines, changed.new_lines) == (3, 4)
    assert shown(changed) == ["@@ 1 1", " one", "-two", "+2", " three", "+four"]

    deleted = git_diff.file_diff(repo, "gone.txt")
    assert (deleted.state, shown(deleted)) == ("deleted", ["@@ 1 1", "-was here"])
    new = git_diff.file_diff(repo, "new.txt")
    assert (new.state, new.added, shown(new)) == ("new", 2, ["@@ 1 1", "+fresh", "+lines"])
    assert git_diff.file_diff(repo, "empty.txt").model_dump(exclude={"ref", "repo"}) == {
        "state": "new",
        "hunks": [],
        "added": 0,
        "removed": 0,
        "old_lines": 0,
        "new_lines": 0,
    }
    assert git_diff.file_diff(repo, "same.txt").state == "same"
    assert git_diff.file_diff(repo, "crlf.txt").state == "endings"
    assert git_diff.file_diff(repo, "data.bin").state == "binary"
    # A served folder inside the repository names its files from there.
    assert shown(git_diff.file_diff(repo / "sub", "b c.txt")) == ["@@ 1 1", " in sub", "+more"]

    assert git_diff.file_diff(repo, "no-such-file.txt") is None
    with pytest.raises(PathError):
        git_diff.file_diff(repo, "../a.py")
    with pytest.raises(git.RefError):
        git_diff.file_diff(repo, "a.py", "--output=x")


def test_a_renamed_file_is_compared_with_its_old_name(repo):  # noqa: F811
    (repo / "old.py").write_text("one\ntwo\n")
    commit_all(repo)
    run_git(repo, "mv", "old.py", "new.py")
    (repo / "new.py").write_text("one\ntwo\nthree\n")

    assert git_diff.file_diff(repo, "new.py").state == "new"
    renamed = git_diff.file_diff(repo, "new.py", old="old.py")
    assert (renamed.state, shown(renamed)) == ("changed", ["@@ 1 1", " one", " two", "+three"])


def test_a_file_over_the_limit_is_not_compared(repo, monkeypatch):  # noqa: F811
    (repo / "a.txt").write_text("1\n2\n3\n")
    commit_all(repo)
    (repo / "a.txt").write_text("1\n2\n3\n4\n")
    monkeypatch.setattr(git_diff, "MAX_LINES", 3)
    assert git_diff.file_diff(repo, "a.txt").state == "large"
    monkeypatch.setattr(git_diff, "MAX_LINES", 20_000)
    monkeypatch.setattr(git_diff, "MAX_BYTES", 7)
    assert git_diff.file_diff(repo, "a.txt").state == "large"


def test_before_the_first_commit_every_file_is_new(repo):  # noqa: F811
    (repo / "a.txt").write_text("first\n")
    assert shown(git_diff.file_diff(repo, "a.txt")) == ["@@ 1 1", "+first"]
