"""The widget store, fed iopub messages in the shape ipywidgets 8 sends them (widget protocol 2.1)."""

import base64
import json
from typing import Any

import pytest

from quire import protocol as p
from quire.kernel.widgets import MAX_CODE_BYTES, MAX_MESSAGE_BYTES, Values, WidgetStore

SLIDER = {
    "_model_module": "@jupyter-widgets/controls",
    "_model_module_version": "2.0.0",
    "_model_name": "IntSliderModel",
    "_view_module": "@jupyter-widgets/controls",
    "_view_module_version": "2.0.0",
    "_view_name": "IntSliderView",
    "value": 3,
    "max": 10,
    "layout": "IPY_MODEL_layout-1",
}
# The state an `anywidget.AnyWidget` opens with: anywidget sends `~<major>.<minor>.*` as the version.
ANYWIDGET = {
    "_model_module": "anywidget",
    "_model_module_version": "~0.11.*",
    "_model_name": "AnyModel",
    "_view_module": "anywidget",
    "_view_module_version": "~0.11.*",
    "_view_name": "AnyView",
    "_anywidget_id": "__main__.Counter",
    "_esm": "export default { render({ model, el }) { el.textContent = model.get('count'); } };",
    "_css": "",
    "count": 0,
}
OUTPUT = {
    "_model_module": "@jupyter-widgets/output",
    "_model_module_version": "1.0.0",
    "_model_name": "OutputModel",
    "_view_module": "@jupyter-widgets/output",
    "_view_module_version": "1.0.0",
    "_view_name": "OutputView",
    "msg_id": "",
    "outputs": [],
}


def message(msg_type: str, content: dict[str, Any], parent: str = "run-1", **extra: Any) -> dict[str, Any]:
    return {"msg_type": msg_type, "content": content, "parent_header": {"msg_id": parent}, **extra}


def comm_open(comm_id: str, state: dict[str, Any], *, version: str = "2.1.0", **extra: Any) -> dict[str, Any]:
    target = extra.pop("target", "jupyter.widget")
    paths = extra.pop("buffer_paths", [])
    content = {"comm_id": comm_id, "target_name": target, "data": {"state": state, "buffer_paths": paths}}
    return message("comm_open", content, metadata={"version": version}, **extra)


def comm_msg(comm_id: str, data: dict[str, Any], parent: str = "run-1", **extra: Any) -> dict[str, Any]:
    return message("comm_msg", {"comm_id": comm_id, "data": data}, parent, **extra)


def update(comm_id: str, state: dict[str, Any], parent: str = "run-1", **extra: Any) -> dict[str, Any]:
    data = {"method": extra.pop("method", "update"), "state": state, "buffer_paths": extra.pop("paths", [])}
    return comm_msg(comm_id, data, parent, **extra)


def stream(text: str, parent: str = "run-1", name: str = "stdout") -> dict[str, Any]:
    return message("stream", {"name": name, "text": text}, parent)


