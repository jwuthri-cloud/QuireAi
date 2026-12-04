"""The agent with a real Room and kernel, and a scripted stand-in for Claude."""

import asyncio
import base64

import pytest

from quire import protocol as p
from quire.agent.prompt import SYSTEM_PROMPT, PromptStore
from quire.agent.session import NotebookAgent
from quire.agent.tools import NotebookTools
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellMeta, CellSource
from quire.hub import Connection, Hub

from .fakes import PLAIN_OUTPUT, FakeClaude, drain

pytestmark = pytest.mark.kernel


def open_room(tmp_path, scripts, *, cli_path="/fake/claude"):
    cells = [
        Cell(id="load", kind="code", source="rows = [3, 1, 2]"),
        Cell(id="ask", kind="agent", source="sort the rows and show them"),
    ]
    if not (tmp_path / "nb.ipynb").exists():
        ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells, metadata=PLAIN_OUTPUT), None)
    claude = FakeClaude(scripts)

    def make_agent(room):
        return NotebookAgent(
            room,
            cli_path=cli_path,
            model=None,
            folder=tmp_path / "state",
            prompts=PromptStore(tmp_path / "system_prompt.md"),
            connect=claude,
        )

    hub = Hub(tmp_path, make_agent)
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    return hub, room, tab, claude


async def settle(room, turn_index=-1, until=("done", "error", "interrupted")):
    for _ in range(200):
        if room.agent.turns and room.agent.turns[turn_index].status in until:
            return room.agent.turns[turn_index]
        await asyncio.sleep(0.05)
    raise AssertionError(f"turn did not finish: {room.agent.turns}")


async def wait_for_permission(room):
    for _ in range(200):
        if room.agent.turns[-1].permission is not None:
            return room.agent.turns[-1].permission
        await asyncio.sleep(0.05)
    raise AssertionError("no permission request")


async def test_a_turn_from_an_agent_cell_reads_edits_and_runs(tmp_path):
    script = [
        ("text", "Looking at "),
        ("text", "`rows`."),
        ("tool", "inspect_variable", {"name": "rows"}),
        ("tool", "insert_cell", {"source": "rows_sorted = sorted(rows)\nrows_sorted"}),
        ("tool", "run_cell", {"cell": "3"}),
        ("text", "Sorted: 1, 2, 3."),
    ]
    hub, room, tab, claude = open_room(tmp_path, [script])
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.AskMessage(cell="ask"))
    request = await wait_for_permission(room)  # default mode `ask`: running needs a yes
    assert (request.tool, request.title, request.detail) == (
        "run_cell",
        "Run cell 3",
        "rows_sorted = sorted(rows)\nrows_sorted",
    )
    assert room.agent.turns[-1].tools[-1].status == "wait"
    await room.handle(tab, p.PermissionMessage(request=request.id, allow=True))
    turn = await settle(room)

    assert turn.status == "done" and turn.cell == "ask" and turn.permission is None
    assert turn.answer == "Looking at `rows`.Sorted: 1, 2, 3."
    assert [(call.name, call.status) for call in turn.tools] == [
        ("inspect_variable", "done"),
        ("insert_cell", "done"),
        ("run_cell", "done"),
    ]
    assert turn.tools[0].summary == "rows: list (3)" and turn.tools[2].summary.startswith("Cell #3 ran in")
    created = room.store.nb.cells[2]  # inserted after the asking cell
    assert (
        created.source.startswith("rows_sorted") and created.outputs[0]["data"]["text/plain"] == "[1, 2, 3]"
    )
    assert turn.checkpoint.cells == [
        p.CheckpointCell(id=created.id, change="created", state="open", before=None)
    ]
    assert turn.checkpoint.kernel == p.KernelEffects(
        ran=[created.id], scratch=0, new=["rows_sorted"], rebound=[]
    )
    assert turn.usage == p.Usage(input=100, cache_read=40, output=7, context_used=1500, context_max=200_000)
    assert room.store.nb.cell("ask").flags == {"answer": turn.answer, "status": "done"}
    assert (room.agent.state.model, room.agent.state.login, room.agent.state.session_turns) == (
        "fake-model",
        "none",
        1,
    )

    prompt = claude.prompts[0]
    assert prompt.startswith('<notebook-context mode="full">') and prompt.endswith(
        "sort the rows and show them"
    )
    assert "rows  list  (3)  [3, 1, 2]  <- #1" in prompt and ">> #2 ask agent" in prompt
    options = claude.options
    assert (options.tools, options.setting_sources, options.strict_mcp_config) == ([], [], True)
    assert (
        options.cli_path == "/fake/claude" and options.resume is None and list(options.mcp_servers) == ["nb"]
    )

    messages = drain(tab)
    kinds = [message["t"] for message in messages]
    assert kinds.index("context.report") < kinds.index("agent.delta") < kinds.index("agent.tool")
    report = next(m["report"] for m in messages if m["t"] == "context.report")
    assert report["mode"] == "full" and report["tokens"] == turn.context_tokens <= report["budget"]
    assert "".join(m["text"] for m in messages if m["t"] == "agent.delta") == turn.answer

    await room.handle(tab, p.CheckpointMessage(turn=turn.id, action="undo"))
    assert [cell.id for cell in room.store.nb.cells] == ["load", "ask"]
    assert room.agent.turns[-1].checkpoint.cells[0].state == "undone"
    assert "rows_sorted" in {v.name for v in room.runtime().variables}  # the kernel keeps what ran
    await hub.close()


