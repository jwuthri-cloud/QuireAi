"""Blocks of arms with a real Room and kernel, and a scripted stand-in for Claude per arm."""

import asyncio

import nbformat
import pytest

from quire import protocol as p
from quire.agent.prompt import PromptStore
from quire.agent.session import NotebookAgent
from quire.doc import arms, ipynb
from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellSource
from quire.hub import Connection, Hub

from .fakes import PLAIN_OUTPUT, FakeClaude, drain

pytestmark = pytest.mark.kernel

START = (
    "tool",
    "start_arms",
    {
        "goal": "double the rows",
        "arms": [
            {"title": "loop", "instruction": "use a for loop"},
            {"title": "comprehension", "instruction": "use a list comprehension"},
            {"title": "map", "instruction": "use map"},
        ],
    },
)
LOOP = [
    ("text", "Working on it."),
    (
        "tool",
        "insert_cell",
        {"source": "doubled = []\nfor row in rows:\n    doubled.append(row * 2)\ndoubled"},
    ),
    ("tool", "run_cell", {"cell": "3"}),
    ("text", "A loop gives [6, 2, 4]."),
]
COMPREHENSION = [
    ("tool", "insert_cell", {"source": "doubled = [row * 2 for row in rows]\nrows.append(0)\ndoubled"}),
    ("tool", "run_cell", {"cell": "3"}),
    ("tool", "edit_cell", {"cell": "1", "source": "rows = []"}),
    ("tool", "list_variables", {}),
    ("text", "A comprehension gives [6, 2, 4]."),
]
MAP = [("tool", "run_scratch", {"code": "list(map(lambda row: row * 2, rows))"}), ("hang",)]


def open_room(tmp_path, scripts, arm_scripts):
    cells = [
        Cell(id="load", kind="code", source="rows = [3, 1, 2]"),
        Cell(id="ask", kind="agent", source="try 3 ways to double the rows"),
        Cell(id="tail", kind="code", source="len(rows)"),
    ]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells, metadata=PLAIN_OUTPUT), None)
    claude = FakeClaude(scripts, arm_scripts)
    hub = Hub(
        tmp_path,
        lambda room: NotebookAgent(
            room,
            cli_path="/fake/claude",
            model=None,
            folder=tmp_path / "state",
            prompts=PromptStore(tmp_path / "system_prompt.md"),
            connect=claude,
        ),
    )
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    return hub, room, tab, claude


async def until(condition, what):
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out: {what}")


def block_in(room) -> tuple[Cell, arms.Block]:
    return arms.blocks(room.store.nb.cells)[0]


def states(room) -> dict[str, str]:
    return {arm.id: arm.status for arm in block_in(room)[1].arms}


async def start(tmp_path, arm_scripts):
    """Runs `load`, asks from the agent cell in Auto mode, and waits until the block is there."""
    hub, room, tab, claude = open_room(tmp_path, [[START, ("text", "Started 3 arms.")]], arm_scripts)
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.ModeMessage(mode="auto"))
    await room.handle(tab, p.AskMessage(cell="ask"))
    await until(lambda: room.agent.turns and room.agent.turns[-1].status == "done", "the asking turn")
    return hub, room, tab, claude


async def names(room, arm=None) -> set[str]:
    return {v["name"] for v in (await room.session.helper(f"variables({arm!r})"))["variables"]}