class Kernel:
    """Stands in for the kernel's shell channel: records what the store sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, msg_type: str, comm_id: str, data: dict[str, Any], buffers: list[bytes]) -> str:
        self.sent.append((msg_type, comm_id, data))
        return f"sync-{len(self.sent)}"


@pytest.fixture
def kernel() -> Kernel:
    return Kernel()


@pytest.fixture
def told() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store(kernel, told) -> WidgetStore:
    widgets = WidgetStore(kernel)
    widgets.subscribe(lambda sent: told.append(json.loads(sent.model_dump_json())))
    return widgets


def take_all(store: WidgetStore, *messages: dict[str, Any]) -> list[bool]:
    return [store.take(one) for one in messages]


def outputs_of(store: WidgetStore, comm_id: str = "out") -> list[dict[str, Any]]:
    return store.models[comm_id].state["outputs"]


# ---------------------------------------------------------------- the models


def test_open_update_and_close_keep_the_latest_state_and_tell_the_pages(store, told):
    assert take_all(
        store,
        comm_open("slider", SLIDER),
        update("slider", {"value": 7}),
        comm_msg("slider", {"method": "custom", "content": {"do": "focus"}}),
    ) == [True, True, True]
    assert store.models["slider"].state == {**SLIDER, "value": 7}
    assert [sent["t"] for sent in told] == ["widget.open", "widget.update", "widget.custom"]
    assert told[0]["model"] == {"id": "slider", "state": SLIDER, "buffer_paths": [], "buffers": []}
    assert (told[1]["comm"], told[1]["state"], told[1]["echo"]) == ("slider", {"value": 7}, None)
    assert told[2]["content"] == {"do": "focus"}  # an event, not state: it is passed on and not kept

    assert [model.id for model in store.snapshot()] == ["slider"]
    assert store.snapshot()[0].state["value"] == 7

    store.take(message("comm_close", {"comm_id": "slider", "data": {}}))
    assert store.models == {} and told[-1] == {"t": "widget.close", "comm": "slider"}
    assert list(store.closed) == ["slider"]  # a page that opens later shows nothing in its place
    store.take(update("slider", {"value": 8}))  # late news of a closed model changes nothing
    assert store.models == {} and told[-1]["t"] == "widget.close"


def test_binary_values_travel_in_base64_and_go_with_the_key_they_belong_to(store, told):
    image = {**SLIDER, "_model_name": "ImageModel", "format": "png"}
    store.take(
        comm_open("image", image, buffer_paths=[["value"], ["thumb", "data"]], buffers=[b"\x89PNG", b"t"])
    )
    wire = told[0]["model"]
    assert wire["buffer_paths"] == [["value"], ["thumb", "data"]]
    assert [base64.b64decode(buffer) for buffer in wire["buffers"]] == [b"\x89PNG", b"t"]

    store.take(
        update("image", {"value": None, "format": "gif"}, paths=[["value"]], buffers=[memoryview(b"GIF8")])
    )
    model = store.models["image"]
    assert (model.buffer_paths, model.buffers) == ([["thumb", "data"], ["value"]], [b"t", b"GIF8"])
    assert base64.b64decode(told[1]["buffers"][0]) == b"GIF8"

    store.take(update("image", {"value": "now text"}))  # the key's old binary value goes with it
    assert (model.buffer_paths, model.buffers) == ([["thumb", "data"]], [b"t"])
    late = store.snapshot()[0]
    assert late.state["value"] == "now text" and late.buffers == [base64.b64encode(b"t").decode()]


def test_a_comm_of_another_library_is_closed_and_a_wrong_protocol_version_is_refused(store, kernel, told):
    store.take(comm_open("plot", {}, target="matplotlib"))
    assert kernel.sent == [("comm_close", "plot", {})]  # the kernel learns that nobody listens
    store.take(comm_open("old", SLIDER, version="1.1.0"))
    store.take(comm_open("bare", SLIDER, version=""))
    assert store.models == {}
    assert [sent["t"] for sent in told] == ["error", "error"]
    assert "version 1.1.0" in told[0]["message"] and "version unknown" in told[1]["message"]
    assert take_all(store, update("plot", {"value": 1}), update("old", {"value": 1})) == [True, True]
    assert store.models == {} and len(told) == 2  # their later messages are comm messages, and are dropped


def test_a_message_over_the_size_limit_is_dropped_with_a_notice(store, told):
    big = b"x" * (MAX_MESSAGE_BYTES + 1)
    store.take(comm_open("huge", SLIDER, buffer_paths=[["value"]], buffers=[big]))
    assert store.models == {} and told[0]["t"] == "error"
    assert "A widget is 5.0 MB, over the limit of 5 MB" in told[0]["message"]

    store.take(comm_open("slider", SLIDER))
    store.take(update("slider", {"description": "x" * MAX_MESSAGE_BYTES}))
    store.take(comm_msg("slider", {"method": "custom", "content": {}}, buffers=[big]))
    assert store.models["slider"].state == SLIDER
    assert [sent["t"] for sent in told] == ["error", "widget.open", "error", "error"]
    assert "A widget update is 5.0 MB" in told[2]["message"]


def test_an_anywidgets_front_end_code_has_a_limit_of_its_own(store, told):
    """Plotly's FigureWidget brings plotly.js in `_esm`: over 5 MB. Only the rest of the message counts
    against the limit of a message; the code has a larger one."""
    plotly_sized = "x" * (MAX_MESSAGE_BYTES + 1)
    store.take(comm_open("plot", {**ANYWIDGET, "_esm": plotly_sized, "_css": "button { color: red; }"}))
    assert store.models["plot"].state["_esm"] == plotly_sized and told[0]["t"] == "widget.open"
    store.take(update("plot", {"_esm": plotly_sized + "y"}))  # anywidget's hot reload: new code
    assert store.models["plot"].state["_esm"] == plotly_sized + "y"

    # The rest of an anywidget's message keeps the limit of a message.
    store.take(update("plot", {"data": plotly_sized}))
    assert "A widget update is 5.0 MB, over the limit of 5 MB" in told[-1]["message"]
    # Code over its own limit is refused, and says which limit.
    store.take(comm_open("huge", {**ANYWIDGET, "_esm": "x" * (MAX_CODE_BYTES + 1)}))
    assert "huge" not in store.models
    assert "A widget's front-end code is 20.0 MB, over the limit of 20 MB" in told[-1]["message"]
    # Another library's model gets no such room, whatever its keys are called.
    store.take(comm_open("other", {**SLIDER, "_esm": plotly_sized}))
    assert "other" not in store.models and "A widget is 5.0 MB" in told[-1]["message"]
    assert [sent["t"] for sent in told] == ["widget.open", "widget.update", "error", "error", "error"]


def test_a_message_that_is_not_a_widget_message_is_dropped_with_a_notice(store, told):
    """A cell can send anything on a `jupyter.widget` comm. The store must go on: it reads every message
    of the kernel."""
    opened = {"comm_id": "empty", "target_name": "jupyter.widget", "data": {}}
    assert take_all(
        store,
        message("comm_open", opened, metadata={"version": "2.1.0"}),
        comm_open("no-buffer", SLIDER, buffer_paths=[["value"]]),
        comm_open("no-path", SLIDER, buffer_paths=[[]], buffers=[b"x"]),
    ) == [True, True, True]
    assert store.models == {} and [sent["t"] for sent in told] == ["error", "error", "error"]
    assert told[0]["message"] == "A widget message was dropped: its `state` is not what a widget sends."
    assert "names 1 binary values and carries 0" in told[1]["message"]
    assert "`buffer_paths.0`" in told[2]["message"]

    store.take(comm_open("slider", SLIDER))
    for data in ({"method": "update"}, {"method": "update", "state": [1]}, [1, 2]):
        assert store.take(comm_msg("slider", data)) is True
    assert store.models["slider"].state == SLIDER and len(told) == 7

    store.take(comm_open("out", {**OUTPUT, "outputs": "not a list", "msg_id": "run-1"}))
    assert store.take(stream("captured by a broken Output model")) is True
    assert "`outputs` of an Output widget" in told[-1]["message"]
    store.take(update("out", {"msg_id": 7}))  # not the id of a request: nothing is captured
    assert store.take(stream("to the cell")) is False


def test_a_restart_clears_every_model_and_says_so_once(store, told):
    take_all(store, comm_open("slider", SLIDER), comm_open("out", OUTPUT), update("out", {"msg_id": "run-1"}))
    store.clear()
    assert store.models == {} and store.snapshot() == []
    assert told[-1] == {"t": "widget.clear"}
    assert store.take(stream("after the restart")) is False  # nothing captures any more
    store.clear()
    assert [sent["t"] for sent in told].count("widget.clear") == 1

    # Closed models count too: the pages show nothing for them, and must now say that the kernel is gone.
    take_all(store, comm_open("bar", SLIDER), message("comm_close", {"comm_id": "bar", "data": {}}))
    store.clear()
    assert store.closed == {} and [sent["t"] for sent in told].count("widget.clear") == 2


# ---------------------------------------------------------------- changes made on a page


def test_a_change_from_a_page_goes_to_every_page_with_its_id_and_the_kernels_echo_is_not_news(store, told):
    store.take(comm_open("slider", SLIDER))
    store.from_page("slider", Values({"value": 5}), echo="tab-a-1")
    assert store.models["slider"].state["value"] == 5
    assert told[-1] == {
        "t": "widget.update",
        "comm": "slider",
        "state": {"value": 5},
        "buffer_paths": [],
        "buffers": [],
        "echo": "tab-a-1",
    }
    store.take(update("slider", {"value": 5}, "comm-msg-1", method="echo_update"))
    assert len(told) == 2  # ipywidgets 8 echoes what it got: the pages have it already


def test_the_kernels_echo_is_sent_on_when_the_kernel_changed_the_value_in_between(store, told):
    """A running cell moves the slider while the user drags it. The kernel handles the user's value
    last, so that value is the truth: its echo puts the store and the pages right."""
    store.take(comm_open("slider", SLIDER))
    store.from_page("slider", Values({"value": 9}), echo="tab-a-1")
    store.take(update("slider", {"value": 4}))  # the cell's own change, made before the kernel saw the 9
    assert store.models["slider"].state["value"] == 4
    store.take(update("slider", {"value": 9}, "comm-msg-1", method="echo_update"))
    assert store.models["slider"].state["value"] == 9
    assert (told[-1]["state"], told[-1]["echo"]) == ({"value": 9}, None)


def test_binary_values_from_a_page_are_compared_with_the_echo(store, told):
    store.take(comm_open("upload", {**SLIDER, "_model_name": "FileUploadModel", "value": []}))
    store.from_page(
        "upload", Values({"value": [{"name": "a.txt"}]}, [["value", 0, "content"]], [b"abc"]), "m1"
    )
    same = update(
        "upload", {"value": [{"name": "a.txt"}]}, method="echo_update", paths=[["value", 0, "content"]]
    )
    store.take({**same, "buffers": [b"abc"]})
    assert len(told) == 2
    store.take({**same, "buffers": [b"abd"]})
    assert len(told) == 3 and store.models["upload"].buffers == [b"abd"]


# ---------------------------------------------------------------- the Output widget


def capturing(store: WidgetStore, request: str = "run-1") -> None:
    """An Output model, inside `with out:` during `request`."""
    take_all(store, comm_open("out", OUTPUT, parent=request), update("out", {"msg_id": request}, request))


def test_output_of_the_captured_request_goes_to_the_model_and_not_to_the_cell(store, kernel, told):
    capturing(store)
    assert (
        take_all(
            store,
            stream("a"),
            stream("b\n"),
            stream("oops\n", name="stderr"),
            message("display_data", {"data": {"text/plain": "<Figure>"}, "metadata": {}, "transient": {}}),
            message("execute_result", {"data": {"text/plain": "42"}, "metadata": {}, "execution_count": 3}),
            message(
                "error", {"ename": "ValueError", "evalue": "no", "traceback": ["Traceback", "ValueError: no"]}
            ),
        )
        == [True] * 6
    )
    assert outputs_of(store) == [
        {"output_type": "stream", "name": "stdout", "text": "ab\n"},
        {"output_type": "stream", "name": "stderr", "text": "oops\n"},
        {"output_type": "display_data", "data": {"text/plain": "<Figure>"}, "metadata": {}},
        {"output_type": "execute_result", "data": {"text/plain": "42"}, "metadata": {}, "execution_count": 3},
        {
            "output_type": "error",
            "ename": "ValueError",
            "evalue": "no",
            "traceback": ["Traceback", "ValueError: no"],
        },
    ]
    # What is not an output, and the output of other requests, stays with the request.
    assert (
        take_all(
            store,
            message("status", {"execution_state": "busy"}),
            message("execute_input", {"code": "x", "execution_count": 3}),
            message("update_display_data", {"data": {}, "metadata": {}, "transient": {"display_id": "d"}}),
            stream("another cell", parent="run-2"),
        )
        == [False] * 4
    )

    assert (
        store.pending
        and kernel.sent == []
        and [sent["t"] for sent in told] == ["widget.open", "widget.update"]
    )
    store.flush()
    assert not store.pending
    assert (told[-1]["t"], told[-1]["comm"], told[-1]["state"]) == (
        "widget.update",
        "out",
        {"outputs": outputs_of(store)},
    )
    # The front end owns `outputs`: the kernel is sent the same list.
    sync = {"method": "update", "state": {"outputs": outputs_of(store)}, "buffer_paths": []}
    assert kernel.sent == [("comm_msg", "out", sync)]
    store.flush()
    assert len(kernel.sent) == 1  # nothing new: nothing sent


def test_leaving_the_with_block_sends_what_was_captured_first_and_ends_the_capture(store, kernel, told):
    capturing(store)
    store.take(stream("inside\n"))
    store.take(update("out", {"msg_id": ""}))
    assert [(sent["t"], sent["state"]) for sent in told[-2:]] == [
        ("widget.update", {"outputs": [{"output_type": "stream", "name": "stdout", "text": "inside\n"}]}),
        ("widget.update", {"msg_id": ""}),
    ]
    assert len(kernel.sent) == 1 and not store.pending
    assert store.take(stream("after\n")) is False
    assert [output["text"] for output in outputs_of(store)] == ["inside\n"]


def test_interact_redraws_with_clear_output_wait_for_each_change_of_a_control(store, kernel, told):
    """`interact` runs the function inside `with out:` after `clear_output(wait=True)`. The first run
    belongs to the cell's request; each later one to the comm message that carried the new value."""
    capturing(store)
    take_all(store, message("clear_output", {"wait": True}), stream("f(3)\n"), update("out", {"msg_id": ""}))
    assert [output["text"] for output in outputs_of(store)] == ["f(3)\n"]

    store.take(update("out", {"msg_id": "comm-msg-1"}, "comm-msg-1"))
    assert store.take(message("clear_output", {"wait": True}, "comm-msg-1"))
    assert [output["text"] for output in outputs_of(store)] == [
        "f(3)\n"
    ]  # kept until the next output: no flicker
    assert store.take(stream("f(4)\n", "comm-msg-1"))
    assert [output["text"] for output in outputs_of(store)] == ["f(4)\n"]
    store.take(update("out", {"msg_id": ""}, "comm-msg-1"))
    assert told[-2]["state"] == {"outputs": [{"output_type": "stream", "name": "stdout", "text": "f(4)\n"}]}
    assert [sent[2]["state"]["outputs"][0]["text"] for sent in kernel.sent] == ["f(3)\n", "f(4)\n"]

    store.take(update("out", {"msg_id": "comm-msg-2"}, "comm-msg-2"))
    store.take(message("clear_output", {"wait": False}, "comm-msg-2"))
    assert outputs_of(store) == []  # without `wait` the outputs go at once
    store.flush()
    assert kernel.sent[-1][2]["state"] == {"outputs": []}


