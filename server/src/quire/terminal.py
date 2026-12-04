"""A shell for each open notebook, shown in the browser.

The shell runs on a pseudo-terminal in the notebook's folder. It belongs to the notebook, not to a browser
tab: it keeps running when the page reloads or the connection drops, and a page that connects again gets
the recent output first. It ends when the shell exits, when the user ends it, or with the server.

The socket that carries it has the same login and origin checks as the notebook's socket. Claude has no
tool for it: only the person at the browser types here.
"""

import asyncio
import contextlib
import fcntl
import os
import signal
import struct
import sys
import termios
from collections import deque
from collections.abc import Callable
from pathlib import Path

REPLAY_BYTES = 256 * 1024  # recent output kept for a page that connects again
READ_BYTES = 64 * 1024
END_SECONDS = 2.0  # a shell that ignores the hang-up signal is killed after this
CHILD = Path(__file__).with_name("shell_child.py")

Listener = Callable[[bytes | None], None]  # called with output, then once with None when the shell has ended


def _shell_environment() -> dict[str, str]:
    """The server's environment without the server's own virtual environment: the shell is the user's."""
    env = dict(os.environ)
    if sys.prefix != sys.base_prefix:
        own = str(Path(sys.prefix) / "bin")
        env["PATH"] = os.pathsep.join(part for part in env.get("PATH", "").split(os.pathsep) if part != own)
        env.pop("VIRTUAL_ENV", None)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    return env


class Terminal:
    """One login shell on a pseudo-terminal. All of it runs on the event loop: the terminal never blocks."""

    def __init__(self, process: asyncio.subprocess.Process, master: int) -> None:
        self._loop = asyncio.get_running_loop()
        self._process = process
        self._master = master
        self.ended = False
        self.exit_code: int | None = None
        self._open = True  # the server's end of the terminal is open
        self._recent: deque[bytes] = deque()
        self._recent_size = 0
        self._pending = bytearray()  # input the terminal has not taken yet
        self._listeners: set[Listener] = set()
        self._holds = 0  # pages that asked to pause the output until they have caught up
        self._loop.add_reader(self._master, self._on_output)
        self._watcher = self._loop.create_task(self._watch())

    @classmethod
    async def start(cls, folder: Path) -> "Terminal":
        master, slave = os.openpty()
        os.set_blocking(master, False)
        shell = os.environ.get("SHELL") or "/bin/sh"
        try:
            process = await asyncio.create_subprocess_exec(
                # -I: the child imports only the standard library, never a file from the notebook's folder
                *(sys.executable, "-I", str(CHILD), shell, "-l"),
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=folder,
                env=_shell_environment(),
                start_new_session=True,
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        return cls(process, master)

    # ---- pages ----
    def attach(self, listener: Listener) -> bytes:
        """Starts sending output to `listener`. Returns the recent output, to show first."""
        self._listeners.add(listener)
        return b"".join(self._recent)

    def detach(self, listener: Listener) -> None:
        self._listeners.discard(listener)

    def hold(self) -> None:
        """A page cannot keep up: stop reading, so the program that prints waits, as on a slow terminal."""
        self._holds += 1
        if self._holds == 1 and self._open:
            self._loop.remove_reader(self._master)

    def release(self) -> None:
        self._holds -= 1
        if self._holds == 0 and self._open:
            self._loop.add_reader(self._master, self._on_output)

    # ---- what the user does ----
    def write(self, data: bytes) -> None:
        if self._open:
            self._pending += data
            self._flush()

    def resize(self, columns: int, rows: int) -> None:
        if self._open:
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    async def end(self) -> None:
        """Ends the shell as closing a terminal window does: hang up, and kill what does not leave."""
        if self.ended:
            return
        self._signal(signal.SIGHUP)
        try:
            await asyncio.wait_for(asyncio.shield(self._watcher), END_SECONDS)
        except TimeoutError:
            self._signal(signal.SIGKILL)
            await self._watcher

    # ---- the terminal ----
    def _flush(self) -> None:
        while self._pending:
            try:
                written = os.write(self._master, self._pending)
            except BlockingIOError:  # the program is not reading: go on when the terminal has room
                self._loop.add_writer(self._master, self._flush)
                return
            except OSError:  # the shell is gone
                self._pending.clear()
                break
            del self._pending[:written]
        self._loop.remove_writer(self._master)

    def _on_output(self) -> bool:
        """Reads once. False when there is nothing to read now, or never again."""
        try:
            data = os.read(self._master, READ_BYTES)
        except BlockingIOError:
            return False
        except OSError:  # Linux reports the last program leaving the terminal as an I/O error
            data = b""
        if not data:
            self._close()
            self._signal(
                signal.SIGHUP
            )  # a shell that closed the terminal but lives on has nothing left to do
            return False
        self._recent.append(data)
        self._recent_size += len(data)
        while self._recent_size > REPLAY_BYTES and len(self._recent) > 1:
            self._recent_size -= len(self._recent.popleft())
        for listener in list(self._listeners):
            listener(data)
        return True

    def _close(self) -> None:
        if self._open:
            self._open = False
            self._loop.remove_reader(self._master)
            self._loop.remove_writer(self._master)
            os.close(self._master)

    async def _watch(self) -> None:
        """Waits for the shell to end, shows what it printed last, then tells the pages."""
        code = await self._process.wait()
        while self._open and self._on_output():
            pass
        self._close()  # also when a program started from the shell still holds the terminal
        self.ended, self.exit_code = True, code
        for listener in list(self._listeners):
            listener(None)

    def _signal(self, number: int) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):  # it has just ended by itself
            os.killpg(self._process.pid, number)


class Terminals:
    """The terminal of each notebook. A notebook gets a new shell when it has none, or its shell has ended."""

    def __init__(self) -> None:
        self._by_notebook: dict[Path, Terminal] = {}

    async def of(self, notebook: Path) -> Terminal:
        terminal = self._by_notebook.get(notebook)
        if terminal is None or terminal.ended:
            terminal = self._by_notebook[notebook] = await Terminal.start(notebook.parent)
        return terminal

    async def close(self) -> None:
        await asyncio.gather(*(terminal.end() for terminal in self._by_notebook.values()))
        self._by_notebook.clear()