async def test_one_request_starts_arms_that_work_side_by_side_without_touching_the_notebook(tmp_path):
    hub, room, tab, claude = open_room(
        tmp_path,
        [[START, ("text", "Started 3 arms.")]],
        {"loop": LOOP, "comprehension": COMPREHENSION, "map": MAP},
    )
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.AskMessage(cell="ask"))  # Ask mode: one question for the whole block
    await until(lambda: room.agent.turns[-1].permission is not None, "the approval card")
    request = room.agent.turns[-1].permission
    assert request.tool == "start_arms" and request.title == "Start 3 arms"
    assert request.detail.startswith("double the rows\n\nA · loop: use a for loop\nB · comprehension: use a")
    assert arms.blocks(room.store.nb.cells) == []  # nothing happens before the yes
    await room.handle(tab, p.PermissionMessage(request=request.id, allow=True))
    await until(lambda: room.agent.turns[-1].status == "done", "the asking turn")
    assert (
        room.agent.turns[-1].tools[0].summary
        == "Started 3 arms in block #3: A · loop, B · comprehension, C · map."
    )
    assert not room.agent.state.busy  # the chat is free while the arms work

    await until(lambda: list(states(room).values())[:2] == ["done", "done"], "arms A and B")
    header, block = block_in(room)
    cells = room.store.nb.cells
    assert [cell.id for cell in arms.main_view(cells)] == ["load", "ask", header.id, "tail"]
    loop_cell, comprehension_cell = (
        arms.arm_view(cells, block.id, "a")[-1],
        arms.arm_view(cells, block.id, "b")[-1],
    )
    assert [arms.member_of(cell) for cell in cells[3:5]] == [(block.id, "a"), (block.id, "b")]
    assert loop_cell.outputs[-1]["data"]["text/plain"] == "[6, 2, 4]"  # each ran on its own variables
    assert comprehension_cell.outputs[-1]["data"]["text/plain"] == "[6, 2, 4]"
    assert states(room) == {"a": "done", "b": "done", "c": "running"}

    assert block.arm("a").verdict == "A loop gives [6, 2, 4]." and block.arm("a").leaked == []
    assert block.arm("b").leaked == ["rows"]  # it appended to the notebook's list: reported, not hidden
    assert "**A · loop** (done)\n\nA loop gives [6, 2, 4]." in header.source
    assert "Changed in place in the main notebook: rows" in header.source

    turns = {turn.arm.id: turn for turn in room.agent.arm_turns}
    assert [call.status for call in turns["a"].tools] == ["done", "done"]  # no question in Ask mode
    edit, listing = turns["b"].tools[2], turns["b"].tools[3]
    assert edit.status == "error" and edit.summary.startswith(
        "Cell #1 belongs to the notebook, not to your arm"
    )
    assert listing.summary.startswith("2 variables")  # rows and its own `doubled`
    assert room.store.nb.cell("load").source == "rows = [3, 1, 2]"
    assert "doubled" not in await names(room) and "doubled" in await names(room, f"{block.id}/a")
    assert room.runtime().arms == [f"{block.id}/{arm}" for arm in "abc"]
    assert all(turn.arm is None for turn in room.agent.turns)  # arm turns are not in the chat

    prompt = claude.arm_prompts["loop"]
    assert prompt.startswith('<notebook-context mode="full">') and "You are arm A (loop)." in prompt
    assert "#1 load code" in prompt and "#2 ask agent" in prompt and "tail" not in prompt
    assert prompt.endswith(
        '<arm name="A" of="3" title="loop">\nGoal of all arms: double the rows\n'
        "Your approach: use a for loop\n</arm>"
    )
    sent = [message for message in drain(tab) if message["t"] == "agent.turn" and message["turn"]["arm"]]
    assert {message["turn"]["arm"]["id"] for message in sent} == {"a", "b", "c"}

    snapshot = Connection()
    room.join(snapshot)
    first = drain(snapshot)[0]
    assert len(first["arm_turns"]) == 3 and len(first["turns"]) == 1 and first["runtime"]["arms"]

    await room.handle(tab, p.ArmsMessage(action="stop", group=block.id, arm="c"))
    assert states(room) == {"a": "done", "b": "done", "c": "stopped"} and claude.interrupted
    assert turns["c"].status == "interrupted" and turns["c"].tools[0].summary.startswith("Scratch code ran")
    await hub.close()
    nbformat.validate(nbformat.read(tmp_path / "nb.ipynb", as_version=4))


