"""The widget models of one kernel (ipywidgets), kept on the server.

The kernel makes a model with `comm_open`, changes it with `comm_msg` and ends it with `comm_close`.
The store folds these into the latest state of every model and tells its listeners about each change:
every open page follows, and a page that opens later starts from the whole set.

The store is also the front end of the Output widget (`interact`, `with out:`). While an Output model's
`msg_id` names a request, what the kernel prints for that request belongs in the model's `outputs`, not
in the cell. The store takes those messages, reduces them with the rules of a cell's outputs, and sends
`outputs` to the pages and back to the kernel, as the widget protocol asks of a front end.
"""

import base64
import json
from collections.abc import Callable, Container
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from .. import protocol as p
from ..doc.model import Cell, Notebook
from ..doc.ops import apply
from .outputs import CellOutputs, DisplayRegistry

WIDGET_TARGET = "jupyter.widget"
PROTOCOL_MAJOR = "2"  # of the widget messages: ipywidgets 7 speaks 2.0, ipywidgets 8 speaks 2.1
OUTPUT_MODEL = ("@jupyter-widgets/output", "OutputModel")
MAX_MESSAGE_BYTES = 5 * 1024 * 1024
# An anywidget brings its front-end code in its state, as text: `_esm`, `_css`. Plotly's FigureWidget
# brings all of plotly.js, over 5 MB. That code comes to a page once, when the model opens (and when it
# is replaced), not with each change of a value: so it has a limit of its own, and the rest of the
# message keeps the one above.
ANYWIDGET_MODULE = "anywidget"
CODE_KEYS = ("_esm", "_css")
MAX_CODE_BYTES = 20 * 1024 * 1024
COMM_MESSAGES = ("comm_open", "comm_msg", "comm_close")
CAPTURED = ("stream", "display_data", "execute_result", "error", "clear_output")

# Sends a comm message to the kernel: (message type, comm id, data, buffers) -> the id of the message.
SendComm = Callable[[str, str, dict[str, Any], list[bytes]], str]


def message_size(data: Any, buffers: list[bytes]) -> int:
    """The bytes of a comm message: its JSON text and its binary buffers."""
    return len(json.dumps(data, separators=(",", ":"))) + sum(len(buffer) for buffer in buffers)


def code_size(data: Any) -> int:
    """The bytes of an anywidget's front-end code in the data of a comm message, as JSON text."""
    state = data.get("state") if isinstance(data, dict) else None
    if not isinstance(state, dict):
        return 0
    return sum(len(json.dumps(state[key])) for key in CODE_KEYS if isinstance(state.get(key), str))


def too_large(what: str, size: int, limit: int = MAX_MESSAGE_BYTES) -> str:
    megabytes = limit // (1024 * 1024)
    return f"{what} is {size / (1024 * 1024):.1f} MB, over the limit of {megabytes} MB: it was dropped."


def _encoded(buffers: list[bytes]) -> list[str]:
    return [base64.b64encode(buffer).decode("ascii") for buffer in buffers]


class Malformed(ValueError):
    """A message does not have the shape of a widget message. A kernel can send anything on a comm."""


@dataclass
class Values:
    """The state of a widget model, or some keys of it. Binary values are not in `state`: `buffers[i]`
    belongs at `buffer_paths[i]`, a path that starts with a key of the state."""

    state: dict[str, Any]
    buffer_paths: list[p.BufferPath] = field(default_factory=list)
    buffers: list[bytes] = field(default_factory=list)

    @classmethod
    def of(cls, data: Any, buffers: list[bytes]) -> "Values":
        """From the data of a `comm_open` or of an update. Raises Malformed."""
        try:
            read = p.WidgetValues.model_validate(data)
        except ValidationError as error:
            where = ".".join(str(part) for part in error.errors()[0]["loc"]) or "data"
            raise Malformed(f"its `{where}` is not what a widget sends") from None
        if len(read.buffer_paths) != len(buffers):
            raise Malformed(f"it names {len(read.buffer_paths)} binary values and carries {len(buffers)}")
        return cls(read.state, read.buffer_paths, buffers)

    def _binary(self, keys: Container[str]) -> dict[tuple[str | int, ...], bytes]:
        pairs = zip(self.buffer_paths, self.buffers, strict=True)
        return {tuple(path): buffer for path, buffer in pairs if path[0] in keys}

    def holds(self, change: "Values") -> bool:
        """True when the keys of `change` have its values here already."""
        same = all(key in self.state and self.state[key] == value for key, value in change.state.items())
        return same and self._binary(change.state) == change._binary(change.state)

    def merge(self, change: "Values") -> None:
        """Takes the values of `change`. The binary values of a key go with its old value."""
        pairs = zip(self.buffer_paths, self.buffers, strict=True)
        kept = [(path, buffer) for path, buffer in pairs if path[0] not in change.state]
        self.state.update(change.state)
        self.buffer_paths = [path for path, _ in kept] + change.buffer_paths
        self.buffers = [buffer for _, buffer in kept] + change.buffers

    @property
    def is_output(self) -> bool:
        return (self.state.get("_model_module"), self.state.get("_model_name")) == OUTPUT_MODEL

    @property
    def is_anywidget(self) -> bool:
        return self.state.get("_model_module") == ANYWIDGET_MODULE


