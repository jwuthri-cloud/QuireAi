"""Git, for the served folder: which files changed, the committed text of a notebook, and the one change
Quire makes to a repository, the clean filter that keeps outputs out of commits.

The served folder may be a repository from someone else, and a repository's own config can make git run
programs: a fsmonitor hook, hooks, filter drivers, external diff and textconv drivers, a pager, the
transport of a lazy fetch. Every call goes through `_run`, which closes each of these (see SAFE_CONFIG,
`_environment` and `_filter_overrides`). Quire runs no `diff`, `log` or `show`, the commands that use
external diff and textconv drivers: it reads blobs with `cat-file` and trees with `ls-tree`, which apply
neither. It runs no command that runs hooks (commit, checkout, merge, push...).

Git missing, or the folder not in a repository: `repository` is None, and the page shows no Git parts.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .files import inside

TIMEOUT_S = 10.0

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

Change = Literal["modified", "added", "deleted", "renamed", "untracked", "conflicted"]


class GitError(Exception):
    """Git ran and failed, or took too long. The message says why, for the user."""


class RefError(ValueError):
    """A ref from the page that is not a valid name, or names no commit."""


class FileStatus(BaseModel):
    path: str  # relative to the served folder; an untracked folder ends with "/" and covers all it holds
    status: Change
    old_path: str | None = None  # where a renamed file was, when that is inside the served folder


class Status(BaseModel):
    """GET /api/git/status: the branch, and every changed or untracked file under a folder."""

    repo: Literal[True] = True
    branch: str | None  # None when HEAD is detached
    commit: str | None  # the commit HEAD names; None before the first commit
    files: list[FileStatus]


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
    prefix: str  # the served folder inside the repository: "" or "a/b/"


def strip_command() -> str:
    """The clean command: the interpreter that runs Quire, by absolute path, so that it also works when
    `quire` is not on the PATH of whoever runs git. Git hands it to the shell, hence the quoting."""
    return f"{shlex.quote(sys.executable)} -m quire strip"


def _environment(overrides: list[tuple[str, str]]) -> dict[str, str]:
    """The environment of a git call. GIT_* from Quire's own environment is dropped (GIT_DIR or
    GIT_WORK_TREE would point git at another repository), and the config of `overrides` is given the
    way that has no parsing (unlike `-c key=value`, a key may hold "=" here)."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"  # `status` does not write the index: no lock, no index hook
    env["GIT_TERMINAL_PROMPT"] = "0"  # never wait for a password
    env["GIT_NO_LAZY_FETCH"] = "1"  # never fetch a missing object (see protocol.allow above)
    env["GIT_CONFIG_COUNT"] = str(len(overrides))
    for index, (key, value) in enumerate(overrides):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def _run(
    root: Path, args: list[str], *, config: list[tuple[str, str]] | None = None, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """Runs git in `root` with an argument list (no shell), the safe config and a time limit."""
    git = shutil.which("git")
    if git is None:
        raise GitError("git is not installed")
    # --no-pager: a pager is a program. --literal-pathspecs: a path is a path, never a glob or :(magic).
    command = [git, "--no-pager", "--literal-pathspecs", *args]
    try:
        done = subprocess.run(
            command,
            cwd=root,
            env=_environment([*SAFE_CONFIG, *(config or [])]),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise GitError(f"git {args[0]} took longer than {TIMEOUT_S:.0f} s") from error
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


def parse_status(data: bytes, prefix: str) -> tuple[str | None, str | None, list[FileStatus]]:
    """(branch, commit, files) from `git status --porcelain=v2 -z --branch`.

    With -z git quotes no path: spaces, quotes and non-ASCII come as they are. Paths are relative to
    the repository; `prefix` (the served folder in it) is cut off, and paths outside it are left out.
    """
    branch: str | None = None
    commit: str | None = None
    files: list[FileStatus] = []

    def local(path: str) -> str | None:
        return path[len(prefix) :] if path.startswith(prefix) and path != prefix else None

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
                files.append(FileStatus(path=path, status=_change(line)))
        elif line.startswith("2 "):
            parts = line.split(" ", 9)
            old = fields[index]  # with -z the old path is the next field
            index += 1
            path = local(parts[9])
            if path is not None:
                status: Change = "renamed" if parts[8].startswith("R") else "added"  # C: a copy
                files.append(FileStatus(path=path, status=status, old_path=local(old)))
        elif line.startswith("u "):
            path = local(line.split(" ", 10)[10])
            if path is not None:
                files.append(FileStatus(path=path, status="conflicted"))
        elif line.startswith("? "):
            path = local(line[2:])
            if path is not None:
                files.append(FileStatus(path=path, status="untracked"))
    return branch, commit, files


def status(root: Path, folder: str = "") -> Status | None:
    """The branch, and the changed and untracked files under `folder` (relative to `root`, checked with
    `inside`). None when `root` is not in a repository. Ignored files are left out; an untracked folder
    is one entry, as git lists it."""
    target = inside(root, folder)
    repo = repository(root)
    if repo is None:
        return None
    spec = target.relative_to(root).as_posix()
    done = _run(
        root,
        [
            "status",
            "--porcelain=v2",
            "-z",
            "--branch",
            "--no-ahead-behind",
            "--untracked-files=normal",
            "--ignore-submodules=all",
            "--",
            spec,
        ],
        config=_filter_overrides(root),
    )
    branch, commit, files = parse_status(done.stdout, repo.prefix)
    return Status(branch=branch, commit=commit, files=files)


def check_ref(ref: str) -> str:
    if REF.fullmatch(ref) is None:
        raise RefError(f"not a commit name: {ref!r}")
    return ref


def show(root: Path, relative: str, ref: str = "HEAD") -> bytes | None:
    """The committed bytes of the file `relative` (checked with `inside`) at `ref`, or None when the file
    is not in that commit, or when `ref` is HEAD and there is no commit yet. Raises RefError for a ref
    that is not valid or names no commit, and GitError when `root` is not in a repository."""
    path = inside(root, relative)
    check_ref(ref)
    if repository(root) is None:
        raise GitError(f"{root} is not in a Git repository")
    resolved = _run(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
    if resolved.returncode != 0:
        if ref == "HEAD":
            return None
        raise RefError(f"no commit named {ref!r}")
    commit = resolved.stdout.decode().strip()
    # ls-tree takes paths relative to the current folder, which is `root`.
    listed = _run(root, ["ls-tree", "-z", commit, "--", path.relative_to(root).as_posix()]).stdout
    entry = listed.split(b"\0", 1)[0]
    if not entry:
        return None
    mode_type_hash, _name = entry.split(b"\t", 1)
    _mode, kind, blob = mode_type_hash.decode().split(" ")
    if kind != "blob":
        return None  # a folder or a submodule
    return _run(root, ["cat-file", "blob", blob]).stdout


def strips_outputs(root: Path, relative: str) -> bool:
    """Quire's clean filter is on and applies to the file `relative`: its commits have no outputs."""
    path = inside(root, relative)
    if not filter_state(root).on:
        return False
    done = _run(root, ["check-attr", "-z", "filter", "--", path.relative_to(root).as_posix()])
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
    """Turns Quire's clean filter on or off in the repository of `root`. This is the only write Quire
    makes to a repository, and only on the user's click.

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