async def test_keeping_an_arm_makes_its_cells_and_variables_the_notebooks(tmp_path):
    hub, room, tab, claude = await start(tmp_path, {"loop": LOOP, "comprehension": [("hang",)], "map": MAP})
    await until(lambda: states(room)["a"] == "done", "arm A")
    header, block = block_in(room)
    kept = arms.arm_view(room.store.nb.cells, block.id, "a")[-1]

    await room.handle(tab, p.ArmsMessage(action="keep", group=block.id, arm="a"))
    assert [cell.id for cell in room.store.nb.cells] == [
        "load",
        "ask",
        kept.id,
        "tail",
    ]  # B and C were stopped
    assert room.store.nb.cell(kept.id).flags == {} and room.runtime().arms == []
    assert "doubled" in await names(room)
    await asyncio.gather(*await room.run_cells(["tail"]))
    assert room.executor.provenance["doubled"] == kept.id and room.graph.has_run(kept.id)
    assert room.agent.arm_turns == []
    assert room.agent.turns[-1].answer == "Started 3 arms.\n\nKept arm A · loop."
    assert room.store.nb.cell("ask").flags["answer"] == "Started 3 arms.\n\nKept arm A · loop."
    await hub.close()
    saved = nbformat.read(tmp_path / "nb.ipynb", as_version=4)
    nbformat.validate(saved)
    assert [cell.id for cell in saved.cells] == ["load", "ask", kept.id, "tail"]


async def test_discarding_a_block_leaves_the_notebook_as_it_was(tmp_path):
    hub, room, tab, claude = await start(tmp_path, {"loop": LOOP, "comprehension": [("hang",)], "map": MAP})
    await until(lambda: states(room)["a"] == "done", "arm A")
    block = block_in(room)[1]
    await room.handle(tab, p.ArmsMessage(action="discard", group=block.id))
    assert [cell.id for cell in room.store.nb.cells] == ["load", "ask", "tail"]
    assert room.runtime().arms == [] and await names(room) == {"rows"}
    assert room.agent.turns[-1].answer.endswith("Discarded the 3 arms.")
    await hub.close()


async def test_arms_need_more_than_read_mode_and_end_with_the_kernel(tmp_path):
    hub, room, tab, claude = open_room(
        tmp_path,
        [[START], [START, ("text", "Started.")]],
        {"loop": [("hang",)], "comprehension": [("hang",)], "map": [("hang",)]},
    )
    await room.handle(tab, p.ModeMessage(mode="read"))
    await room.handle(tab, p.AskMessage(prompt="try 3 ways"))
    await until(lambda: room.agent.turns[-1].status == "done", "the refused turn")
    assert room.agent.turns[-1].tools[0].status == "denied" and arms.blocks(room.store.nb.cells) == []

    await room.handle(tab, p.ModeMessage(mode="auto"))
    await room.handle(tab, p.AskMessage(prompt="try 3 ways"))  # from the panel: the block goes to the end
    await until(lambda: room.agent.turns[-1].status == "done", "the asking turn")
    header, block = block_in(room)
    assert room.store.nb.cells[-1].id == header.id and block.origin is None
    await until(lambda: len(claude.arm_prompts) == 3, "the arms to reach Claude")

    await room.handle(tab, p.KernelMessage(action="restart"))
    assert set(states(room).values()) == {"stopped"} and room.runtime().arms == []
    await room.handle(tab, p.ArmsMessage(action="keep", group=block.id, arm="b"))
    assert arms.blocks(room.store.nb.cells) == []
    notices = [message["message"] for message in drain(tab) if message["t"] == "error"]
    assert any("Its variables were gone" in notice for notice in notices)
    await hub.close()


