"""Turning the kernel's completion and inspection replies into answers for the page."""

from quire import protocol as p
from quire.kernel import code_help
from quire.kernel.code_help import MAX_DOC_CHARS, completions


def test_ipython_matches_keep_their_kind_and_signature():
    reply = {
        "matches": ["fit", "fit_all", "frame"],
        "cursor_start": 6,
        "cursor_end": 7,
        "metadata": {
            "_jupyter_types_experimental": [
                {"start": 6, "end": 7, "text": "fit", "type": "function", "signature": "(data)"},
                {"start": 6, "end": 7, "text": "fit_all", "type": "<unknown>", "signature": ""},
                {"start": 2, "end": 7, "text": "frame", "type": "instance", "signature": ""},
            ]
        },
    }
    assert completions(reply) == (
        6,
        7,
        [p.Completion(text="fit", type="function", signature="(data)"), p.Completion(text="fit_all")],
    )


def test_matches_without_metadata_have_no_kind():
    reply = {"matches": ["%timeit", "%time"], "cursor_start": 0, "cursor_end": 3, "metadata": {}}
    assert completions(reply) == (0, 3, [p.Completion(text="%timeit"), p.Completion(text="%time")])


def test_a_long_docstring_is_cut_at_a_line_break():
    line = "\x1b[0;31mDocstring:\x1b[0m " + "x" * 70 + "\n"
    cut = code_help._cut(line * (MAX_DOC_CHARS // len(line) + 5))
    assert len(cut) <= MAX_DOC_CHARS + 2 and cut.endswith("\n…")
    assert all(row == line.rstrip("\n") for row in cut.split("\n")[:-1])


async def test_no_kernel_gives_an_empty_answer():
    completion = await code_help.answer(None, p.CompleteRequest(id=4, code="pri", cursor=3))
    assert completion == p.CompleteReply(id=4, start=3, end=3)
    docs = await code_help.answer(None, p.InspectRequest(id=5, code="print", cursor=5))
    assert docs == p.InspectReply(id=5)


class BusyKernel:
    """A kernel that runs a cell and has no subshell: a request would wait for the cell."""

    state = "busy"
    has_subshell = False

    async def query(self, *args, **kwargs):
        raise AssertionError("a busy kernel without a subshell is not asked")


async def test_a_busy_kernel_without_a_subshell_is_not_asked():
    reply = await code_help.answer(BusyKernel(), p.CompleteRequest(id=6, code="x.", cursor=2))  # type: ignore[arg-type]
    assert reply == p.CompleteReply(id=6, start=2, end=2)
