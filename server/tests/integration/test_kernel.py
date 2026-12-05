"""Real-kernel tests: one kernel for the module, started from this interpreter's path."""

import asyncio
import sys
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from quire.doc.model import Cell, Notebook
from quire.doc.ops import CellSource
from quire.doc.store import NotebookStore
from quire.kernel.executor import Executor
from quire.kernel.interpreter import Interpreter
from quire.kernel.session import KernelSession

pytestmark = [pytest.mark.kernel, pytest.mark.asyncio(loop_scope="module")]


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def session(tmp_path_factory):
    states = []
    kernel = KernelSession(
        Interpreter(sys.executable, "builtin"),
        tmp_path_factory.mktemp("cwd"),
        states.append,
        rich_output=False,  # these tests compare the kernel's text character by character
    )
    await kernel.start()
    kernel.states = states
    yield kernel
    await kernel.shutdown()


def notebook(*sources: str) -> NotebookStore:
    return NotebookStore(
        Notebook(cells=[Cell(id=f"c{i}", kind="code", source=s) for i, s in enumerate(sources)])
    )


def executor_for(store, session) -> Executor:
    return Executor(store, session, on_change=lambda: None)


async def test_run_cell_writes_outputs_and_provenance(session):
    store = notebook("alpha = [1, 2, 3]\nprint(len(alpha))\nalpha", "alpha = alpha + [4]\nbeta = 2")
    batches = []
    store.subscribe(batches.append)
    executor = executor_for(store, session)

    first = await executor.run("c0")
    assert first.status == "ok" and first.execution_count is not None
    cell = store.nb.cell("c0")
    assert cell.execution_count == first.execution_count
    assert [o["output_type"] for o in cell.outputs] == ["stream", "execute_result"]
    assert cell.outputs[0]["text"] == "3\n" and cell.outputs[1]["data"]["text/plain"] == "[1, 2, 3]"
    assert "alpha" in first.changes.new
    assert all(batch.origin == "kernel" for batch in batches)

    second = await executor.run("c1")
    assert second.changes.rebound == ["alpha"] and second.changes.new == ["beta"]
    assert executor.provenance["alpha"] == "c1" and executor.provenance["beta"] == "c1"


def run_times(store: NotebookStore, cell_id: str) -> tuple[datetime, datetime]:
    """When the cell's last run started and ended, read back from its metadata."""
    times = store.nb.cell(cell_id).metadata["execution"]
    assert set(times) == {"iopub.execute_input", "shell.execute_reply"}
    assert all(text.endswith("Z") for text in times.values())
    return tuple(datetime.fromisoformat(times[key]) for key in ("iopub.execute_input", "shell.execute_reply"))


async def test_a_run_writes_when_it_started_and_ended(session):
    store = notebook("import time\ntime.sleep(0.3)", "1 / 0", "never = 1")
    executor = executor_for(store, session)
    before = datetime.now(UTC)
    slow, failed, skipped = await asyncio.gather(*executor.submit(["c0", "c1", "c2"]))
    after = datetime.now(UTC)

    started, ended = run_times(store, "c0")
    assert before <= started < ended <= after
    assert timedelta(seconds=0.3) <= ended - started < timedelta(seconds=5)
    assert ended - started <= timedelta(seconds=slow.seconds)  # the result's time also counts the variables
    # A cell that fails has both times too; one that never ran has none, and it waited for the first.
    assert failed.status == "error" and run_times(store, "c1")[0] >= ended
    assert skipped.status == "aborted" and "execution" not in store.nb.cell("c2").metadata

    # While a cell runs, it has a start and no end yet.
    running = notebook("import time\ntime.sleep(0.5)")
    seen: list[dict] = []
    timing = lambda batch: [op.model_dump() for op in batch.ops if op.type == "cell.timing"]  # noqa: E731
    running.subscribe(lambda batch: seen.extend(timing(batch)))
    await executor_for(running, session).run("c0")
    assert [op["ended"] is None for op in seen] == [True, False]
    assert seen[0]["started"] == seen[1]["started"]


