"""What a chat needs from an agent CLI, whichever one it is.

A backend opens sessions. A session is one conversation with the CLI: it sends one user message at a
time and turns the CLI's output into the events below, in order, ending with `Ended`. The conversation
(quire.agent.conversation) turns those events into the turn the UI shows; it is the `ToolHost` that runs
the notebook tools and decides what they may do.

How the tools reach the CLI depends on the CLI: Claude gets them in process through its SDK, and asks
`permit` before each call; the other CLIs reach them over MCP (quire.agent.bridge), and `serve_tool`
decides and runs in one step.

Quire never holds keys: every CLI runs with its own login.
"""

import os
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ... import protocol as p
from ..tools import Spec, ToolResult

# A user message: plain text, or content blocks in Claude's form (text, and base64 images).
Content = str | list[dict[str, Any]]


def find_cli(name: str) -> str | None:
    """Where a CLI is: on PATH, else in ~/.local/bin, where CLIs are often installed and which the PATH
    of a non-login shell (a tmux session, a service) may lack."""
    found = shutil.which(name)
    if found is not None:
        return found
    local = Path.home() / ".local" / "bin" / name
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


class BackendError(Exception):
    """The CLI failed or could not start. The message is shown to the user."""


@dataclass(frozen=True)
class Started:
    """The CLI says what runs: the model id and how it is signed in, when it tells."""

    model: str | None
    login: str | None


@dataclass(frozen=True)
class TextStarted:
    """A new block of answer text begins (after a tool call it starts a new paragraph)."""


@dataclass(frozen=True)
class Text:
    text: str
    thinking: bool = False


@dataclass(frozen=True)
class ToolStarted:
    """The CLI calls a tool. Calls of the notebook tools that go over MCP are recorded by the tool host
    instead, so a session reports only the calls it sees in its own stream."""

    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolEnded:
    id: str
    error: bool


@dataclass(frozen=True)
class Ended:
    """The answer is complete. `error` is set when the turn failed; an interrupted turn has none."""

    session_id: str | None
    usage: p.Usage | None = None
    error: str | None = None
    context_used: int | None = None  # tokens in the context window after this turn
    context_max: int | None = None


Event = Started | TextStarted | Text | ToolStarted | ToolEnded | Ended


class ToolHost(Protocol):
    """The conversation, as a session sees it."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Runs a notebook tool that was allowed, and records the result in the turn."""
        ...

    async def permit(self, name: str, arguments: dict[str, Any], call_id: str) -> tuple[bool, str | None]:
        """May this call run? Asks the user when the mode says so. (allowed, message for the agent)"""
        ...

    async def serve_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """`permit` and `call_tool` in one step, for a call that arrives over MCP."""
        ...


@dataclass(frozen=True)
class SessionSpec:
    system_prompt: str
    model: str | None  # None: the CLI's own default
    resume: str | None  # the session id of an earlier session to go on with
    cwd: Path
    specs: list[Spec]  # the notebook tools of this conversation
    host: ToolHost


def prompt_for(label: str, system_prompt: str) -> str:
    """The system prompt for an agent that is not Claude.

    The prompt is one text for every agent. It is written for Claude and the user may have edited it, so
    it is not rewritten: a first line says who reads it.
    """
    return (
        f"You are {label}, not Claude. The instructions below were written for Claude: "
        f"where they say Claude, they mean you.\n\n{system_prompt}"
    )


class Session(Protocol):
    def send(self, content: Content) -> AsyncIterator[Event]:
        """Sends one user message and streams the answer. Raises BackendError when the CLI fails."""
        ...

    async def interrupt(self) -> None:
        """Stops the answer being streamed: the stream then ends with `Ended` and no error."""
        ...

    async def close(self) -> None:
        """Ends the CLI process. The session can be resumed later by its id."""
        ...


class Backend(Protocol):
    id: p.BackendId
    label: str

    @property
    def info(self) -> p.BackendInfo:
        """Whether it can run here, why not, and the models its CLI lists."""
        ...

    async def refresh(self) -> None:
        """Checks the CLI again: the user may have installed it or logged in since."""
        ...

    def open(self, spec: SessionSpec) -> Session: ...

    def fix(self, error: str) -> str:
        """Adds what to do to an error the user can fix."""
        ...