async def test_the_chat_sees_a_block_as_one_cell_and_cannot_change_it(tmp_path):
    quick = {"loop": LOOP, "comprehension": [("text", "B is done.")], "map": [("text", "C is done.")]}
    hub, room, tab, claude = await start(tmp_path, quick)
    await until(lambda: set(states(room).values()) == {"done"}, "all arms")
    header, block = block_in(room)
    arm_cell = arms.arm_view(room.store.nb.cells, block.id, "a")[-1]

    claude.scripts.append(
        [
            ("tool", "edit_cell", {"cell": "3", "source": "mine now"}),
            ("tool", "delete_cell", {"cell": header.id}),
            ("tool", "read_cell", {"cell": arm_cell.id}),
            ("tool", "insert_cell", {"source": "after = 1", "after": "3"}),
            ("tool", "list_cells", {}),
        ]
    )
    await room.handle(tab, p.AskMessage(prompt="what did the arms in @3 find?"))
    await until(lambda: room.agent.turns[-1].status == "done", "the second turn")
    calls = room.agent.turns[-1].tools
    assert [call.status for call in calls] == ["error", "error", "error", "done", "done"]
    assert calls[0].summary.startswith("Cell #3 is a block of arms.")
    assert calls[2].summary.startswith("There is no cell")  # the cells of an arm are not the chat's to read
    assert calls[4].summary == "5 cells"
    ids = [cell.id for cell in room.store.nb.cells]
    assert ids == ["load", "ask", header.id, arm_cell.id, calls[3].cell, "tail"]  # after the whole block

    prompt = claude.prompts[1]
    assert prompt.startswith('<notebook-context mode="delta">') and arm_cell.id not in prompt
    assert f"added:\n#3 {header.id} markdown" in prompt and "A loop gives [6, 2, 4]." in prompt
    assert "## Mentioned in the prompt" in prompt and "**C · map** (done)\n\nC is done." in prompt
    await hub.close()


async def test_the_user_makes_a_block_by_hand_with_no_agent_in_any_mode(tmp_path):
    hub, room, tab, claude = open_room(tmp_path, [], {})
    await asyncio.gather(*await room.run_cells(["load"]))
    await room.handle(tab, p.ModeMessage(mode="read"))  # read mode only restricts agents
    await room.handle(tab, p.ArmsMessage(action="new", group="mine", cell="load"))
    header, block = block_in(room)
    assert block.id == "mine" and [arm.title for arm in block.arms] == ["Arm A", "Arm B"]
    assert room.store.nb.cells[1].id == header.id and room.runtime().arms == ["mine/a", "mine/b"]
    assert "(done)" not in header.source  # no agent, no state

    await room.handle(tab, p.ArmsMessage(action="rename", group="mine", title="double"))
    await room.handle(tab, p.ArmsMessage(action="rename", group="mine", arm="b", title="comprehension"))
    await room.handle(tab, p.ArmsMessage(action="add", group="mine"))
    await room.handle(tab, p.ArmsMessage(action="new", group="mine", cell="load"))  # taken: refused
    block = block_in(room)[1]
    assert block.goal == "double" and [arm.title for arm in block.arms] == ["Arm A", "comprehension", "Arm C"]
    assert len(arms.blocks(room.store.nb.cells)) == 1

    a, b = (arms.arm_view(room.store.nb.cells, "mine", arm)[-1] for arm in "ab")
    room.store.apply([CellSource(id=a.id, source="rows = rows * 2")], "user")
    room.store.apply([CellSource(id=b.id, source="doubled = [row * 2 for row in rows]")], "user")
    await asyncio.gather(*await room.run_cells([a.id, b.id]))
    assert await names(room) == {"rows"} and "doubled" in await names(room, "mine/b")

    await room.handle(tab, p.ArmsMessage(action="keep", group="mine", arm="b"))
    assert [cell.id for cell in room.store.nb.cells] == ["load", b.id, "ask", "tail"]
    assert "doubled" in await names(room) and room.runtime().arms == []
    await hub.close()
    nbformat.validate(nbformat.read(tmp_path / "nb.ipynb", as_version=4))