def test_text_progress_in_an_output_widget_resolves_carriage_returns_like_a_cell(store):
    capturing(store)
    take_all(store, stream("epoch 1\n"), stream("10%\r"), stream("50%\r"), stream("100%\n"), stream("done"))
    assert outputs_of(store) == [{"output_type": "stream", "name": "stdout", "text": "epoch 1\n100%\ndone"}]


def test_nested_captures_give_the_output_to_the_innermost_model(store):
    take_all(
        store,
        comm_open("outer", OUTPUT),
        comm_open("inner", OUTPUT),
        update("outer", {"msg_id": "run-1"}),
        stream("outer 1\n"),
        update("inner", {"msg_id": "run-1"}),
        stream("inner\n"),
        update("inner", {"msg_id": ""}),
        stream("outer 2\n"),
        update("outer", {"msg_id": ""}),
    )
    assert [output["text"] for output in outputs_of(store, "outer")] == ["outer 1\nouter 2\n"]
    assert [output["text"] for output in outputs_of(store, "inner")] == ["inner\n"]
    assert store.take(stream("in the cell\n")) is False


def test_the_echo_of_an_older_sync_does_not_take_newer_outputs_back(store, kernel, told):
    capturing(store)
    store.take(stream("a\n"))
    store.flush()  # sync-1 carries ["a\n"]
    store.take(stream("b\n"))
    store.flush()  # sync-2 carries ["a\nb\n"]
    before = len(told)
    first = {"outputs": [{"output_type": "stream", "name": "stdout", "text": "a\n"}]}
    store.take(update("out", first, "sync-1", method="echo_update"))
    assert [output["text"] for output in outputs_of(store)] == ["a\nb\n"]
    store.take(update("out", {"outputs": outputs_of(store)}, "sync-2", method="echo_update"))
    assert len(told) == before  # the echo of the last sync says what the store holds: no news
    store.take(stream("c\n"))  # and the capture goes on in the same stream output
    assert [output["text"] for output in outputs_of(store)] == ["a\nb\nc\n"]