async def test_second_turn_gets_only_the_delta_and_a_conflict_is_reported(tmp_path):
    scripts = [
        [("tool", "edit_cell", {"cell": "load", "source": "rows = [9, 8]"}), ("text", "Changed.")],
        [("text", "Nothing new.")],
    ]
    hub, room, tab, claude = open_room(tmp_path, scripts)
    await room.handle(tab, p.AskMessage(prompt="shorten rows"))
    first = await settle(room)
    assert first.cell is None and first.checkpoint.cells[0].before == "rows = [3, 1, 2]"
    await room.handle(
        tab, p.EditMessage(id="e", ops=[CellSource(id="load", source="rows = [9, 8, 7]")], base={"load": 1})
    )
    await room.handle(tab, p.CheckpointMessage(turn=first.id, action="undo"))
    assert room.agent.turns[0].checkpoint.cells[0].state == "conflict"
    assert room.store.nb.cell("load").source == "rows = [9, 8, 7]"

    await room.handle(tab, p.AskMessage(prompt="and now?"))
    await settle(room)
    second = claude.prompts[1]
    assert second.startswith('<notebook-context mode="delta">')
    assert "edited:\n#1 load code\n```python\nrows = [9, 8, 7]\n```" in second
    assert "sort the rows" not in second and claude.connects == 1  # same session, nothing repeated
    await hub.close()


async def test_permission_modes(tmp_path):
    step = [
        ("tool", "run_scratch", {"code": "1 + 1"}),
        ("tool", "insert_cell", {"source": "z = 1", "after": "top"}),
    ]
    hub, room, tab, claude = open_room(tmp_path, [list(step), list(step), list(step)])

    await room.handle(tab, p.ModeMessage(mode="read"))
    await room.handle(tab, p.AskMessage(prompt="try"))
    turn = await settle(room, 0)
    assert [call.status for call in turn.tools] == ["denied", "denied"] and len(room.store.nb.cells) == 2

    await room.handle(tab, p.ModeMessage(mode="ask"))
    await room.handle(tab, p.AskMessage(prompt="try"))
    request = await wait_for_permission(room)
    assert (request.title, request.detail) == ("Run scratch code", "1 + 1")
    await room.handle(tab, p.PermissionMessage(request=request.id, allow=False, message="not now"))
    turn = await settle(room, 1)
    assert [call.status for call in turn.tools] == ["denied", "done"]  # edits are proposals: no question
    assert room.store.nb.cells[0].source == "z = 1"

    await room.handle(tab, p.ModeMessage(mode="auto"))
    await room.handle(tab, p.AskMessage(prompt="try"))
    turn = await settle(room, 2)
    assert [call.status for call in turn.tools] == ["done", "done"]
    assert turn.tools[0].summary.startswith("Scratch code ran") and turn.checkpoint.kernel.scratch == 1
    await hub.close()


