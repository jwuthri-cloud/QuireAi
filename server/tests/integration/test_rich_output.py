"""Rich output against a real kernel: results, `print`, logging and tracebacks drawn by rich."""

import ast
import asyncio
import re
import sys

import pytest
import pytest_asyncio

from quire import protocol as p
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook
from quire.doc.store import NotebookStore
from quire.hub import Connection, Hub
from quire.kernel.executor import Executor
from quire.kernel.interpreter import Interpreter
from quire.kernel.session import KernelSession

from .fakes import PLAIN_OUTPUT, QuietAgent

pytestmark = [pytest.mark.kernel, pytest.mark.asyncio(loop_scope="module")]

ESCAPE = "\x1b["
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    return _ANSI.sub("", text)


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def session(tmp_path_factory):
    kernel = KernelSession(
        Interpreter(sys.executable, "builtin"), tmp_path_factory.mktemp("cwd"), lambda state: None
    )
    await kernel.start()
    yield kernel
    await kernel.shutdown()


async def outputs_of(session: KernelSession, source: str) -> list[dict]:
    store = NotebookStore(Notebook(cells=[Cell(id="c0", kind="code", source=source)]))
    await Executor(store, session, on_change=lambda: None).run("c0")
    return store.nb.cell("c0").outputs


def stream(outputs: list[dict], name: str) -> str:
    return "".join(output["text"] for output in outputs if output.get("name") == name)


async def test_the_kernel_says_which_rich_it_uses(session):
    assert session.rich is not None and session.rich.startswith("rich ")
    assert session.rich.endswith("from the notebook's environment")  # this environment has rich


async def test_a_result_is_coloured_and_laid_out_to_the_width_of_the_page(session):
    session.columns = 100
    [result] = await outputs_of(session, '{"name": "ada", "sizes": [1, 2, 3]}')
    text = result["data"]["text/plain"]
    assert result["output_type"] == "execute_result" and ESCAPE in text
    assert plain(text) == "{'name': 'ada', 'sizes': [1, 2, 3]}"

    session.columns = 40
    value = {"alpha": list(range(12)), "beta": "x" * 30}
    [narrow] = await outputs_of(session, repr(value))
    lines = plain(narrow["data"]["text/plain"]).split("\n")
    assert len(lines) > 1 and max(map(len, lines)) <= 40
    assert ast.literal_eval("".join(lines)) == value  # the same value, on more lines
    session.columns = 100


async def test_a_long_list_printed_alone_stays_on_python_s_one_line(session):
    """Rich gives each item a line of its own: 200 lines for what Python writes on one."""
    numbers = list(range(200))
    printed = stream(await outputs_of(session, "print(list(range(200)))"), "stdout")
    assert ESCAPE in printed and plain(printed) == f"{numbers}\n"

    [result] = await outputs_of(session, "list(range(200))")  # as a result, IPython too writes 200 lines
    assert ast.literal_eval(plain(result["data"]["text/plain"])) == numbers


async def test_a_result_with_text_of_its_own_keeps_that_text(session):
    source = (
        'class Money:\n    def _repr_pretty_(self, printer, cycle):\n        printer.text("12 EUR")\nMoney()'
    )
    [result] = await outputs_of(session, source)
    assert plain(result["data"]["text/plain"]) == "12 EUR"


async def test_print_of_the_notebook_is_rich_and_keeps_its_text(session):
    outputs = await outputs_of(session, 'print({"a": [1, 2]}, "[INFO] ok :smile:", 3, sep=" | ", end="!\\n")')
    text = stream(outputs, "stdout")
    assert ESCAPE in text and plain(text) == "{'a': [1, 2]} | [INFO] ok :smile: | 3!\n"

    session.columns = 40
    value = {"alpha": list(range(12)), "beta": "x" * 30}
    alone = plain(stream(await outputs_of(session, f"print({value!r})"), "stdout"))
    assert alone.count("\n") > 1 and ast.literal_eval(alone) == value  # alone, a container is laid out
    session.columns = 100

    long_line = "word " * 60  # longer than the page is wide: a line of text is never cut in two
    assert plain(stream(await outputs_of(session, f"print({long_line!r})"), "stdout")) == long_line + "\n"