async def test_error_aborts_the_cells_queued_behind_it(session):
    store = notebook("1 / 0", "never = 1")
    executor = executor_for(store, session)
    failed, skipped = await asyncio.gather(*executor.submit(["c0", "c1"]))
    assert failed.status == "error" and failed.error["ename"] == "ZeroDivisionError"
    assert skipped.status == "aborted"
    assert store.nb.cell("c0").outputs[0]["output_type"] == "error"
    assert store.nb.cell("c1").execution_count is None


async def test_scratch_shows_output_but_binds_nothing(session):
    store = notebook("kept = 10")
    executor = executor_for(store, session)
    await executor.run("c0")
    counter = store.nb.cell("c0").execution_count

    result = await executor.scratch("leaked = kept * 2\nprint('side')\nleaked + 1")
    assert result.status == "ok"
    assert [o["output_type"] for o in result.outputs] == ["stream", "display_data"]
    assert result.outputs[1]["data"]["text/plain"] == "21"
    assert result.changes.new == [] and result.changes.rebound == []

    names = {v["name"] for v in (await session.helper("variables()"))["variables"]}
    assert "kept" in names and "leaked" not in names
    await executor.run("c0")
    assert store.nb.cell("c0").execution_count == counter + 1  # the scratch run did not use a number

    failing = await executor.scratch("undefined_name")
    assert failing.status == "error" and failing.error["ename"] == "NameError"


async def test_inspection_answers_while_a_cell_is_running(session):
    assert session.has_subshell
    store = notebook("import time\nwatched = 'visible'\ntime.sleep(1.5)")
    executor = executor_for(store, session)
    running = asyncio.ensure_future(executor.run("c0"))
    await asyncio.sleep(0.5)
    assert session.state == "busy" and executor.running == "c0"
    detail = await session.helper("inspect('watched')", timeout=1.0)
    assert detail["text"] == "visible"
    assert not running.done()
    assert (await running).status == "ok"
    assert session.state == "idle"


async def test_interrupt_stops_a_running_cell(session):
    store = notebook("import time\ntime.sleep(30)")
    executor = executor_for(store, session)
    running = asyncio.ensure_future(executor.run("c0"))
    await asyncio.sleep(0.5)
    await session.interrupt()
    result = await asyncio.wait_for(running, 5)
    assert result.status == "error" and result.error["ename"] == "KeyboardInterrupt"


async def test_deleting_a_running_cell_does_not_break_the_run(session):
    from quire.doc.ops import CellDelete

    store = notebook("import time\nfor i in range(5):\n    print(i)\n    time.sleep(0.1)")
    executor = executor_for(store, session)
    running = asyncio.ensure_future(executor.run("c0"))
    await asyncio.sleep(0.2)
    store.apply([CellDelete(id="c0")], "user")
    assert (await running).status == "ok"
    assert store.nb.cells == []


async def test_restart_clears_kernel_state(session):
    store = notebook("survivor = 1")
    executor = executor_for(store, session)
    await executor.run("c0")
    await session.restart()
    executor.reset()
    assert session.state == "idle" and session.has_subshell
    assert (await session.helper("variables()"))["variables"] == []
    assert (await executor.run("c0")).changes.new == ["survivor"]


# ---------------------------------------------------------------- arms


def arm_cell(cell_id: str, source: str, arm: str) -> Cell:
    group, _, name = arm.partition("/")
    return Cell(
        id=cell_id, kind="code", source=source, metadata={"quire": {"arm": {"group": group, "id": name}}}
    )


def arms_notebook(main: list[str], **arm_cells: tuple[str, str]) -> NotebookStore:
    """Main cells m0, m1, ... and one cell per keyword: name=(arm key, source)."""
    cells = [Cell(id=f"m{i}", kind="code", source=source) for i, source in enumerate(main)]
    cells += [arm_cell(cell_id, source, arm) for cell_id, (arm, source) in arm_cells.items()]
    return NotebookStore(Notebook(cells=cells))


def text_of(store: NotebookStore, cell_id: str) -> str:
    return store.nb.cell(cell_id).outputs[-1]["data"]["text/plain"]


async def names(session, arm: str | None = None) -> set[str]:
    return {v["name"] for v in (await session.helper(f"variables({arm!r})"))["variables"]}