async def test_tools_respect_hidden_cells_and_cells_being_typed_in(tmp_path):
    script = [
        ("tool", "read_cell", {"cell": "load"}),
        ("tool", "edit_cell", {"cell": "ask", "source": "x"}),
        ("tool", "list_cells", {}),
        ("tool", "list_variables", {}),
    ]
    hub, room, tab, claude = open_room(
        tmp_path, [script, [("tool", "edit_cell", {"cell": "load", "source": "x"})]]
    )
    room.store.apply([CellMeta(id="load", patch={"hidden": True})], "user")
    await room.handle(tab, p.AskMessage(prompt="look"))
    turn = await settle(room)
    assert [(call.status, call.summary) for call in turn.tools] == [
        ("error", "Cell #1 is hidden from you by the user."),
        ("error", "Agent cells hold the user's prompts. Edit code and markdown cells only."),
        ("done", "2 cells (1 hidden from you)"),
        ("error", "The kernel is not running, so there are no variables. Run a cell first."),
    ]
    room.store.apply([CellMeta(id="load", patch={"hidden": None})], "user")
    await room.handle(tab, p.LeaseMessage(cell="load", held=True))
    await room.handle(tab, p.AskMessage(prompt="edit it"))
    turn = await settle(room)
    assert turn.tools[0].status == "error" and "typing" in turn.tools[0].summary
    assert room.store.nb.cell("load").source == "rows = [3, 1, 2]"
    await hub.close()


async def test_session_survives_a_restart_and_a_lost_session_starts_fresh(tmp_path):
    hub, room, tab, claude = open_room(tmp_path, [[("text", "one")]])
    await room.handle(tab, p.AskMessage(prompt="first"))
    await settle(room)
    await hub.close()

    hub, room, tab, claude = open_room(tmp_path, [[("text", "two")]])
    assert [turn.answer for turn in room.agent.turns] == ["one"]  # the timeline is back
    await room.handle(tab, p.AskMessage(prompt="second"))
    await settle(room)
    assert claude.options.resume == "session-1" and claude.prompts[0].startswith(
        '<notebook-context mode="delta">'
    )
    await hub.close()

    hub, room, tab, claude = open_room(tmp_path, [[("text", "three")]])
    room.agent._chat.session_id = "gone"
    await room.handle(tab, p.AskMessage(prompt="third"))
    turn = await settle(room)
    assert turn.status == "done" and turn.answer == "three" and claude.connects == 2
    assert claude.options.resume is None and claude.prompts[0].startswith('<notebook-context mode="full">')
    assert any("could not be resumed" in m.get("message", "") for m in drain(tab))
    await hub.close()


