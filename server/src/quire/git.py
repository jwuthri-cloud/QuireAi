"""Git, for the served folder: which files changed, the committed text of a notebook, the clean filter
that keeps outputs out of commits, and the things the user does from the Git tab: stage, commit, and
have an agent write the commit message (`staged` reads what that message is about).

The served folder may be a repository from someone else, and a repository's own config can make git run
programs: a fsmonitor hook, hooks, filter drivers, external diff and textconv drivers, a pager, the
transport of a lazy fetch. Every call goes through `_run`, which closes each of these (see SAFE_CONFIG,
`_environment` and `_filter_overrides`). Quire runs no `diff`, `log` or `show`, the commands that use
external diff and textconv drivers: it reads blobs with `cat-file` and trees with `ls-tree`, which apply
neither.

Two calls are the user's own git, and run only on a click in the Git tab. `stage` runs `add`, which
runs the clean filter of each file it stages: what goes into the commit must be what the repository's
own setup makes of the file (Git LFS, Quire's own filter). `commit` runs the repository's hooks, with
the config of the repository and of the user as they are: a pre-commit check (a secret scanner, a
linter) must not be skipped because the commit came from Quire. Nothing else runs hooks: Quire has no
checkout, merge, pull or push.

The served folder need not be the repository: it may lie inside one, or hold several. `place` finds the
repository that holds a path, and names files both ways. Git missing, or no repository there:
`repository` and `place` are None, and the page shows no Git parts.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .files import PathError, inside, normal

TIMEOUT_S = 10.0
# `add` reads each file it stages and runs its clean filter; `commit` runs the repository's hooks.
STAGE_TIMEOUT_S = 60.0
COMMIT_TIMEOUT_S = 300.0

# The clean filter that `quire strip` provides, and the line that applies it to every notebook.
FILTER = "quire-strip"
FILTER_KEY = f"filter.{FILTER}.clean"
ATTRIBUTES_LINE = f"*.ipynb filter={FILTER}"

# A commit as the page may name it: HEAD, a branch or tag, a hash, with ~ and ^ steps. Never an option
# (no leading "-"), never a range (".."), never a path (":").
REF = re.compile(r"(?!-)(?!.*\.\.)[A-Za-z0-9_./@{}~^-]{1,200}")

# Config given on every call. It has the precedence of `git -c`, above the repository's own config.
SAFE_CONFIG: tuple[tuple[str, str], ...] = (
    # A fsmonitor hook is a program that `status` runs. false also stops the built-in daemon.
    ("core.fsmonitor", "false"),
    # Hooks are programs. `status` may write the index, which runs the post-index-change hook.
    ("core.hooksPath", os.devnull),
    # No transport at all: in a partial clone, reading a missing object fetches it, which runs ssh or a
    # remote helper (`core.sshCommand`, `remote.*.uploadpack`).
    ("protocol.allow", "never"),
    # Submodules are other repositories with their own config: never step into them.
    ("submodule.recurse", "false"),
)

# `status` as every caller asks for it: one record per changed file, an untracked folder as one entry.
STATUS = (
    "status",
    "--porcelain=v2",
    "-z",
    "--branch",
    "--no-ahead-behind",
    "--untracked-files=normal",
    "--ignore-submodules=all",
)

# What `staged` reads for the agent that writes a commit message: the content of the first files, and
# of no blob larger than this.
STAGED_FILES = 40
STAGED_BYTES = 400_000
SUBMODULE = "160000"  # the mode of a submodule: its "blob" is a commit of another repository

# `git var GIT_AUTHOR_IDENT`: "Name <email> 1700000000 +0100".
IDENT = re.compile(r"(?P<who>.+ <.*>) \d+ [+-]\d{4}")

Change = Literal["modified", "added", "deleted", "renamed", "untracked", "conflicted"]
# How the index differs from HEAD, by the letter `status` gives it. Any other letter: modified.
STAGED_AS: dict[str, Change] = {"A": "added", "C": "added", "D": "deleted", "R": "renamed"}


class GitError(Exception):
    """Git ran and failed, or took too long. The message says why, for the user."""


class RefError(ValueError):
    """A ref from the page that is not a valid name, or names no commit."""


class FileStatus(BaseModel):
    path: str  # relative to the served folder; an untracked folder ends with "/" and covers all it holds
    status: Change
    old_path: str | None = None  # where a renamed file was, when that is inside the served folder
    staged: bool  # it has a change in the index: the next commit takes that change
    unstaged: bool  # it has a change that is not in the index: an edit since it was staged, or never staged


class Status(BaseModel):
    """GET /api/git/status: the branch, and every changed or untracked file under a folder."""

    repo: Literal[True] = True
    branch: str | None  # None when HEAD is detached
    commit: str | None  # the commit HEAD names; None before the first commit
    files: list[FileStatus]


class Changes(BaseModel):
    """GET /api/git/changes: the repository that holds a path, and what a commit there would take."""

    repo: Literal[True] = True
    toplevel: str  # the repository's folder
    folder: str  # that folder as the page names it, when it is inside the served folder: "" or "a/b/"
    branch: str | None  # None when HEAD is detached
    commit: str | None  # the commit HEAD names; None before the first commit
    author: str | None  # "Name <email>", as git would sign a commit made now; None when it has neither
    files: list[FileStatus]  # every changed or untracked file of the repository that the page can name
    staged_outside: int  # staged files outside the served folder: a commit takes them too
    writer: str | None = (
        None  # the agent that can write the commit message ("Claude"); None: none is connected
    )


class Committed(BaseModel):
    """POST /api/git/commit: the new commit, or why git made none (a hook said no, nothing is staged)."""

    repo: Literal[True] = True
    commit: str | None  # the short hash of the new commit; None when git made none
    output: str  # what git and the hooks printed


class FilterState(BaseModel):
    """GET and PUT /api/git/filter: whether outputs are kept out of Git, and what turning it on writes."""

    repo: Literal[True] = True
    on: bool
    clean: str | None  # the clean command in the repository's local config now, if any
    attributes: bool  # the line is in the attributes file now
    command: str  # the clean command that turning it on sets
    config_key: str = FILTER_KEY
    config_path: str  # the repository's local config file, where the command goes
    attributes_path: str
    attributes_line: str = ATTRIBUTES_LINE
    toplevel: str  # the repository: the filter applies to all its notebooks, also outside the served folder


@dataclass(frozen=True)
class Repository:
    toplevel: Path
    prefix: str  # the folder git ran in, inside the repository: "" or "a/b/"


@dataclass(frozen=True)
class Place:
    """A repository, and how the page and git name its files: the page from the served folder, git from
    the repository's top. The repository lies inside the served folder (`lead` is its folder there), or
    the served folder inside the repository (`cut` is its folder there). At least one of the two is ""."""

    toplevel: Path
    lead: str
    cut: str

    def page(self, path: str) -> str | None:
        """A path of the repository as the page names it; None when it is outside the served folder."""
        if not path.startswith(self.cut) or path == self.cut:
            return None
        return self.lead + path[len(self.cut) :]

    def git(self, path: str) -> str:
        """A file as the page names it (checked with `inside` by the caller), as git names it."""
        if path == "" or not path.startswith(self.lead) or path == self.lead:
            raise PathError(f"not a file of the repository {self.toplevel}: {path!r}")
        return self.cut + path[len(self.lead) :]


@dataclass(frozen=True)
class StagedChange:
    """A file of the next commit: what it is in HEAD, and what it is in the index."""

    path: str  # as git names it, from the repository's top
    status: Change
    old_path: str | None  # where a renamed file was
    old: bytes | None  # its content in HEAD; None when it is not there, or was not read
    new: bytes | None  # its content in the index; None when it is deleted, or was not read
    unread: str | None  # why its content was not read


@dataclass(frozen=True)
class Parsed:
    """What `parse_status` reads."""

    branch: str | None
    commit: str | None
    files: list[FileStatus]
    staged_outside: int  # staged files that the page cannot name


def strip_command() -> str:
    """The clean command: the interpreter that runs Quire, by absolute path, so that it also works when
    `quire` is not on the PATH of whoever runs git. Git hands it to the shell, hence the quoting."""
    return f"{shlex.quote(sys.executable)} -m quire strip"


def _environment(overrides: list[tuple[str, str]] | None) -> dict[str, str]:
    """The environment of a git call. GIT_* from Quire's own environment is dropped (GIT_DIR or
    GIT_WORK_TREE would point git at another repository), and the config of `overrides` is given the
    way that has no parsing (unlike `-c key=value`, a key may hold "=" here).

    `overrides` None is the user's own git (see `commit`): no config is given, so the repository's and
    the user's hold in full. Git hands its environment on to the hooks it starts, and a hook that calls
    git must find git as the user set it up."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"  # never wait for a password
    if overrides is None:
        return env
    env["GIT_OPTIONAL_LOCKS"] = "0"  # `status` does not write the index: no lock, no index hook
    env["GIT_NO_LAZY_FETCH"] = "1"  # never fetch a missing object (see protocol.allow above)
    env["GIT_CONFIG_COUNT"] = str(len(overrides))
    for index, (key, value) in enumerate(overrides):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def _run(
    root: Path,
    args: list[str],
    *,
    config: list[tuple[str, str]] | None = None,
    check: bool = True,
    timeout: float = TIMEOUT_S,
    stdin: bytes | None = None,
    own: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    """Runs git in `root` with an argument list (no shell) and a time limit. With the safe config,
    unless `own`: that is the user's own git, with no config from Quire (see `_environment`)."""
    git = shutil.which("git")
    if git is None:
        raise GitError("git is not installed")
    # --no-pager: a pager is a program. --literal-pathspecs: a path is a path, never a glob or :(magic).
    # Git hands --literal-pathspecs on to the hooks it starts, where a pattern must stay a pattern: an
    # `own` call has none, and takes no path from the page.
    command = [git, "--no-pager", *([] if own else ["--literal-pathspecs"]), *args]
    try:
        done = subprocess.run(
            command,
            cwd=root,
            env=_environment(None if own else [*SAFE_CONFIG, *(config or [])]),
            input=b"" if stdin is None else stdin,  # never the server's own input
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise GitError(f"git {args[0]} took longer than {timeout:.0f} s") from error
    if check and done.returncode != 0:
        reason = done.stderr.decode("utf-8", "replace").strip() or f"exit code {done.returncode}"
        raise GitError(f"git {args[0]} failed: {reason}")
    return done


def repository(root: Path) -> Repository | None:
    """The repository that holds `root`, or None: git missing, not in a repository, or git refuses it
    (for example a repository that another user owns)."""
    if shutil.which("git") is None:
        return None
    done = _run(root, ["rev-parse", "--is-inside-work-tree", "--show-toplevel", "--show-prefix"], check=False)
    if done.returncode != 0:
        return None
    lines = done.stdout.decode("utf-8", "replace").split("\n")
    if len(lines) < 3 or lines[0] != "true":
        return None  # inside .git, or a bare repository
    return Repository(toplevel=Path(lines[1]), prefix=lines[2])


def place(root: Path, relative: str = "") -> Place | None:
    """The repository that holds the path `relative` from the page (checked with `inside`). Git looks
    for it from the nearest folder that exists at or above that path, so a file that is gone still has
    its repository. None: no repository there."""
    home = inside(root, relative)
    while not home.is_dir():
        home = home.parent  # `root` is a folder, and `home` is inside it: this ends there at the latest
    repo = repository(home)
    if repo is None:
        return None
    here = home.relative_to(root).as_posix()
    here = "" if here == "." else f"{here}/"
    if here.endswith(repo.prefix):
        return Place(repo.toplevel, here[: len(here) - len(repo.prefix)], "")
    if repo.prefix.endswith(here):
        return Place(repo.toplevel, "", repo.prefix[: len(repo.prefix) - len(here)])
    return None  # a symbolic link on the way: git and the page name this folder in two ways


def _filter_drivers(root: Path) -> dict[str, set[str]]:
    """The filter drivers in the config git reads here (the repository's, the user's, the system's): the
    variables that each one sets, by name. Reading config runs nothing."""
    done = _run(root, ["config", "-z", "--get-regexp", r"^filter\."], check=False)
    if done.returncode == 1:
        return {}  # none
    if done.returncode != 0:
        raise GitError(f"git config failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    drivers: dict[str, set[str]] = {}
    for entry in done.stdout.decode("utf-8", "replace").split("\0"):
        key = entry.split("\n", 1)[0]  # filter.<name>.<variable>; the name may hold dots
        if key.count(".") >= 2:
            name, variable = key[len("filter.") :].rsplit(".", 1)
            drivers.setdefault(name, set()).add(variable.lower())
    return drivers


def _filter_overrides(root: Path) -> list[tuple[str, str]]:
    """Config that turns off every filter driver, for a call that reads the working tree.

    A filter is a program that git runs on a file's content (`status` runs the clean filter on a file
    whose stat changed), and a repository may name any program there. Each driver gets empty commands
    (an empty `process` also makes git skip `clean`), and `required=false` so that git does not stop on
    a filter that has none. Quire's own filter gets Quire's own command instead, whatever the config
    says, unless the config also sets a `process` for it: that cannot be unset from here, so the driver
    is turned off like any other.
    """
    overrides: list[tuple[str, str]] = []
    for name, variables in _filter_drivers(root).items():
        own = name == FILTER and "process" not in variables
        overrides += [
            (f"filter.{name}.clean", strip_command() if own else ""),
            (f"filter.{name}.smudge", ""),
            *([] if own else [(f"filter.{name}.process", "")]),
            (f"filter.{name}.required", "false"),
        ]
    return overrides


def _change(line: str) -> Change:
    xy = line.split(" ", 2)[1]  # index and working tree; "." is unchanged
    if "D" in xy:
        return "deleted"
    return "added" if xy[0] == "A" else "modified"


def parse_status(data: bytes, local: Callable[[str], str | None]) -> Parsed:
    """Reads `git status --porcelain=v2 -z --branch`.

    With -z git quotes no path: spaces, quotes and non-ASCII come as they are. Paths are relative to
    the repository; `local` gives each one the name the page has for it, or None for a file the page
    cannot name (outside the served folder). Those are left out, and counted when they are staged.
    """
    branch: str | None = None
    commit: str | None = None
    files: list[FileStatus] = []
    outside = 0

    def flags(line: str) -> dict[str, bool]:
        xy = line.split(" ", 2)[1]  # index and working tree; "." is unchanged
        return {"staged": xy[0] != ".", "unstaged": xy[1] != "."}

    fields = data.decode("utf-8", "replace").split("\0")
    index = 0
    while index < len(fields):
        line = fields[index]
        index += 1
        if line.startswith("# branch.head "):
            head = line.removeprefix("# branch.head ")
            branch = None if head == "(detached)" else head
        elif line.startswith("# branch.oid "):
            oid = line.removeprefix("# branch.oid ")
            commit = None if oid == "(initial)" else oid
        elif line.startswith("1 "):
            path = local(line.split(" ", 8)[8])
            if path is not None:
                files.append(FileStatus(path=path, status=_change(line), **flags(line)))
            elif flags(line)["staged"]:
                outside += 1
        elif line.startswith("2 "):
            parts = line.split(" ", 9)
            old = fields[index]  # with -z the old path is the next field
            index += 1
            path = local(parts[9])
            if path is not None:
                status: Change = "renamed" if parts[8].startswith("R") else "added"  # C: a copy
                files.append(FileStatus(path=path, status=status, old_path=local(old), **flags(line)))
            elif flags(line)["staged"]:
                outside += 1
        elif line.startswith("u "):
            path = local(line.split(" ", 10)[10])
            if path is not None:
                files.append(FileStatus(path=path, status="conflicted", staged=False, unstaged=True))
        elif line.startswith("? "):
            path = local(line[2:])
            if path is not None:
                files.append(FileStatus(path=path, status="untracked", staged=False, unstaged=True))
    return Parsed(branch, commit, files, outside)


def status(root: Path, folder: str = "") -> Status | None:
    """The branch, and the changed and untracked files under `folder` (relative to `root`, checked with
    `inside`). None when `root` is not in a repository. Ignored files are left out; an untracked folder
    is one entry, as git lists it."""
    target = inside(root, folder)
    repo = repository(root)
    if repo is None:
        return None
    spec = target.relative_to(root).as_posix()
    done = _run(root, [*STATUS, "--", spec], config=_filter_overrides(root))
    read = parse_status(done.stdout, Place(repo.toplevel, "", repo.prefix).page)
    return Status(branch=read.branch, commit=read.commit, files=read.files)


def _within(root: Path, relative: str) -> Place:
    where = place(root, relative)
    if where is None:
        raise GitError(f"{relative or root} is not in a Git repository")
    return where


def _author(top: Path) -> str | None:
    """Who git would name on a commit made in `top` now, as "Name <email>". None when git has no name
    or email and will not guess one."""
    done = _run(top, ["var", "GIT_AUTHOR_IDENT"], check=False)
    found = IDENT.fullmatch(done.stdout.decode("utf-8", "replace").strip())
    return found["who"] if done.returncode == 0 and found is not None else None


def changes(root: Path, relative: str = "") -> Changes | None:
    """The repository that holds the path `relative` (checked with `inside`): its branch, who a commit
    would be signed as, and every changed or untracked file in it, each staged, not staged or both.
    None when there is no repository there."""
    where = place(root, relative)
    if where is None:
        return None
    done = _run(where.toplevel, [*STATUS], config=_filter_overrides(where.toplevel))
    read = parse_status(done.stdout, where.page)
    return Changes(
        toplevel=str(where.toplevel),
        folder=where.lead,
        branch=read.branch,
        commit=read.commit,
        author=_author(where.toplevel),
        files=read.files,
        staged_outside=read.staged_outside,
    )


def stage(root: Path, relative: str, paths: list[str], on: bool) -> None:
    """Puts the files `paths` into the next commit of the repository that holds `relative`, or takes
    them out of it again. Each path is one the page has (checked with `inside`); a folder stands for
    all it holds. The files in the folder are not touched, only the index.

    On: `git add`, which runs the clean filter of each file, as it does in a terminal (see the top of
    this file). Off: `git reset`, which also works before the first commit. Neither runs a hook.
    """
    where = _within(root, relative)
    specs: list[str] = []
    for path in paths:
        inside(root, path)
        specs.append(where.git(normal(path)))
    command = ["add", "--", *specs] if on else ["reset", "-q", "--", *specs]
    _run(where.toplevel, command, timeout=STAGE_TIMEOUT_S)


def commit(root: Path, relative: str, message: str) -> Committed:
    """Commits what is staged in the repository that holds `relative`, with `message`. This is the
    user's own `git commit`: the repository's hooks run, and its config and the user's hold as they
    are (see the top of this file). Git may say no, with a reason: that is an answer, not an error."""
    where = _within(root, relative)
    done = _run(
        where.toplevel,
        ["commit", "--file=-"],
        check=False,
        timeout=COMMIT_TIMEOUT_S,
        stdin=message.encode("utf-8"),
        own=True,
    )
    printed = [part.decode("utf-8", "replace").strip() for part in (done.stdout, done.stderr)]
    output = "\n".join(part for part in printed if part)
    if done.returncode != 0:
        return Committed(commit=None, output=output or f"git commit failed: exit code {done.returncode}")
    head = _run(where.toplevel, ["rev-parse", "--short", "HEAD"]).stdout.decode().strip()
    return Committed(commit=head, output=output)


def check_ref(ref: str) -> str:
    if REF.fullmatch(ref) is None:
        raise RefError(f"not a commit name: {ref!r}")
    return ref


def show(root: Path, relative: str, ref: str = "HEAD") -> bytes | None:
    """The committed bytes of the file `relative` (checked with `inside`) at `ref`, or None when the file
    is not in that commit, or when `ref` is HEAD and there is no commit yet. Raises RefError for a ref
    that is not valid or names no commit, and GitError when the file is not in a repository."""
    inside(root, relative)
    check_ref(ref)
    where = _within(root, relative)
    top = where.toplevel
    resolved = _run(top, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
    if resolved.returncode != 0:
        if ref == "HEAD":
            return None
        raise RefError(f"no commit named {ref!r}")
    commit = resolved.stdout.decode().strip()
    # ls-tree takes paths relative to the current folder, which is the repository's top.
    listed = _run(top, ["ls-tree", "-z", commit, "--", where.git(normal(relative))]).stdout
    entry = listed.split(b"\0", 1)[0]
    if not entry:
        return None
    mode_type_hash, _name = entry.split(b"\t", 1)
    _mode, kind, blob = mode_type_hash.decode().split(" ")
    if kind != "blob":
        return None  # a folder or a submodule
    return _run(top, ["cat-file", "blob", blob]).stdout


def strips_outputs(root: Path, relative: str) -> bool:
    """Quire's clean filter is on in the repository that holds the file `relative`, and applies to it:
    its commits have no outputs."""
    where = place(root, relative)
    if where is None or not filter_state(where.toplevel).on:
        return False
    done = _run(where.toplevel, ["check-attr", "-z", "filter", "--", where.git(normal(relative))])
    fields = done.stdout.split(b"\0")  # path, attribute, value
    return len(fields) >= 3 and fields[2].decode("utf-8", "replace") == FILTER


def _git_path(root: Path, name: str) -> Path:
    """A file of the repository's own folder, as git places it: "config" is .git/config and
    "info/attributes" (never committed) is .git/info/attributes; for a worktree, the common ones."""
    done = _run(root, ["rev-parse", "--git-path", name])
    return (root / done.stdout.decode("utf-8", "replace").strip()).resolve()


def _has_line(path: Path) -> bool:
    if not path.is_file():
        return False
    return ATTRIBUTES_LINE in (line.strip() for line in path.read_text("utf-8").splitlines())


def filter_state(root: Path) -> FilterState:
    """Whether Quire's clean filter is on in the repository of `root`. Raises GitError outside one."""
    repo = repository(root)
    if repo is None:
        raise GitError(f"{root} is not in a Git repository")
    done = _run(root, ["config", "--local", "--get", FILTER_KEY], check=False)
    if done.returncode not in (0, 1):  # 1: not set
        raise GitError(f"git config failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    clean = done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else None
    attributes = _git_path(root, "info/attributes")
    present = _has_line(attributes)
    command = strip_command()
    return FilterState(
        on=clean == command and present,
        clean=clean,
        attributes=present,
        command=command,
        config_path=str(_git_path(root, "config")),
        attributes_path=str(attributes),
        toplevel=str(repo.toplevel),
    )


def _write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.quire.tmp")
    temp.write_text(text, "utf-8")
    os.replace(temp, path)


def set_filter(root: Path, on: bool) -> FilterState:
    """Turns Quire's clean filter on or off in the repository of `root`, and only on the user's click.

    On: `git config --local filter.quire-strip.clean <command>`, and ATTRIBUTES_LINE added to
    .git/info/attributes. Off: `git config --local --remove-section filter.quire-strip`, and that line
    taken out. Neither touches a tracked file or the index.
    """
    state = filter_state(root)
    attributes = Path(state.attributes_path)
    if on:
        if state.clean != state.command:
            _run(root, ["config", "--local", FILTER_KEY, state.command])
        if not state.attributes:
            attributes.parent.mkdir(parents=True, exist_ok=True)
            text = attributes.read_text("utf-8") if attributes.is_file() else ""
            if text and not text.endswith("\n"):
                text += "\n"
            _write_atomic(attributes, f"{text}{ATTRIBUTES_LINE}\n")
    else:
        if state.clean is not None:
            _run(root, ["config", "--local", "--remove-section", f"filter.{FILTER}"])
        if state.attributes:
            lines = attributes.read_text("utf-8").splitlines(keepends=True)
            _write_atomic(attributes, "".join(line for line in lines if line.strip() != ATTRIBUTES_LINE))
    return filter_state(root)


def _blob(top: Path, blob: str) -> tuple[bytes | None, str | None]:
    """(content, why it was not read) of a blob. An all-zero name is no blob: the file is not there."""
    if set(blob) == {"0"}:
        return None, None
    size = int(_run(top, ["cat-file", "-s", blob]).stdout.decode().strip())
    if size > STAGED_BYTES:
        return None, f"{size:,} bytes: too large to read"
    return _run(top, ["cat-file", "blob", blob]).stdout, None


def staged(root: Path, relative: str = "") -> list[StagedChange]:
    """The files the next commit takes in the repository that holds `relative`, each with its content
    in HEAD and in the index. `cat-file` reads them: it runs no filter and no diff driver.

    Not read: a file outside the served folder (the page may not see it, so neither may what is written
    from it), a submodule, a large file, and the files after the first STAGED_FILES.
    """
    where = _within(root, relative)
    top = where.toplevel
    fields = _run(top, [*STATUS], config=_filter_overrides(top)).stdout.decode("utf-8", "replace").split("\0")
    found: list[StagedChange] = []
    index = 0
    while index < len(fields):
        line = fields[index]
        index += 1
        old_path: str | None = None
        if line.startswith("1 "):
            parts = line.split(" ", 8)
            path = parts[8]
        elif line.startswith("2 "):
            parts = line.split(" ", 9)
            path = parts[9]
            old_path = fields[index]  # with -z the old path is the next field
            index += 1
        else:
            continue
        change = parts[1][0]  # the index against HEAD; "." is unchanged
        if change == ".":
            continue
        status = STAGED_AS.get(change, "modified")
        old = new = None
        unread: str | None = None
        if where.page(path) is None:
            unread = "outside the folder Quire serves"
        elif SUBMODULE in (parts[3], parts[4]):
            unread = "a submodule"
        elif sum(1 for each in found if each.unread is None) >= STAGED_FILES:
            unread = "the commit has many files"
        else:
            old, unread = _blob(top, parts[6])
            if unread is None:
                new, unread = _blob(top, parts[7])
            if unread is not None:
                old = new = None
        found.append(StagedChange(path, status, old_path, old, new, unread))
    return found


def subjects(root: Path, relative: str = "", count: int = 8) -> list[str]:
    """The first lines of the last commits of the repository that holds `relative`, newest first:
    the style a new message should follow. None before the first commit."""
    where = _within(root, relative)
    # Each subject comes after a NUL, on a line of its own: the "commit <hash>" lines are not subjects.
    done = _run(where.toplevel, ["rev-list", f"--max-count={count}", "--format=%x00%s", "HEAD"], check=False)
    if done.returncode != 0:
        return []
    lines = done.stdout.decode("utf-8", "replace").splitlines()
    return [line[1:] for line in lines if line.startswith("\0") and len(line) > 1]
