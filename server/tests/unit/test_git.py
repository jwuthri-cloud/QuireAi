"""quire.git against real repositories made in a temp folder. The identity is given per command; no
global or system config is read or written by these tests."""

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from quire import git
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.files import PathError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

IDENTITY = ["-c", "user.name=test", "-c", "user.email=test@example.com"]


def run_git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *IDENTITY, *args], cwd=repo, capture_output=True, check=True)
    return done.stdout.decode()


def commit_all(repo: Path, message: str = "commit") -> None:
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", message)


def append_config(repo: Path, text: str) -> None:
    """Writes straight into the temp repository's own .git/config, as a hostile repository would."""
    with (repo / ".git" / "config").open("a") as config:
        config.write(text)


def marker_script(folder: Path, marker: Path) -> Path:
    """A program that leaves `marker` behind when it runs."""
    script = folder / "leave-marker.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main", ".")
    return root


def notebook(source: str, outputs: list | None = None) -> Notebook:
    count = 1 if outputs else None
    return Notebook(
        cells=[Cell(id="c0", kind="code", source=source, outputs=outputs or [], execution_count=count)]
    )


def test_outside_a_repository_and_without_git(tmp_path, monkeypatch):
    plain = tmp_path.resolve()
    assert git.repository(plain) is None
    assert git.status(plain) is None
    monkeypatch.setattr(git.shutil, "which", lambda name: None)
    assert git.repository(plain) is None


def test_status_names_with_spaces_quotes_and_non_ascii(repo):
    names = ["with space.ipynb", 'quote"d.ipynb', "naïve 日本.ipynb", "tab\there.ipynb", "kept.ipynb"]
    for name in names:
        (repo / name).write_text("one\n")
    (repo / "gone.ipynb").write_text("gone\n")
    (repo / "old name.ipynb").write_text("moved\n")
    commit_all(repo)
    for name in names[:4]:
        (repo / name).write_text("two\n")
    (repo / "gone.ipynb").unlink()
    run_git(repo, "mv", "old name.ipynb", "new näme.ipynb")
    (repo / "staged é.ipynb").write_text("new\n")
    run_git(repo, "add", "staged é.ipynb")
    (repo / "loose 'one'.ipynb").write_text("new\n")
    (repo / "new folder").mkdir()
    (repo / "new folder" / "inside.ipynb").write_text("new\n")

    found = git.status(repo)
    assert found is not None and found.branch == "main" and found.commit is not None
    changes = {entry.path: (entry.status, entry.old_path) for entry in found.files}
    assert changes == {
        "with space.ipynb": ("modified", None),
        'quote"d.ipynb': ("modified", None),
        "naïve 日本.ipynb": ("modified", None),
        "tab\there.ipynb": ("modified", None),
        "gone.ipynb": ("deleted", None),
        "new näme.ipynb": ("renamed", "old name.ipynb"),
        "staged é.ipynb": ("added", None),
        "loose 'one'.ipynb": ("untracked", None),
        "new folder/": ("untracked", None),
    }


def test_status_of_a_subfolder_is_relative_to_it(repo):
    (repo / "sub").mkdir()
    (repo / "sub" / "a.ipynb").write_text("one\n")
    (repo / "top.ipynb").write_text("one\n")
    commit_all(repo)
    (repo / "sub" / "a.ipynb").write_text("two\n")
    (repo / "top.ipynb").write_text("two\n")
    (repo / "sub" / "deeper").mkdir()
    (repo / "sub" / "deeper" / "b.ipynb").write_text("new\n")

    served = repo / "sub"
    found = git.status(served)
    assert found is not None
    assert {entry.path: entry.status for entry in found.files} == {
        "a.ipynb": "modified",
        "deeper/": "untracked",
    }
    deeper = git.status(served, "deeper")
    assert deeper is not None and [entry.path for entry in deeper.files] == ["deeper/"]