def test_an_echo_that_arrives_while_more_output_waits_is_not_applied(store):
    capturing(store)
    store.take(stream("a\n"))
    store.flush()
    store.take(stream("b\n"))  # captured, not sent yet
    echoed = {"outputs": [{"output_type": "stream", "name": "stdout", "text": "a\n"}]}
    store.take(update("out", echoed, "sync-1", method="echo_update"))
    assert [output["text"] for output in outputs_of(store)] == ["a\nb\n"]


def test_outputs_set_by_the_kernel_replace_the_captured_ones_and_the_capture_goes_on(store, kernel, told):
    """`out.append_stdout(...)` and `out.outputs = ()` change `outputs` in the kernel."""
    capturing(store)
    store.take(stream("captured\n"))
    appended = [
        {"output_type": "stream", "name": "stdout", "text": "captured\n"},
        {"output_type": "stream", "name": "stdout", "text": "appended\n"},
    ]
    store.take(update("out", {"outputs": appended}))
    # The captured line is sent before the kernel's own list is applied: the pages get the kernel's order.
    assert [sent["state"]["outputs"] for sent in told[-2:]] == [appended[:1], appended]
    store.take(stream("more\n"))
    assert [output["text"] for output in outputs_of(store)] == ["captured\n", "appended\n", "more\n"]
    store.take(update("out", {"outputs": []}))
    store.take(stream("fresh\n"))
    assert [output["text"] for output in outputs_of(store)] == ["fresh\n"]