async def test_each_arm_runs_on_its_own_copy_of_the_variables(session):
    store = arms_notebook(
        ["points = [1, 2]\ndef total():\n    return sum(points)", "points, 'only_a' in globals()"],
        a=("iso/a", "points = [10]\nonly_a = 1\ntotal()"),
        b=("iso/b", "points, 'only_a' in globals()"),
    )
    executor = executor_for(store, session)
    await executor.run("m0")
    await executor.fork(["iso/a", "iso/b"])
    assert executor.arms == {"iso/a", "iso/b"}

    first = await executor.run("a")
    assert first.status == "ok" and first.arm == "iso/a" and first.leaked == []
    assert (first.changes.new, first.changes.rebound) == (["only_a"], ["points"])
    assert text_of(store, "a") == "10"  # a function defined above reads the arm's `points`
    assert store.nb.cell("a").execution_count == store.nb.cell("m0").execution_count + 1

    await executor.run("b")
    assert text_of(store, "b") == "([1, 2], False)"  # the other arm saw nothing of it
    await executor.run("m1")
    assert text_of(store, "m1") == "([1, 2], False)"  # and neither did the notebook
    assert executor.provenance["points"] == "m0"

    assert "only_a" in await names(session, "iso/a")
    assert "only_a" not in await names(session) and "only_a" not in await names(session, "iso/b")
    scratch = await executor.scratch("points + [only_a]", arm="iso/a")
    assert scratch.outputs[0]["data"]["text/plain"] == "[10, 1]" and scratch.changes.new == []
    await executor.drop(["iso/a", "iso/b"])
    assert executor.arms == set()


async def test_an_arm_cell_is_a_normal_cell_and_a_failing_one_gives_the_variables_back(session):
    store = arms_notebook(
        ["steady = 'main'", "steady"],
        timed=("norm/a", "%%time\nsteady = 'arm'"),
        awaited=("norm/a", "import asyncio\nawait asyncio.sleep(0)\nsteady + '!'"),
        failing=("norm/a", "steady = 'changed before the error'\n1 / 0"),
        broken=("norm/a", "steady = )"),
        after=("norm/a", "steady"),
    )
    executor = executor_for(store, session)
    await executor.run("m0")
    await executor.fork(["norm/a"])

    assert (await executor.run("timed")).status == "ok"  # a cell magic
    assert "Wall time" in store.nb.cell("timed").outputs[0]["text"]
    assert (await executor.run("awaited")).status == "ok"  # top-level await
    assert text_of(store, "awaited") == "'arm!'"

    failed = await executor.run("failing")
    assert failed.status == "error" and failed.error["ename"] == "ZeroDivisionError"
    assert (await executor.run("broken")).error["ename"] == "SyntaxError"
    await executor.run("m1")
    assert text_of(store, "m1") == "'main'"
    await executor.run("after")
    assert text_of(store, "after") == "'changed before the error'"  # what the arm did before failing stays
    await executor.drop(["norm/a"])


async def test_an_error_or_a_stop_in_one_arm_leaves_the_other_runs_alone(session):
    store = arms_notebook(
        ["patient = 1"],
        a1=("stop/a", "1 / 0"),
        a2=("stop/a", "never = 1"),
        b1=("stop/b", "ran_b = 1"),
        slow=("stop/b", "import time\ntime.sleep(30)"),
        b3=("stop/b", "never = 1"),
    )
    executor = executor_for(store, session)
    await executor.fork(["stop/a", "stop/b"])
    failed, skipped, other, main = await asyncio.gather(*executor.submit(["a1", "a2", "b1", "m0"]))
    assert (failed.status, skipped.status, other.status, main.status) == ("error", "aborted", "ok", "ok")

    slow, queued_b, queued_main = executor.submit(["slow", "b3", "m0"])
    await asyncio.sleep(0.5)
    assert executor.running == "slow"
    await executor.stop_arm("stop/b")
    assert (await slow).error["ename"] == "KeyboardInterrupt" and (await queued_b).status == "aborted"
    assert (await queued_main).status == "ok"  # the notebook's own cell was not interrupted
    assert "patient" in await names(session) and "ran_b" not in await names(session)
    await executor.drop(["stop/a", "stop/b"])