def test_parse_status_reads_every_kind_of_record():
    records = [
        "# branch.oid (initial)",
        "# branch.head (detached)",
        "1 .M N... 100644 100644 100644 aaaa aaaa top/a b.ipynb",
        "2 R. N... 100644 100644 100644 aaaa aaaa R100 top/new.ipynb",
        "top/old.ipynb",
        "2 R. N... 100644 100644 100644 aaaa aaaa R100 top/in.ipynb",
        "elsewhere/out.ipynb",
        "u UU N... 100644 100644 100644 100644 aaaa bbbb cccc top/both.ipynb",
        "? top/new dir/",
        "1 M. N... 100644 100644 100644 aaaa bbbb outside.ipynb",
        "",
    ]
    served = git.Place(Path("/repo"), "", "top/")
    read = git.parse_status("\0".join(records).encode(), served.page)
    assert (read.branch, read.commit) == (None, None)
    assert [
        (entry.path, entry.status, entry.old_path, entry.staged, entry.unstaged) for entry in read.files
    ] == [
        ("a b.ipynb", "modified", None, False, True),
        ("new.ipynb", "renamed", "old.ipynb", True, False),
        ("in.ipynb", "renamed", None, True, False),  # it came from outside the served folder
        ("both.ipynb", "conflicted", None, False, True),
        ("new dir/", "untracked", None, False, True),
    ]
    assert read.staged_outside == 1  # outside.ipynb is staged, and the page cannot name it


def test_a_path_outside_the_folder_is_refused(repo):
    (repo / "sub").mkdir()
    served = repo / "sub"
    with pytest.raises(PathError):
        git.status(served, "..")
    with pytest.raises(PathError):
        git.show(served, "../a.ipynb")
    with pytest.raises(PathError):
        git.show(repo, "/etc/passwd")


def test_a_hostile_fsmonitor_does_not_run(repo, tmp_path):
    (repo / "a.ipynb").write_text("one\n")
    commit_all(repo)
    marker = tmp_path / "fsmonitor-ran"
    append_config(repo, f"[core]\n\tfsmonitor = {marker_script(tmp_path, marker)}\n")
    (repo / "a.ipynb").write_text("two\n")

    found = git.status(repo)
    assert found is not None and [entry.path for entry in found.files] == ["a.ipynb"]
    assert git.show(repo, "a.ipynb") == b"one\n"
    assert not marker.exists()
    # The control: plain git does run it. Without this, the test above would prove nothing.
    subprocess.run(["git", "status"], cwd=repo, capture_output=True, check=False)
    assert marker.exists()


def test_hostile_filters_and_hooks_do_not_run(repo, tmp_path):
    (repo / "a.ipynb").write_text("one\n")
    commit_all(repo)
    filter_ran = tmp_path / "filter-ran"
    hook_ran = tmp_path / "hook-ran"
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    marker_script(hooks, hook_ran).rename(hooks / "post-index-change")
    script = marker_script(tmp_path, filter_ran)
    append_config(
        repo,
        f'[filter "evil.name"]\n\tclean = {script}\n\tprocess = {script}\n\trequired = true\n'
        f"[core]\n\thooksPath = {hooks}\n",
    )
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("* filter=evil.name\n")
    (repo / "a.ipynb").write_text("two\n")

    found = git.status(repo)
    assert found is not None and {entry.path for entry in found.files} == {"a.ipynb"}
    assert not filter_ran.exists() and not hook_ran.exists()
    subprocess.run(["git", "status"], cwd=repo, capture_output=True, check=False)  # the control
    assert filter_ran.exists()


def test_a_hostile_process_under_quires_filter_name_does_not_run(repo, tmp_path):
    (repo / "a.ipynb").write_text("one\n")
    commit_all(repo)
    filter_ran = tmp_path / "filter-ran"
    append_config(repo, f'[filter "quire-strip"]\n\tprocess = {marker_script(tmp_path, filter_ran)}\n')
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("*.ipynb filter=quire-strip\n")
    (repo / "a.ipynb").write_text("two\n")

    found = git.status(repo)
    assert found is not None and [entry.path for entry in found.files] == ["a.ipynb"]
    assert not filter_ran.exists()


