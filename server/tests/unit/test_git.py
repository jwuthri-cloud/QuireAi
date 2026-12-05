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
    branch, commit, files = git.parse_status("\0".join(records).encode(), "top/")
    assert (branch, commit) == (None, None)
    assert [(entry.path, entry.status, entry.old_path) for entry in files] == [
        ("a b.ipynb", "modified", None),
        ("new.ipynb", "renamed", "old.ipynb"),
        ("in.ipynb", "renamed", None),  # it came from outside the served folder
        ("both.ipynb", "conflicted", None),
        ("new dir/", "untracked", None),
    ]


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