async def test_chats_are_kept_and_an_earlier_one_can_be_opened_again(tmp_path):
    scripts = [
        [("tool", "edit_cell", {"cell": "load", "source": "rows = [9]"}), ("text", "Changed.")],
        [("text", "two")],
        [("text", "three")],
    ]
    hub, room, tab, claude = open_room(tmp_path, scripts)
    state = room.agent.state
    await room.handle(tab, p.NewChatMessage())  # nothing was asked yet: the open chat is new already
    assert len(state.chats) == 1 and state.chats[0].title == ""
    await room.handle(tab, p.AskMessage(prompt="shorten   the rows\nplease"))
    edit = await settle(room)
    first = state.chat
    assert [(chat.id, chat.title, chat.turns) for chat in state.chats] == [
        (first, "shorten the rows please", 1)
    ]
    drain(tab)

    await room.handle(tab, p.NewChatMessage())
    messages = [m for m in drain(tab) if m["t"].startswith("agent.")]
    assert [m["t"] for m in messages] == ["agent.turns", "agent.state"] and messages[0]["turns"] == []
    assert room.agent.turns == [] and state.chat != first and state.session_turns == 0
    assert [chat.id for chat in state.chats] == [first, state.chat]
    await room.handle(tab, p.AskMessage(prompt="second chat"))
    await settle(room)
    second = state.chat
    assert claude.connects == 2 and claude.options.resume is None  # a new chat is a new Claude session
    assert claude.prompts[1].startswith('<notebook-context mode="full">')

    await room.handle(tab, p.OpenChatMessage(chat=first))
    assert state.chat == first and [turn.id for turn in room.agent.turns] == [edit.id]
    assert state.session_turns == 1
    await room.handle(tab, p.CheckpointMessage(turn=edit.id, action="undo"))  # its edit can still be undone
    assert room.store.nb.cell("load").source == "rows = [3, 1, 2]"
    await room.handle(tab, p.AskMessage(prompt="back in the first chat"))
    await settle(room)
    # Claude resumes that chat's session, so the packet holds only what changed since its last turn.
    assert claude.connects == 3 and claude.options.resume == "session-1"
    assert claude.prompts[2].startswith('<notebook-context mode="delta">')
    assert [chat.turns for chat in state.chats] == [2, 1]

    await room.handle(tab, p.OpenChatMessage(chat="0123456789"))
    assert "could not be opened" in drain(tab)[-1]["message"] and state.chat == first
    await hub.close()

    hub, room, tab, claude = open_room(tmp_path, [])
    state = room.agent.state
    assert state.chat == first and [chat.id for chat in state.chats] == [first, second]
    assert [turn.prompt for turn in room.agent.turns] == [
        "shorten   the rows\nplease",
        "back in the first chat",
    ]
    await room.handle(tab, p.OpenChatMessage(chat=second))
    assert [turn.answer for turn in room.agent.turns] == ["two"]
    await hub.close()


async def test_the_model_can_be_changed_between_turns_and_is_remembered(tmp_path):
    hub, room, tab, claude = open_room(tmp_path, [[("text", "one")], [("text", "two")]])
    await room.handle(tab, p.AskMessage(prompt="first"))
    await settle(room)
    assert claude.options.model is None  # the default of the user's Claude Code
    await room.handle(tab, p.ModelMessage(model="haiku"))
    assert (room.agent.state.model_choice, room.agent.state.model) == ("haiku", "haiku")
    await room.handle(tab, p.AskMessage(prompt="second"))
    await settle(room)
    # Same conversation, new model: the session is resumed, so the packet is only a delta.
    assert (claude.options.model, claude.options.resume, claude.connects) == ("haiku", "session-1", 2)
    assert claude.prompts[1].startswith('<notebook-context mode="delta">')
    assert room.agent.state.model == "fake-model"  # what the CLI reported
    await hub.close()

    hub, room, tab, claude = open_room(tmp_path, [])
    assert room.agent.state.model_choice == "haiku"  # kept with the notebook's session state
    with pytest.raises(ValueError):
        p.CLIENT_MESSAGE.validate_python({"t": "agent.model", "model": "--add-dir"})
    await hub.close()


async def test_attached_files_go_to_claude_with_the_panel_message(tmp_path):
    hub, room, tab, claude = open_room(
        tmp_path, [[("text", "A red square and three rows.")], [("text", "Sorted.")]]
    )
    png = base64.b64encode(b"\x89PNG fake image bytes").decode()
    table = base64.b64encode(b"region,amount\nnorth,3\n").decode()
    files = [
        p.Attachment(name="plot.png", media_type="image/png", data=png),
        p.Attachment(name='orders "v2".csv', media_type="text/csv", data=table),
    ]
    await room.handle(tab, p.AskMessage(prompt="what is in these?", attachments=files))
    turn = await settle(room)
    assert turn.status == "done" and turn.attachments == [
        p.AttachmentInfo(name="plot.png", media_type="image/png", size=21),
        p.AttachmentInfo(name='orders "v2".csv', media_type="text/csv", size=22),
    ]
    image, text, prompt = claude.contents[0]
    assert image == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}}
    assert (
        text["text"] == "<attached-file name=\"orders 'v2'.csv\">\nregion,amount\nnorth,3\n\n</attached-file>"
    )
    assert prompt["text"].endswith("what is in these?") and room.agent._attached == {}

    binary = p.Attachment(name="model.bin", media_type="", data=base64.b64encode(b"\xff\xfe\x00").decode())
    await room.handle(tab, p.AskMessage(prompt="and this?", attachments=[binary]))
    assert "model.bin is not an image" in drain(tab)[-1]["message"] and len(room.agent.turns) == 1
    await room.handle(tab, p.AskMessage(cell="ask", attachments=files))  # a cell's question takes no files
    assert (await settle(room)).attachments == [] and isinstance(claude.contents[1], str)
    await hub.close()