async def test_print_stays_python_s_own_where_rich_would_change_the_text(session):
    coloured = "\x1b[31mred\x1b[0m 5"
    assert stream(await outputs_of(session, f"print({coloured!r})"), "stdout") == coloured + "\n"
    outputs = await outputs_of(
        session, 'import sys, builtins\nprint("to a file 5", file=sys.stderr)\nbuiltins.print(7)'
    )
    assert stream(outputs, "stderr") == "to a file 5\n" and stream(outputs, "stdout") == "7\n"


async def test_print_is_not_one_of_the_notebook_s_variables(session):
    names = {variable["name"] for variable in (await session.helper("variables()"))["variables"]}
    assert "print" not in names


async def test_a_traceback_is_drawn_by_rich_and_is_still_an_error(session):
    session.columns = 90
    [error] = await outputs_of(session, "def ratio(x):\n    return 1 / x\n\nratio(0)")
    assert error["output_type"] == "error"
    assert (error["ename"], error["evalue"]) == ("ZeroDivisionError", "division by zero")
    lines = [plain(line) for line in error["traceback"]]
    text = "\n".join(lines)
    assert ESCAPE in "\n".join(error["traceback"])
    assert "return 1 / x" in text and "ZeroDivisionError: division by zero" in text
    assert "interactiveshell" not in text  # the shell's own frames are left out
    assert max(map(len, lines)) == 86  # the page puts an error in a padded box
    session.columns = 100


async def test_a_syntax_error_is_drawn_too(session):
    [error] = await outputs_of(session, "value = 1 2")
    assert error["output_type"] == "error" and error["ename"] == "SyntaxError"
    assert "SyntaxError" in plain("\n".join(error["traceback"]))


async def test_logging_is_rich_until_the_program_chooses_its_own_format(session):
    source = (
        "import logging\n"
        "logging.basicConfig(level=logging.INFO, force=True)\n"
        'logging.getLogger("demo").info("ready %s", 3)'
    )
    text = stream(await outputs_of(session, source), "stderr")
    assert ESCAPE in text
    assert re.fullmatch(r"\[\d\d:\d\d:\d\d\] INFO +ready 3 +In\[\d+\]:3\n", plain(text))

    source = (
        'logging.basicConfig(format="%(levelname)s|%(message)s", force=True)\nlogging.info("plain %s", 4)'
    )
    assert stream(await outputs_of(session, source), "stderr") == "INFO|plain 4\n"


async def test_an_arm_prints_with_rich_too(session):
    await session.helper("fork(['block/a'])", on_main=True)
    chunks: list[str] = []

    def collect(msg_type: str, message: dict) -> None:
        if msg_type == "stream":
            chunks.append(message["text"])

    await session.execute("print([1, 2])", on_iopub=collect, arm="block/a")
    await session.helper("drop(['block/a'])", on_main=True)
    assert ESCAPE in "".join(chunks) and plain("".join(chunks)) == "[1, 2]\n"


async def test_a_page_tells_its_width_and_sees_which_rich_is_used(tmp_path):
    cells = [Cell(id="c0", kind="code", source="1 / 0")]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    tab = Connection()
    room.join(tab)
    [run] = await room.run_cells(["c0"])  # starts the kernel
    await run
    assert room.runtime().kernel.rich.startswith("rich ")

    await room.handle(tab, p.ExecMessage(cells=["c0"], columns=50))
    while room.executor.running or room.executor.queued:
        await asyncio.sleep(0.05)
    [error] = room.store.nb.cell("c0").outputs
    assert max(len(plain(line)) for line in error["traceback"]) == 46
    await hub.close()


async def test_a_notebook_can_ask_for_plain_output(tmp_path):
    cells = [Cell(id="c0", kind="code", source="[1, 2]")]
    ipynb.write(tmp_path / "nb.ipynb", Notebook(cells=cells, metadata=PLAIN_OUTPUT), None)
    hub = Hub(tmp_path, lambda room: QuietAgent())
    room = hub.room("nb.ipynb")
    [run] = await room.run_cells(["c0"])
    await run
    assert room.store.nb.cell("c0").outputs[0]["data"]["text/plain"] == "[1, 2]"
    assert room.runtime().kernel.rich == "off for this notebook"
    await hub.close()