def test_a_closed_output_model_stops_capturing(store, told):
    capturing(store)
    store.take(stream("kept until the close\n"))
    store.take(message("comm_close", {"comm_id": "out", "data": {}}))
    assert [sent["t"] for sent in told[-2:]] == ["widget.update", "widget.close"]
    assert store.take(stream("to the cell\n")) is False and not store.pending


def test_captured_output_over_the_size_limit_is_dropped_with_a_notice(store, kernel, told):
    capturing(store)
    store.take(stream("x" * (MAX_MESSAGE_BYTES + 1)))
    store.flush()
    assert outputs_of(store) == []
    assert [sent["t"] for sent in told[-2:]] == ["error", "widget.update"]
    assert "The output in an Output widget is 5.0 MB" in told[-2]["message"]
    assert told[-1]["state"] == {"outputs": []} and kernel.sent[-1][2]["state"] == {"outputs": []}
    store.take(stream("small\n"))
    assert [output["text"] for output in outputs_of(store)] == ["small\n"]


def test_a_page_that_opens_gets_the_captured_outputs_that_were_not_sent_yet(store, kernel):
    capturing(store)
    store.take(stream("just printed\n"))
    late = {model.id: model for model in store.snapshot()}
    assert late["out"].state["outputs"][0]["text"] == "just printed\n"
    assert not store.pending and len(kernel.sent) == 1