async def test_after_a_system_prompt_edit_the_chat_goes_on_in_a_new_claude_session(tmp_path):
    hub, room, tab, claude = open_room(tmp_path, [[("text", "one")], [("text", "deux")], [("text", "trois")]])
    prompts = PromptStore(tmp_path / "system_prompt.md")  # the file the agent reads
    await room.handle(tab, p.AskMessage(prompt="first"))
    await settle(room)
    assert claude.options.system_prompt == SYSTEM_PROMPT and claude.connects == 1
    drain(tab)

    prompts.save("Answer in French.")
    await room.handle(tab, p.AskMessage(prompt="second"))
    await settle(room)
    # A session keeps its first prompt, so the old one is not resumed: Claude gets the whole notebook again.
    assert (claude.options.system_prompt, claude.options.resume, claude.connects) == (
        "Answer in French.",
        None,
        2,
    )
    assert claude.prompts[1].startswith('<notebook-context mode="full">')
    assert any("system prompt changed" in m.get("message", "") for m in drain(tab))
    assert [turn.answer for turn in room.agent.turns] == ["one", "deux"]  # the chat itself goes on

    await room.handle(tab, p.AskMessage(prompt="third"))
    await settle(room)
    assert claude.connects == 2  # the prompt did not change: the same client, the same session
    assert not any("system prompt changed" in m.get("message", "") for m in drain(tab))
    await hub.close()

    # After a restart the session made under the user's prompt is resumed, as long as the prompt is the same.
    hub, room, tab, claude = open_room(tmp_path, [[("text", "quatre")]])
    await room.handle(tab, p.AskMessage(prompt="fourth"))
    await settle(room)
    assert (claude.options.system_prompt, claude.options.resume) == ("Answer in French.", "session-1")
    await hub.close()

    prompts.reset()
    hub, room, tab, claude = open_room(tmp_path, [[("text", "five")]])
    assert room.agent.state.session_turns == 0  # that session was made under another prompt
    await room.handle(tab, p.AskMessage(prompt="fifth"))
    await settle(room)
    assert (claude.options.system_prompt, claude.options.resume) == (SYSTEM_PROMPT, None)
    await hub.close()


async def test_without_the_claude_command_the_ui_is_told_why(tmp_path):
    hub, room, tab, claude = open_room(tmp_path, [], cli_path=None)
    assert drain(tab)[0]["agent"]["available"] is False
    await room.handle(tab, p.AskMessage(prompt="hello"))
    assert "`claude` command was not found" in drain(tab)[-1]["message"] and room.agent.turns == []
    await hub.close()


async def test_read_output_gives_an_svg_image_as_its_source(tmp_path):
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>'
    draw = f"from IPython.display import SVG\nSVG({svg!r})"
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=[Cell(id="draw", kind="code", source=draw)]), None)
    hub, room, tab, claude = open_room(tmp_path, [])
    await asyncio.gather(*await room.run_cells(["draw"]))
    tools = NotebookTools(room)

    seen = await tools.call("read_output", {"cell": "draw"})
    assert not seen.error and seen.images == []  # nothing to look at: Claude takes PNG and JPEG only
    assert "[image/svg+xml, as its source: you cannot look at it]" in seen.text
    assert '<circle r="4"/>' in seen.text

    listed = await tools.call("read_cell", {"cell": "draw"})  # the cell in full names the image only
    assert (
        "[image/svg+xml: call read_output to look at it]" in listed.text
        and "<circle" not in listed.text.split("Output:")[1]
    )
    await hub.close()
