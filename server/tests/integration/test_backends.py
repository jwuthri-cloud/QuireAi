"""Chats on Codex and opencode, with a real Room and kernel and fake CLIs that speak the CLIs' own
protocols (tests/fixtures/fake_cli). The notebook tools go over the real MCP endpoint."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from quire import protocol as p
from quire.agent.backends.base import prompt_for
from quire.agent.backends.codex import LOGIN_FIX, NOT_INSTALLED, NOT_LOGGED_IN, CodexBackend
from quire.agent.backends.opencode import NO_MODEL, OpencodeBackend
from quire.agent.bridge import ToolBridge
from quire.agent.conversation import READ_ONLY
from quire.agent.prompt import ARM_PROMPT, SYSTEM_PROMPT, PromptStore
from quire.agent.session import NotebookAgent
from quire.agent.tools import MAIN_SPECS
from quire.doc import arms, ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub

from .fakes import drain

pytestmark = pytest.mark.kernel
FAKES = Path(__file__).resolve().parents[1] / "fixtures" / "fake_cli"
BACKENDS = ["codex", "opencode"]


class Fake:
    """One fake CLI and the scenario it plays."""

    def __init__(self, tmp_path: Path, monkeypatch, name: str, turns, *, logged_in=True) -> None:
        self.name = name
        self.log = tmp_path / f"{name}.log"
        self.path = tmp_path / f"fake-{name}"
        self.path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKES / f"{name}.py"}" "$@"\n')
        self.path.chmod(0o755)
        self.scenario = tmp_path / f"{name}-scenario.json"
        self.state = tmp_path / f"{name}-state.json"
        self.write(turns, logged_in=logged_in)
        monkeypatch.setenv("FAKE_CLI_SCENARIO", str(self.scenario))

    def write(self, turns, *, logged_in=True) -> None:
        data = {"turns": turns, "log": str(self.log), "state": str(self.state), "logged_in": logged_in}
        self.scenario.write_text(json.dumps(data))

    def entries(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def received(self, method: str) -> list[dict]:
        return [entry["in"] for entry in self.entries() if entry.get("in", {}).get("method") == method]


async def open_room(tmp_path, fake: Fake | None, backend: str = "codex"):
    if not (tmp_path / "nb.ipynb").exists():
        cells = [
            Cell(id="load", kind="code", source="rows = [3, 1, 2]"),
            Cell(id="ask", kind="agent", source="sort the rows"),
        ]
        ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    bridge = ToolBridge()
    path = None if fake is None else str(fake.path)
    others = [
        CodexBackend(path if backend == "codex" else None, bridge),
        OpencodeBackend(path if backend == "opencode" else None, bridge),
    ]
    for each in others:
        await each.refresh()

    def make_agent(room):
        return NotebookAgent(
            room,
            cli_path=None,
            model=None,
            folder=tmp_path / "state",
            prompts=PromptStore(tmp_path / "system_prompt.md"),
            others=others,
        )

    hub = Hub(tmp_path, make_agent)
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    if room.agent.state.backend != backend:
        await room.handle(tab, p.BackendMessage(backend=backend))
    return hub, room, tab, bridge


async def close(hub, bridge):
    await hub.close()
    await bridge.stop()


async def settle(room, index=-1):
    for _ in range(400):
        turns = room.agent.turns
        if turns and turns[index].status in ("done", "error", "interrupted"):
            return turns[index]
        await asyncio.sleep(0.05)
    raise AssertionError(f"turn did not finish: {room.agent.turns}")


async def until(condition, what):
    for _ in range(400):
        if condition():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"waited in vain for {what}")


@pytest.mark.parametrize("name", BACKENDS)
async def test_a_text_turn_streams_with_the_system_prompt_and_only_the_notebook_tools(
    tmp_path, monkeypatch, name
):
    fake = Fake(tmp_path, monkeypatch, name, [[["text", "Hello there."]]])
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    state = room.agent.state
    assert (state.backend, state.available, state.reason) == (name, True, None)
    info = next(each for each in state.backends if each.id == name)
    assert info.models[0] == p.ModelOption(value=None, label="Default model") and len(info.models) > 1
    drain(tab)

    await room.handle(tab, p.AskMessage(prompt="say hello"))
    turn = await settle(room)
    assert (turn.status, turn.answer, turn.error) == ("done", "Hello there.", None)
    messages = drain(tab)
    assert "".join(m["text"] for m in messages if m["t"] == "agent.delta") == "Hello there."
    assert state.session_turns == 1 and state.model is not None and state.context_max is not None
    assert room.store.nb.cells[0].source == "rows = [3, 1, 2]"

    tools = next(entry["tools"] for entry in fake.entries() if "tools" in entry)
    assert tools == [spec.name for spec in MAIN_SPECS]  # what the CLI found on the MCP endpoint
    if name == "codex":
        start = fake.received("thread/start")[0]["params"]
        assert (start["baseInstructions"], start["approvalPolicy"], start["sandbox"]) == (
            prompt_for("Codex", SYSTEM_PROMPT),
            "never",
            "read-only",
        )
        config = start["config"]
        assert config["mcp_servers.nb.default_tools_approval_mode"] == "approve"
        assert config["features.shell_tool"] is False and config["web_search"] == "disabled"
        assert config["mcp_servers.nb.bearer_token_env_var"] == "QUIRE_MCP_TOKEN"
        sent = fake.received("turn/start")[0]["params"]["input"][0]["text"]
        assert turn.usage == p.Usage(input=100, cache_read=20, output=9, context_used=129, context_max=272000)
    else:
        config = next(entry for entry in fake.entries() if "config" in entry)
        assert config["claude_code"] == "1"
        agent = config["config"]["agent"]["quire"]
        assert agent["prompt"] == prompt_for("opencode", SYSTEM_PROMPT) and agent["permission"] == {
            "*": "deny",
            "nb_*": "allow",
        }
        assert config["config"]["default_agent"] == "quire"
        sent = fake.received("session/prompt")[0]["params"]["prompt"][0]["text"]
        assert (state.context_used, state.context_max) == (1800, 200000)
    assert sent.startswith('<notebook-context mode="full">') and sent.endswith("say hello")
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_ask_mode_asks_before_a_run_and_edits_are_proposals(tmp_path, monkeypatch, name):
    turns = [
        [
            ["tool", "edit_cell", {"cell": "load", "source": "rows = [9, 8]"}],
            ["tool", "run_cell", {"cell": "load"}],
            ["text", "Ran it."],
        ],
        [["tool", "run_cell", {"cell": "load"}], ["text", "Fine."]],
    ]
    fake = Fake(tmp_path, monkeypatch, name, turns)
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    assert room.agent.state.mode == "ask"

    await room.handle(tab, p.AskMessage(prompt="change and run"))
    await until(lambda: room.agent.turns[-1].permission is not None, "the approval card")
    request = room.agent.turns[-1].permission
    assert (request.tool, request.title, request.detail) == ("run_cell", "Run cell 1", "rows = [9, 8]")
    assert [call.status for call in room.agent.turns[-1].tools] == ["done", "wait"]
    await room.handle(tab, p.PermissionMessage(request=request.id, allow=True))
    turn = await settle(room)
    assert [(call.name, call.status) for call in turn.tools] == [("edit_cell", "done"), ("run_cell", "done")]
    assert turn.tools[1].summary.startswith("Cell #1 ran in") and turn.answer.endswith("Ran it.")
    assert turn.checkpoint.cells[0].change == "edited" and turn.checkpoint.kernel.ran == ["load"]

    await room.handle(tab, p.AskMessage(prompt="run it again"))
    await until(lambda: room.agent.turns[-1].permission is not None, "the second approval card")
    request = room.agent.turns[-1].permission
    await room.handle(tab, p.PermissionMessage(request=request.id, allow=False, message="not now"))
    turn = await settle(room)
    assert [(call.name, call.status, call.summary) for call in turn.tools] == [
        ("run_cell", "denied", "not now")
    ]
    results = [entry["result"] for entry in fake.entries() if entry.get("tool") == "run_cell"]
    assert results[-1] == {"content": [{"type": "text", "text": "not now"}], "isError": True}
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_read_mode_refuses_a_write_inside_the_tool(tmp_path, monkeypatch, name):
    turns = [[["tool", "edit_cell", {"cell": "load", "source": "rows = []"}], ["tool", "list_cells", {}]]]
    fake = Fake(tmp_path, monkeypatch, name, turns)
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    await room.handle(tab, p.ModeMessage(mode="read"))
    await room.handle(tab, p.AskMessage(prompt="empty the rows"))
    turn = await settle(room)
    assert [(call.name, call.status) for call in turn.tools] == [
        ("edit_cell", "denied"),
        ("list_cells", "done"),
    ]
    assert room.store.nb.cell("load").source == "rows = [3, 1, 2]"
    refused = next(entry["result"] for entry in fake.entries() if entry.get("tool") == "edit_cell")
    assert refused == {"content": [{"type": "text", "text": READ_ONLY}], "isError": True}
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_a_turn_can_be_interrupted(tmp_path, monkeypatch, name):
    fake = Fake(tmp_path, monkeypatch, name, [[["text", "Working on it."], ["hang"]], [["text", "Back."]]])
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    await room.handle(tab, p.AskMessage(prompt="take your time"))
    await until(lambda: room.agent.turns[-1].answer == "Working on it.", "the first words")
    await room.handle(tab, p.InterruptMessage())
    turn = await settle(room)
    assert (turn.status, turn.error) == ("interrupted", None)
    await room.handle(tab, p.AskMessage(prompt="and now?"))  # the same session goes on
    assert (await settle(room)).answer == "Back."
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_the_session_is_resumed_after_a_restart_and_a_lost_one_starts_fresh(
    tmp_path, monkeypatch, name
):
    fake = Fake(tmp_path, monkeypatch, name, [[["text", "one"]], [["text", "two"]], [["text", "three"]]])
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    await room.handle(tab, p.AskMessage(prompt="first"))
    await settle(room)
    await close(hub, bridge)

    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    assert room.agent.state.backend == name and [turn.answer for turn in room.agent.turns] == ["one"]
    await room.handle(tab, p.AskMessage(prompt="second"))
    assert (await settle(room)).answer == "two"
    if name == "codex":
        resumed = fake.received("thread/resume")[0]["params"]
        assert resumed["threadId"] == "01a24316-dee4-76e2-be07-b38c3b2b9eb6"
        sent = fake.received("turn/start")[-1]["params"]["input"][0]["text"]
    else:
        assert fake.received("session/load")[0]["params"]["sessionId"] == "ses_dbce86768ffeewXo8p4VpCkmJz"
        sent = fake.received("session/prompt")[-1]["params"]["prompt"][0]["text"]
    assert sent.startswith('<notebook-context mode="delta">')  # it still knows the notebook
    assert room.agent.turns[-1].answer == "two"  # the replayed history is not shown again
    await close(hub, bridge)

    fake.state.write_text(json.dumps({"turns": 2}))  # the CLI forgot its sessions
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    await room.handle(tab, p.AskMessage(prompt="third"))
    turn = await settle(room)
    assert (turn.status, turn.answer) == ("done", "three")
    assert any("could not be resumed" in m.get("message", "") for m in drain(tab))
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_a_backend_that_is_not_installed_is_listed_with_the_reason(tmp_path, name):
    hub, room, tab, bridge = await open_room(tmp_path, None, name)
    state = room.agent.state
    reason = NOT_INSTALLED if name == "codex" else "opencode is not installed on this machine"
    assert state.backend == name and state.available is False and state.reason.startswith(reason)
    await room.handle(tab, p.AskMessage(prompt="hello"))
    assert drain(tab)[-1]["message"] == state.reason and room.agent.turns == []
    await close(hub, bridge)


@pytest.mark.parametrize("name", BACKENDS)
async def test_a_backend_that_is_not_logged_in_says_which_command_to_run(tmp_path, monkeypatch, name):
    fake = Fake(tmp_path, monkeypatch, name, [], logged_in=False)
    hub, room, tab, bridge = await open_room(tmp_path, fake, name)
    state = room.agent.state
    assert state.available is False and state.reason == (NOT_LOGGED_IN if name == "codex" else NO_MODEL)
    fake.write([[["text", "hi"]]], logged_in=True)  # the user logs in and chooses the agent again
    await room.handle(tab, p.BackendMessage(backend=name))
    assert room.agent.state.available is True
    await close(hub, bridge)


async def test_a_codex_turn_that_is_not_logged_in_fails_with_the_fix(tmp_path, monkeypatch):
    fake = Fake(tmp_path, monkeypatch, "codex", [[["fail"]]])  # replays the recorded 401
    hub, room, tab, bridge = await open_room(tmp_path, fake, "codex")
    await room.handle(tab, p.AskMessage(prompt="hi"))
    turn = await settle(room)
    assert turn.status == "error" and turn.error.startswith("unexpected status 401 Unauthorized")
    assert turn.error.endswith(LOGIN_FIX)
    await close(hub, bridge)


async def test_codex_own_tools_are_traced_and_the_agent_change_opens_a_new_chat(tmp_path, monkeypatch):
    fake = Fake(tmp_path, monkeypatch, "codex", [[["own_tool", "ls"], ["text", "No shell."]]])
    hub, room, tab, bridge = await open_room(tmp_path, fake, "codex")
    await room.handle(tab, p.AskMessage(prompt="list files"))
    turn = await settle(room)
    assert [(call.name, call.status, call.input) for call in turn.tools] == [
        ("shell", "error", {"command": "ls"})
    ]
    state = room.agent.state
    first = state.chat
    await room.handle(tab, p.BackendMessage(backend="opencode"))  # a chat with turns keeps its agent
    assert state.chat != first and state.backend == "opencode" and room.agent.turns == []
    assert [(chat.id, chat.backend) for chat in state.chats] == [(first, "codex"), (state.chat, "opencode")]
    await room.handle(tab, p.OpenChatMessage(chat=first))
    assert state.backend == "codex" and [t.answer for t in room.agent.turns] == ["No shell."]
    await close(hub, bridge)


async def test_arms_run_on_the_backend_of_the_chat(tmp_path, monkeypatch):
    start = {
        "goal": "double the rows",
        "arms": [
            {"title": "loop", "instruction": "use a for loop"},
            {"title": "comprehension", "instruction": "use a list comprehension"},
        ],
    }
    arm = [["tool", "list_cells", {}], ["text", "Doubled: [6, 2, 4]."]]
    fake = Fake(
        tmp_path, monkeypatch, "codex", [[["tool", "start_arms", start], ["text", "Started."]], arm, arm]
    )
    hub, room, tab, bridge = await open_room(tmp_path, fake, "codex")
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.ModeMessage(mode="auto"))
    await room.handle(tab, p.AskMessage(prompt="try two ways"))
    await settle(room)
    await until(lambda: len(room.agent.arm_turns) == 2, "two arms")
    await until(lambda: all(t.status == "done" for t in room.agent.arm_turns), "the arms to end")
    assert [t.answer for t in room.agent.arm_turns] == ["Doubled: [6, 2, 4]."] * 2
    assert all(t.tools[0].name == "list_cells" for t in room.agent.arm_turns)
    prompts = [
        entry["in"]["params"]["baseInstructions"]
        for entry in fake.entries()
        if entry.get("in", {}).get("method") == "thread/start"
    ]
    assert prompts.count(prompt_for("Codex", ARM_PROMPT)) == 2  # each arm is its own Codex thread
    _, block = arms.blocks(room.store.nb.cells)[0]
    assert [entry.status for entry in block.arms] == ["done", "done"]
    await close(hub, bridge)