@dataclass
class _Capture:
    """The outputs of one Output model, reduced like the outputs of a cell."""

    nb: Notebook  # one cell: it holds the outputs
    reducer: CellOutputs

    @property
    def outputs(self) -> list[dict[str, Any]]:
        return self.nb.cells[0].outputs


class WidgetStore:
    def __init__(self, send: SendComm) -> None:
        self.models: dict[str, Values] = {}
        # The models the kernel closed itself (a finished progress bar that is not kept). Their place on
        # a page is empty: that is not the same as a model whose kernel is gone.
        self.closed: dict[str, None] = {}
        self._send = send
        self._listeners: list[Callable[[BaseModel], None]] = []
        # Request id -> the Output models that capture its output. They nest: the last one gets it.
        self._takers: dict[str, list[str]] = {}
        self._captures: dict[str, _Capture] = {}  # by Output model
        # The Output models whose captured outputs were not sent yet, in the order they changed.
        self._unsent: dict[str, None] = {}
        # Output model -> the id of the last message that sent its outputs to the kernel.
        self._synced: dict[str, str] = {}

    def subscribe(self, listener: Callable[[BaseModel], None]) -> None:
        """`listener` gets every change as a message for the pages (quire.protocol), notices included."""
        self._listeners.append(listener)

    def _tell(self, message: BaseModel) -> None:
        for listener in list(self._listeners):
            listener(message)

    def snapshot(self) -> list[p.WidgetState]:
        """Every live model, for a page that opens now."""
        self.flush()
        return [self._wire(comm_id) for comm_id in self.models]

    def _wire(self, comm_id: str) -> p.WidgetState:
        model = self.models[comm_id]
        return p.WidgetState(
            id=comm_id, state=model.state, buffer_paths=model.buffer_paths, buffers=_encoded(model.buffers)
        )

    def clear(self) -> None:
        """Call when the kernel restarts or ends: its models are gone."""
        had_models = bool(self.models or self.closed)
        self.models = {}
        self.closed = {}
        self._takers = {}
        self._captures = {}
        self._unsent = {}
        self._synced = {}
        if had_models:
            self._tell(p.WidgetsCleared())

    # ---- from the kernel ----
    def take(self, message: dict[str, Any]) -> bool:
        """Takes one iopub message if it is the store's: a comm message, or an output that an Output model
        captures. False: the message belongs to the request that caused it."""
        msg_type, content = message["msg_type"], message["content"]
        parent_id = message["parent_header"].get("msg_id", "")
        try:
            if msg_type in COMM_MESSAGES:
                self._comm(message, parent_id)
                return True
            takers = self._takers.get(parent_id)
            if not takers or msg_type not in CAPTURED:
                return False
            self._capture(takers[-1], msg_type, content)
        except Malformed as error:
            self._tell(p.ErrorMessage(message=f"A widget message was dropped: {error}."))
        return True

    def _comm(self, message: dict[str, Any], parent_id: str) -> None:
        msg_type, content = message["msg_type"], message["content"]
        comm_id = content["comm_id"]
        buffers = [bytes(buffer) for buffer in message.get("buffers", [])]
        if msg_type == "comm_open":
            self._open(comm_id, content, buffers, str(message.get("metadata", {}).get("version", "")))
        elif comm_id in self.models:  # else: the comm was refused when it opened
            self.flush(comm_id)  # what the model captured before this message comes before it
            if msg_type == "comm_close":
                self._forget(comm_id)
                del self.models[comm_id]
                self.closed[comm_id] = None
                self._tell(p.WidgetClose(comm=comm_id))
            else:
                self._message(comm_id, content["data"], buffers, parent_id)

    def _open(self, comm_id: str, content: dict[str, Any], buffers: list[bytes], version: str) -> None:
        if content.get("target_name") != WIDGET_TARGET:
            # No page can answer a comm of another library. The protocol asks a front end to say so.
            self._send("comm_close", comm_id, {}, [])
            return
        if version.split(".")[0] != PROTOCOL_MAJOR:
            self._tell(
                p.ErrorMessage(
                    message=f"A widget speaks version {version or 'unknown'} of the widget protocol. "
                    f"Quire understands version {PROTOCOL_MAJOR}: the widget is not shown."
                )
            )
            return
        model = Values.of(content["data"], buffers)
        if self._refused("A widget", content["data"], buffers, anywidget=model.is_anywidget):
            return
        self.models[comm_id] = model
        self._follow(comm_id)
        self._tell(p.WidgetOpen(model=self._wire(comm_id)))

    def _message(self, comm_id: str, data: Any, buffers: list[bytes], parent_id: str) -> None:
        if not isinstance(data, dict):
            raise Malformed("its data is not an object")
        method = data.get("method")
        if method not in ("update", "echo_update", "custom"):
            return  # `request_state` and the like are questions to a kernel, not news from one
        if self._refused("A widget update", data, buffers, anywidget=self.models[comm_id].is_anywidget):
            return
        if method == "custom":
            self._tell(p.WidgetCustom(comm=comm_id, content=data.get("content"), buffers=_encoded(buffers)))
            return
        change = Values.of(data, buffers)
        if method == "echo_update":
            if "outputs" in change.state and comm_id in self._synced:
                if self._synced[comm_id] == parent_id and comm_id not in self._unsent:
                    del self._synced[comm_id]
                else:  # the echo of an older message of ours: the outputs here are newer
                    del change.state["outputs"]
            # An echo is what a page sent, and the pages have it. It is news only if the store differs:
            # the kernel had changed the value in between, and now took the page's value.
            if self.models[comm_id].holds(change):
                return
        self._set(comm_id, change, echo=None)

    def _refused(self, what: str, data: Any, buffers: list[bytes], *, anywidget: bool) -> bool:
        """True when a message from the kernel is too large: the pages are told, and it is dropped.
        An anywidget's front-end code counts against its own limit."""
        code = code_size(data) if anywidget else 0
        size = message_size(data, buffers) - code
        if size > MAX_MESSAGE_BYTES:
            self._tell(p.ErrorMessage(message=too_large(what, size)))
        elif code > MAX_CODE_BYTES:
            self._tell(p.ErrorMessage(message=too_large("A widget's front-end code", code, MAX_CODE_BYTES)))
        else:
            return False
        return True

    def _set(self, comm_id: str, change: Values, *, echo: str | None) -> None:
        self.models[comm_id].merge(change)
        if "outputs" in change.state:
            self._captures.pop(comm_id, None)  # set from outside: the next capture starts from these
        if "msg_id" in change.state:
            self._follow(comm_id)
        self._tell(
            p.WidgetUpdate(
                comm=comm_id,
                state=change.state,
                buffer_paths=change.buffer_paths,
                buffers=_encoded(change.buffers),
                echo=echo,
            )
        )

    # ---- from a page ----
    def from_page(self, comm_id: str, change: Values, echo: str) -> None:
        """A page changed a model. Every page is told, the sender too: the order of these messages is the
        order in which the pages' changes count, so two pages that change one control end up the same."""
        self.flush(comm_id)
        self._set(comm_id, change, echo=echo)

    # ---- the Output widget ----
    def _release(self, comm_id: str) -> None:
        """The model captures no request any more."""
        for request, takers in list(self._takers.items()):
            if comm_id in takers:
                takers.remove(comm_id)
                if not takers:
                    del self._takers[request]

    def _forget(self, comm_id: str) -> None:
        self._release(comm_id)
        self._captures.pop(comm_id, None)
        self._unsent.pop(comm_id, None)
        self._synced.pop(comm_id, None)

    def _follow(self, comm_id: str) -> None:
        """Reads an Output model's `msg_id`: the request whose output it captures from now on, if any."""
        model = self.models[comm_id]
        if not model.is_output:
            return
        self._release(comm_id)
        request = model.state.get("msg_id")
        if isinstance(request, str) and request:
            self._takers.setdefault(request, []).append(comm_id)

    def _capture(self, comm_id: str, msg_type: str, content: dict[str, Any]) -> None:
        model = self.models[comm_id]
        capture = self._captures.get(comm_id)
        if capture is None:
            outputs = model.state.get("outputs", [])
            if not (isinstance(outputs, list) and all(isinstance(output, dict) for output in outputs)):
                raise Malformed("the `outputs` of an Output widget are not a list of outputs")
            cell = Cell(id=comm_id, kind="code", outputs=outputs)
            capture = _Capture(Notebook(cells=[cell]), CellOutputs(comm_id, DisplayRegistry()))
            capture.reducer.count = len(cell.outputs)
            self._captures[comm_id] = capture
        ops = capture.reducer.handle(msg_type, content)
        for op in ops:
            apply(capture.nb, op)
        if ops:
            model.state["outputs"] = list(capture.outputs)
            self._unsent[comm_id] = None

    @property
    def pending(self) -> bool:
        """True while captured outputs wait for `flush`."""
        return bool(self._unsent)

    def flush(self, comm_id: str | None = None) -> None:
        """Sends the outputs captured since the last call, of one Output model or of all, to the pages
        and to the kernel. Output arrives in bursts: the caller batches them with a short timer."""
        for waiting in [comm_id] if comm_id is not None else list(self._unsent):
            if waiting not in self._unsent:
                continue
            del self._unsent[waiting]
            state = {"outputs": self.models[waiting].state["outputs"]}
            size = message_size(state, [])
            if size > MAX_MESSAGE_BYTES:
                state = {"outputs": []}
                self.models[waiting].state.update(state)
                del self._captures[waiting]
                self._tell(p.ErrorMessage(message=too_large("The output in an Output widget", size)))
            self._tell(p.WidgetUpdate(comm=waiting, state=state))
            update = {"method": "update", "state": state, "buffer_paths": []}
            self._synced[waiting] = self._send("comm_msg", waiting, update, [])
