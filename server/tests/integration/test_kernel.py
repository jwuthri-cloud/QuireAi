"""Real-kernel tests: one kernel for the module, started from this interpreter's path."""

import asyncio
import sys

import pytest
import pytest_asyncio

from quire.doc.model import Cell, Notebook
from quire.doc.store import NotebookStore
from quire.kernel.executor import Executor
from quire.kernel.interpreter import Interpreter
from quire.kernel.session import KernelSession

pytestmark = [pytest.mark.kernel, pytest.mark.asyncio(loop_scope="module")]


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def session(tmp_path_factory):
    states = []
    kernel = KernelSession(
        Interpreter(sys.executable, "builtin"), tmp_path_factory.mktemp("cwd"), states.append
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