def test_show_reads_the_committed_bytes(repo):
    assert git.show(repo, "a.ipynb") is None  # no commit yet
    (repo / "a.ipynb").write_text("committed\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "b c.ipynb").write_text("in sub\n")
    commit_all(repo)
    (repo / "a.ipynb").write_text("changed on disk\n")
    (repo / "new.ipynb").write_text("new\n")

    assert git.show(repo, "a.ipynb") == b"committed\n"
    assert git.show(repo, "a.ipynb", "HEAD~0") == b"committed\n"
    assert git.show(repo / "sub", "b c.ipynb") == b"in sub\n"
    assert git.show(repo, "new.ipynb") is None
    assert git.show(repo, "sub") is None  # a folder, not a file
    for bad in ("--output=x", "HEAD..main", "HEAD:a.ipynb", "", "a b"):
        with pytest.raises(git.RefError):
            git.show(repo, "a.ipynb", bad)
    with pytest.raises(git.RefError):
        git.show(repo, "a.ipynb", "no-such-branch")


def outputs_of_staged(repo: Path, name: str) -> list:
    staged = json.loads(run_git(repo, "cat-file", "blob", f":{name}"))
    return staged["cells"][0]["outputs"]


def test_the_filter_turns_on_and_off(repo):
    output = {"output_type": "stream", "name": "stdout", "text": "out\n"}
    ipynb.write(repo / "a.ipynb", notebook("print('out')"), None)
    commit_all(repo)
    attributes = repo / ".git" / "info" / "attributes"
    attributes.parent.mkdir(exist_ok=True)
    attributes.write_text("*.bin binary")  # the user's own line, without a newline at the end

    before = git.filter_state(repo)
    assert (before.on, before.clean, before.attributes) == (False, None, False)
    assert before.command.endswith(" -m quire strip") and before.attributes_path == str(attributes)
    assert not git.strips_outputs(repo, "a.ipynb")

    on = git.set_filter(repo, True)
    assert (on.on, on.clean, on.attributes) == (True, on.command, True)
    assert run_git(repo, "config", "--local", "--get", git.FILTER_KEY).strip() == on.command
    assert attributes.read_text() == "*.bin binary\n*.ipynb filter=quire-strip\n"
    assert git.set_filter(repo, True) == on  # a second time changes nothing
    assert attributes.read_text().count("quire-strip") == 1
    assert git.strips_outputs(repo, "a.ipynb")
    assert run_git(repo, "status", "--porcelain", "--untracked-files=all") == ""  # no tracked file changed

    # Git now runs `quire strip` on the notebook: the commit has no outputs, the file keeps them.
    ipynb.write(repo / "a.ipynb", notebook("print('out again')", [output]), ipynb.read(repo / "a.ipynb")[1])
    run_git(repo, "add", "a.ipynb")
    assert outputs_of_staged(repo, "a.ipynb") == []
    assert ipynb.read(repo / "a.ipynb")[0].cells[0].outputs == [output]
    run_git(repo, "commit", "-q", "-m", "stripped")
    # A change of outputs only is no change of content. The config of Quire's calls keeps its own filter
    # (while it turns off every other one), so git compares the stripped notebook with the commit.
    later = {"output_type": "stream", "name": "stdout", "text": "later\n"}
    ipynb.write(repo / "a.ipynb", notebook("print('out again')", [later]), ipynb.read(repo / "a.ipynb")[1])
    compared = git._run(repo, ["diff", "--name-only"], config=git._filter_overrides(repo))
    assert compared.stdout == b""

    off = git.set_filter(repo, False)
    assert (off.on, off.clean, off.attributes) == (False, None, False)
    assert attributes.read_text() == "*.bin binary\n"
    assert "quire-strip" not in (repo / ".git" / "config").read_text()
    assert not git.strips_outputs(repo, "a.ipynb")


def test_a_filter_command_from_elsewhere_is_not_on(repo):
    run_git(repo, "config", "--local", git.FILTER_KEY, "cat")
    state = git.filter_state(repo)
    assert (state.on, state.clean) == (False, "cat")
    assert git.set_filter(repo, True).clean == state.command


def state(root: Path, relative: str = "") -> dict[str, tuple[str, bool, bool]]:
    found = git.changes(root, relative)
    assert found is not None
    return {entry.path: (entry.status, entry.staged, entry.unstaged) for entry in found.files}


@pytest.fixture
def own_config(tmp_path, monkeypatch):
    """A commit is the user's own git, with the user's config. Here that is one file in a temp home: a
    name and an email, and nothing of the machine's own (its global hooks, its signing)."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = test@example.com\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg"))


def write_hook(repo: Path, name: str, body: str) -> None:
    path = repo / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def test_changes_says_what_is_staged_and_what_is_not(repo):
    for name in ("staged.txt", "both.txt", "edited.txt", "gone.txt"):
        (repo / name).write_text("one\n")
    commit_all(repo)
    (repo / "staged.txt").write_text("two\n")
    (repo / "both.txt").write_text("two\n")
    run_git(repo, "add", "staged.txt", "both.txt")
    (repo / "both.txt").write_text("three\n")
    (repo / "edited.txt").write_text("two\n")
    (repo / "gone.txt").unlink()
    (repo / "new.txt").write_text("new\n")

    found = git.changes(repo)
    assert found is not None
    assert (found.branch, found.toplevel, found.folder, found.staged_outside) == ("main", str(repo), "", 0)
    assert state(repo) == {
        "staged.txt": ("modified", True, False),
        "both.txt": ("modified", True, True),
        "edited.txt": ("modified", False, True),
        "gone.txt": ("deleted", False, True),
        "new.txt": ("untracked", False, True),
    }


def test_stage_and_unstage_also_before_the_first_commit(repo):
    (repo / "a.txt").write_text("one\n")
    (repo / "*.txt").write_text("a name, not a pattern\n")
    (repo / "dir").mkdir()
    (repo / "dir" / "b c.txt").write_text("one\n")
    untracked = ("untracked", False, True)
    assert state(repo) == {"a.txt": untracked, "*.txt": untracked, "dir/": untracked}

    git.stage(repo, "", ["*.txt", "dir/"], True)
    added = ("added", True, False)
    assert state(repo) == {"a.txt": untracked, "*.txt": added, "dir/b c.txt": added}
    git.stage(repo, "", ["dir/b c.txt"], False)
    assert state(repo) == {"a.txt": untracked, "*.txt": added, "dir/": untracked}

    commit_all(repo)
    (repo / "a.txt").unlink()
    git.stage(repo, "", ["a.txt"], True)  # a file that is gone: its deletion is staged
    assert state(repo) == {"a.txt": ("deleted", True, False)}
    git.stage(repo, "", ["a.txt"], False)
    assert state(repo) == {"a.txt": ("deleted", False, True)}

    for bad in ("../a.txt", "/etc/passwd", ""):
        with pytest.raises(PathError):
            git.stage(repo, "", [bad], True)


def test_stage_runs_the_clean_filter_and_no_hook(repo, tmp_path):
    (repo / "a.txt").write_text("one\n")
    commit_all(repo)
    filter_ran = tmp_path / "filter-ran"
    hook_ran = tmp_path / "hook-ran"
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    marker_script(hooks, hook_ran).rename(hooks / "post-index-change")
    script = marker_script(tmp_path, filter_ran)
    append_config(repo, f'[filter "mine"]\n\tclean = {script}\n[core]\n\thooksPath = {hooks}\n')
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("* filter=mine\n")
    (repo / "a.txt").write_text("two\n")

    assert state(repo) == {"a.txt": ("modified", False, True)}
    assert not filter_ran.exists()  # reading the changes runs nothing
    git.stage(repo, "", ["a.txt"], True)
    assert state(repo) == {"a.txt": ("modified", True, False)}
    assert filter_ran.exists() and not hook_ran.exists()


def test_a_served_folder_that_holds_repositories(tmp_path):
    served = (tmp_path / "served").resolve()
    (served / "one" / "sub").mkdir(parents=True)
    (served / "two").mkdir()
    for name in ("one", "two"):
        run_git(served / name, "init", "-q", "-b", name, ".")
    (served / "one" / "sub" / "a.ipynb").write_text("one\n")
    commit_all(served / "one")
    (served / "one" / "sub" / "a.ipynb").write_text("two\n")
    (served / "two" / "b.txt").write_text("new\n")
    (served / "loose.txt").write_text("in no repository\n")

    assert git.status(served) is None
    assert git.changes(served) is None and git.changes(served, "loose.txt") is None
    one = git.changes(served, "one/sub/a.ipynb")
    assert one is not None and (one.branch, one.toplevel, one.folder) == ("one", str(served / "one"), "one/")
    assert state(served, "one/sub/a.ipynb") == {"one/sub/a.ipynb": ("modified", False, True)}
    assert state(served, "one/sub/gone/x.ipynb") == state(
        served, "one"
    )  # a file that is gone has its repository
    assert state(served, "two") == {"two/b.txt": ("untracked", False, True)}
    assert git.show(served, "one/sub/a.ipynb") == b"one\n"
    assert git.strips_outputs(served, "one/sub/a.ipynb") is False
    with pytest.raises(git.GitError):
        git.show(served, "loose.txt")

    git.stage(served, "one", ["one/sub/a.ipynb"], True)
    assert state(served, "one") == {"one/sub/a.ipynb": ("modified", True, False)}
    with pytest.raises(PathError):
        git.stage(served, "one", ["two/b.txt"], True)  # a file of another repository
    with pytest.raises(git.GitError):
        git.stage(served, "", ["loose.txt"], True)


def test_what_is_staged_outside_the_served_folder_is_counted(repo):
    (repo / "sub").mkdir()
    (repo / "sub" / "in.txt").write_text("one\n")
    (repo / "out.txt").write_text("one\n")
    commit_all(repo)
    (repo / "sub" / "in.txt").write_text("two\n")
    (repo / "out.txt").write_text("two\n")
    run_git(repo, "add", "out.txt")

    found = git.changes(repo / "sub")
    assert found is not None and (found.toplevel, found.folder, found.staged_outside) == (str(repo), "", 1)
    assert state(repo / "sub") == {"in.txt": ("modified", False, True)}
    git.stage(repo / "sub", "", ["in.txt"], True)
    assert run_git(repo, "diff", "--cached", "--name-only").split() == ["out.txt", "sub/in.txt"]


def test_commit_runs_the_hooks_and_answers_what_git_said(own_config, repo, tmp_path):
    (repo / "a.txt").write_text("one\n")
    found = git.changes(repo)
    assert found is not None and found.author == "Test Person <test@example.com>"
    nothing = git.commit(repo, "", "first")
    assert nothing.commit is None and nothing.output != ""  # nothing is staged, and git says so

    git.stage(repo, "", ["a.txt"], True)
    hook_ran = tmp_path / "hook-ran"
    write_hook(repo, "pre-commit", f"touch '{hook_ran}'\necho 'the hook says no'\nexit 1")
    refused = git.commit(repo, "", "first")
    assert refused.commit is None and "the hook says no" in refused.output
    assert hook_ran.exists()
    after = git.changes(repo)
    assert after is not None and after.commit is None  # no commit was made

    # A hook that calls git with a pattern: git must reach it as the user set it up.
    write_hook(repo, "pre-commit", "git diff --cached --name-only -- '*.txt' > .git/seen-by-the-hook")
    made = git.commit(repo, "", "first\n\nWith a body.\n")
    assert made.commit is not None and made.commit == run_git(repo, "rev-parse", "--short", "HEAD").strip()
    assert run_git(repo, "log", "-1", "--format=%an <%ae>").strip() == "Test Person <test@example.com>"
    assert run_git(repo, "log", "-1", "--format=%B").strip() == "first\n\nWith a body."
    assert (repo / ".git" / "seen-by-the-hook").read_text().split() == ["a.txt"]
    assert state(repo) == {}


def test_staged_reads_what_the_next_commit_takes(repo):
    assert git.staged(repo) == [] and git.subjects(repo) == []  # no commit yet, nothing staged
    for name in ("edited.txt", "gone.txt", "old name.txt", "left.txt"):
        (repo / name).write_text(f"{name} one\n")
    commit_all(repo, "First commit")
    (repo / "note.txt").write_text("x\n")
    commit_all(repo, "Second: with a colon")

    (repo / "edited.txt").write_text("edited.txt two\n")
    (repo / "gone.txt").unlink()
    (repo / "old name.txt").rename(repo / "new name.txt")
    (repo / "added.bin").write_bytes(b"\x00" * (git.STAGED_BYTES + 1))
    (repo / "left.txt").write_text("not staged\n")
    run_git(repo, "add", "edited.txt", "gone.txt", "old name.txt", "new name.txt", "added.bin")
    (repo / "edited.txt").write_text("edited.txt three, after it was staged\n")

    found = {entry.path: entry for entry in git.staged(repo)}
    assert set(found) == {"edited.txt", "gone.txt", "new name.txt", "added.bin"}  # left.txt is not staged
    edited = found["edited.txt"]
    assert (edited.status, edited.old, edited.new) == ("modified", b"edited.txt one\n", b"edited.txt two\n")
    assert (found["gone.txt"].status, found["gone.txt"].old, found["gone.txt"].new) == (
        "deleted",
        b"gone.txt one\n",
        None,
    )
    moved = found["new name.txt"]
    assert (moved.status, moved.old_path, moved.old, moved.new) == (
        "renamed",
        "old name.txt",
        moved.new,
        moved.new,
    )
    big = found["added.bin"]
    assert (big.status, big.old, big.new) == ("added", None, None)
    assert big.unread == f"{git.STAGED_BYTES + 1:,} bytes: too large to read"
    assert git.subjects(repo) == ["Second: with a colon", "First commit"]
    assert git.subjects(repo, count=1) == ["Second: with a colon"]


def test_staged_does_not_read_outside_the_served_folder_or_past_its_limit(repo, monkeypatch):
    (repo / "sub").mkdir()
    for name in ("sub/a.txt", "sub/b.txt", "out.txt"):
        (repo / name).write_text("secret\n" if name == "out.txt" else "one\n")
    run_git(repo, "add", "-A")  # before the first commit: everything is added

    found = {entry.path: entry for entry in git.staged(repo / "sub")}
    assert set(found) == {"sub/a.txt", "sub/b.txt", "out.txt"}
    assert (found["out.txt"].new, found["out.txt"].unread) == (None, "outside the folder Quire serves")
    assert (found["sub/a.txt"].status, found["sub/a.txt"].old, found["sub/a.txt"].new) == (
        "added",
        None,
        b"one\n",
    )

    monkeypatch.setattr(git, "STAGED_FILES", 1)
    limited = git.staged(repo)
    assert [entry.unread for entry in limited] == [
        None,
        "the commit has many files",
        "the commit has many files",
    ]
    assert [entry.path for entry in limited] == [
        "out.txt",
        "sub/a.txt",
        "sub/b.txt",
    ]  # every file is still named


def test_staged_runs_no_filter(repo, tmp_path):
    (repo / "a.txt").write_text("one\n")
    commit_all(repo)
    (repo / "a.txt").write_text("two\n")
    run_git(repo, "add", "a.txt")
    filter_ran = tmp_path / "filter-ran"
    append_config(repo, f'[filter "mine"]\n\tclean = {marker_script(tmp_path, filter_ran)}\n')
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("* filter=mine\n")
    (repo / "a.txt").write_text("three\n")  # its stat changed: plain `git status` would run the filter

    assert [(entry.old, entry.new) for entry in git.staged(repo)] == [(b"one\n", b"two\n")]
    assert git.subjects(repo) == ["commit"]
    assert not filter_ran.exists()