async def test_the_notebook_is_read_from_its_own_variables_while_an_arm_runs(session):
    store = arms_notebook(
        ["watched = 'notebook'"], busy=("live/a", "import time\nwatched = 'arm'\ntime.sleep(1.5)")
    )
    executor = executor_for(store, session)
    await executor.run("m0")
    await executor.fork(["live/a"])
    running = asyncio.ensure_future(executor.run("busy"))
    await asyncio.sleep(0.5)
    assert (await session.helper("inspect('watched')"))["text"] == "notebook"
    assert (await session.helper("inspect('watched', 5, 'live/a')"))["text"] == "arm"
    assert (await running).status == "ok"
    assert (await session.helper("inspect('watched', 5, 'live/a')"))["text"] == "arm"
    await executor.drop(["live/a"])


async def test_keeping_an_arm_applies_its_changes_to_the_notebook(session):
    store = arms_notebook(
        ["rate = 1\nscale = 2\nold = 'gone soon'", "scale = 3\nmine = 'made meanwhile'", "double()"],
        a=("keep/a", "rate = 5\nscale = 20\ndel old\ndef double():\n    return rate * 2"),
        b=("keep/b", "rate = 99"),
    )
    executor = executor_for(store, session)
    await executor.run("m0")
    await executor.fork(["keep/a", "keep/b"])
    await asyncio.gather(*executor.submit(["a", "b", "m1"]))

    changed = await executor.adopt("keep/a")
    assert changed == {"bound": ["double", "rate", "scale"], "removed": ["old"], "overwritten": ["scale"]}
    await executor.drop(["keep/a", "keep/b"])
    assert {"double", "mine", "rate"} <= await names(session) and "old" not in await names(session)
    await executor.run("m2")
    assert text_of(store, "m2") == "10"

    store.apply([CellSource(id="m1", source="rate = 50")], "user")
    after = await executor.run("m1")
    assert after.changes.rebound == ["rate"] and after.changes.new == []  # the kept names are not "new"
    await executor.run("m2")
    assert text_of(store, "m2") == "100"  # the kept function reads the notebook's variables


async def test_a_change_in_place_is_reported_and_a_lost_arm_does_not_run(session):
    store = arms_notebook(["shared = [1]"], a=("leak/a", "shared.append(2)"), b=("leak/b", "shared = [0]"))
    executor = executor_for(store, session)
    await executor.run("m0")
    await executor.fork(["leak/a", "leak/b"])
    assert (await executor.run("b")).leaked == []
    assert (await executor.run("a")).leaked == ["shared"]  # objects are shared: the notebook's list grew

    await session.restart()
    executor.reset()
    lost = await executor.run("a")
    assert lost.status == "error" and lost.error["ename"] == "ArmVariablesGone"
    assert store.nb.cell("a").outputs[0]["ename"] == "ArmVariablesGone"
    assert (await executor.scratch("1", arm="leak/a")).error["ename"] == "ArmVariablesGone"


async def test_requests_that_overlap_all_get_their_reply(session):
    """Arms send many requests at once. A reply must not be left unread on the socket (it was, when a
    send on the socket used up the signal for a reply that was arriving)."""
    for number in range(40):
        group = f"many{number}"
        store = arms_notebook(
            ["crowd = [3, 1, 2]"], a=(f"{group}/a", "sum(crowd)"), b=(f"{group}/b", "len(crowd)")
        )
        executor = executor_for(store, session)
        await executor.run("m0")
        await executor.fork([f"{group}/a", f"{group}/b", f"{group}/c"])

        async def arm(name, run, group=group):
            await session.helper(f"variables({group + '/' + name!r})")
            await session.helper(f"fingerprints({group + '/' + name!r})")
            return await run()

        work = asyncio.gather(
            arm("a", lambda executor=executor: executor.run("a")),
            arm("b", lambda executor=executor: executor.run("b")),
            arm("c", lambda executor=executor, group=group: executor.scratch("max(crowd)", f"{group}/c")),
            session.helper("variables()"),
        )
        results = await asyncio.wait_for(work, 20)
        assert [result.status for result in results[:3]] == ["ok", "ok", "ok"], f"round {number}"
        await executor.drop([f"{group}/a", f"{group}/b", f"{group}/c"])