# ---------------------------------------------------------------- the protocol


def test_widget_messages_round_trip_through_the_protocol():
    change = p.CLIENT_MESSAGE.validate_json(
        '{"t": "widget.msg", "id": "m1", "comm": "s", "data": {"method": "update", "state": {"value": 5}}}'
    )
    assert isinstance(change, p.WidgetMessage) and isinstance(change.data, p.WidgetStateChange)
    assert (change.data.state, change.data.buffer_paths, change.buffers) == ({"value": 5}, [], [])
    assert p.CLIENT_MESSAGE.validate_json(change.model_dump_json()) == change

    click = p.WidgetMessage(id="m2", comm="button", data=p.WidgetEvent(content={"event": "click"}))
    assert json.loads(click.model_dump_json())["data"] == {"method": "custom", "content": {"event": "click"}}
    assert p.CLIENT_MESSAGE.validate_json(click.model_dump_json()) == click

    binary = {"method": "update", "state": {"value": [{}]}, "buffer_paths": [["value", 0, "content"]]}
    upload = p.CLIENT_MESSAGE.validate_python(
        {"t": "widget.msg", "id": "m3", "comm": "upload", "data": binary, "buffers": ["YWJj"]}
    )
    assert upload.data.buffer_paths == [["value", 0, "content"]] and upload.buffers == ["YWJj"]

    for bad in ({"method": "request_state"}, {"method": "update"}, {"state": {}}):
        with pytest.raises(ValueError):
            p.CLIENT_MESSAGE.validate_python({"t": "widget.msg", "id": "m", "comm": "c", "data": bad})

    model = p.WidgetState(id="slider", state=SLIDER, buffer_paths=[["value"]], buffers=["YWJj"])
    snapshot = p.Snapshot(
        conn="c",
        rev=0,
        path="nb.ipynb",
        cells=[],
        runtime=p.Runtime(),
        agent=p.AgentState(),
        turns=[],
        widgets=[model],
    )
    assert json.loads(snapshot.model_dump_json())["widgets"] == [
        {"id": "slider", "state": SLIDER, "buffer_paths": [["value"]], "buffers": ["YWJj"]}
    ]
    assert json.loads(p.WidgetUpdate(comm="slider", state={"value": 1}).model_dump_json()) == {
        "t": "widget.update",
        "comm": "slider",
        "state": {"value": 1},
        "buffer_paths": [],
        "buffers": [],
        "echo": None,
    }
    assert json.loads(p.WidgetIdle(id="m1").model_dump_json()) == {"t": "widget.idle", "id": "m1"}
