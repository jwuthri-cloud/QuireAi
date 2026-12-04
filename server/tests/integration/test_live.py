"""Opt-in smoke test against the real `claude` command and its login. Run: uv run pytest -m live

It checks what the scripted tests cannot: the in-process tool server, streaming and the permission
callback as the real CLI drives them. Uses a small model and one short turn.
"""

import asyncio
import shutil

import pytest

from quire import protocol as p
from quire.agent.prompt import PromptStore
from quire.agent.session import NotebookAgent
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.hub import Connection, Hub

from .fakes import drain

pytestmark = [pytest.mark.live, pytest.mark.kernel]


async def test_a_real_turn_reads_a_variable_and_proposes_a_cell(tmp_path):
    claude = shutil.which("claude")
    if claude is None:
        pytest.skip("the `claude` command is not installed")
    ipynb.write(
        tmp_path / "nb.ipynb",
        Notebook(cells=[Cell(id="load", kind="code", source="rows = [3, 41, 2]")]),
        None,
    )
    hub = Hub(
        tmp_path,
        lambda room: NotebookAgent(
            room,
            cli_path=claude,
            model="haiku",
            folder=tmp_path / "state",
            prompts=PromptStore(tmp_path / "system_prompt.md"),
        ),
    )
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.ModeMessage(mode="ask"))
    prompt = (
        "Call inspect_variable on `rows`. Then insert a code cell with the source `biggest = max(rows)`. "
        "Then tell me the largest value in one short sentence."
    )
    await room.handle(tab, p.AskMessage(prompt=prompt))
    for _ in range(1200):
        if room.agent.turns[-1].status in ("done", "error", "interrupted"):
            break
        await asyncio.sleep(0.1)
    turn = room.agent.turns[-1]
    messages = drain(tab)
    await hub.close()

    assert turn.status == "done", turn.error
    assert room.agent.state.login == "none"  # the Claude Code login, not an API key
    calls = {call.name: call.status for call in turn.tools}
    assert calls.get("inspect_variable") == "done" and calls.get("insert_cell") == "done", turn.tools
    assert "41" in turn.answer
    assert [cell.source for cell in room.store.nb.cells][-1] == "biggest = max(rows)"
    assert turn.checkpoint.cells and turn.checkpoint.cells[0].change == "created"
    assert turn.usage is not None and turn.usage.output > 0 and turn.usage.context_max
    assert any(message["t"] == "agent.delta" for message in messages)  # the answer streamed
    print(f"\nmodel={room.agent.state.model} answer={turn.answer!r} usage={turn.usage}")
