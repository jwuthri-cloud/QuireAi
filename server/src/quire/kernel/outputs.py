"""Turns a kernel's iopub messages into output ops.

The rules follow nbclient: streams of the same name merge, `clear_output(wait=True)` clears only when
the next output arrives, and `update_display_data` rewrites every output that shares the display id,
in any cell. Carriage returns are resolved here, so the document holds what a terminal would show.
"""

from dataclasses import dataclass, field
from typing import Any

from ..doc.ops import CellExecCount, Op, OutAppend, OutClear, OutReplace, OutStream


def resolve_carriage_returns(text: str) -> str:
    """Applies carriage returns as a terminal does: text after "\\r" overwrites the line from its start."""
    lines = []
    for line in text.split("\n"):
        shown = ""
        for part in line.split("\r"):
            shown = part + shown[len(part) :]
        lines.append(shown)
    return "\n".join(lines)


@dataclass
class DisplayRegistry:
    """Where each display id is shown. Display ids are kernel-wide: an update can reach other cells."""

    places: dict[str, list[tuple[str, int]]] = field(default_factory=dict)

    def add(self, display_id: str, cell_id: str, index: int) -> None:
        self.places.setdefault(display_id, []).append((cell_id, index))

    def forget_cell(self, cell_id: str) -> None:
        for display_id in list(self.places):
            kept = [place for place in self.places[display_id] if place[0] != cell_id]
            if kept:
                self.places[display_id] = kept
            else:
                del self.places[display_id]


@dataclass
class _Stream:
    index: int  # position in the cell's outputs
    name: str
    line_start: int  # offset in the stored text where the current (unfinished) line begins
    raw_line: str  # the unfinished line as received, carriage returns included


class CellOutputs:
    """Reduces the messages of one execution into ops for one cell."""

    def __init__(self, cell_id: str, registry: DisplayRegistry) -> None:
        self.cell_id = cell_id
        self.registry = registry
        self.count = 0  # outputs currently in the cell
        self.stream: _Stream | None = None
        self.clear_pending = False

    def start(self) -> list[Op]:
        """Call when the cell starts running: old outputs go away."""
        return self._clear()

    def _clear(self) -> list[Op]:
        self.count = 0
        self.stream = None
        self.clear_pending = False
        self.registry.forget_cell(self.cell_id)
        return [OutClear(id=self.cell_id)]

    def _before_output(self) -> list[Op]:
        return self._clear() if self.clear_pending else []

    def _append(self, output: dict[str, Any]) -> Op:
        self.count += 1
        return OutAppend(id=self.cell_id, output=output)

    def handle(self, msg_type: str, content: dict[str, Any]) -> list[Op]:
        if msg_type == "execute_input":
            return [CellExecCount(id=self.cell_id, count=content["execution_count"])]
        if msg_type == "stream":
            return self._before_output() + self._stream(content["name"], content["text"])
        if msg_type in ("display_data", "execute_result"):
            ops = self._before_output()
            output = {
                "output_type": msg_type,
                "data": content["data"],
                "metadata": content.get("metadata", {}),
            }
            if msg_type == "execute_result":
                output["execution_count"] = content["execution_count"]
            display_id = content.get("transient", {}).get("display_id")
            if display_id is not None:
                self.registry.add(display_id, self.cell_id, self.count)
            self.stream = None
            return [*ops, self._append(output)]
        if msg_type == "update_display_data":
            display_id = content.get("transient", {}).get("display_id")
            output = {
                "output_type": "display_data",
                "data": content["data"],
                "metadata": content.get("metadata", {}),
            }
            return [
                OutReplace(id=cell_id, index=index, output=output)
                for cell_id, index in self.registry.places.get(display_id, [])
            ]
        if msg_type == "error":
            ops = self._before_output()
            self.stream = None
            output = {
                "output_type": "error",
                "ename": content["ename"],
                "evalue": content["evalue"],
                "traceback": content["traceback"],
            }
            return [*ops, self._append(output)]
        if msg_type == "clear_output":
            if content.get("wait"):
                self.clear_pending = True
                return []
            return self._clear()
        return []

    def _stream(self, name: str, text: str) -> list[Op]:
        stream = self.stream
        if stream is None or stream.name != name:
            stream = _Stream(index=self.count, name=name, line_start=0, raw_line="")
            raw = text
            op_for = lambda shown: self._append({"output_type": "stream", "name": name, "text": shown})  # noqa: E731
        else:
            raw = stream.raw_line + text
            keep = stream.line_start
            index = stream.index
            op_for = lambda shown: OutStream(id=self.cell_id, index=index, keep=keep, text=shown)  # noqa: E731

        finished, _, unfinished = raw.rpartition("\n")
        done = resolve_carriage_returns(finished) + "\n" if "\n" in raw else ""
        shown = done + resolve_carriage_returns(unfinished)
        op = op_for(shown)
        stream.line_start += len(done)
        # Keep the unfinished line short: a progress bar would otherwise grow it for ever.
        stream.raw_line = resolve_carriage_returns(unfinished) + ("\r" if unfinished.endswith("\r") else "")
        self.stream = stream
        return [op]


def coalesce(ops: list[Op]) -> list[Op]:
    """Merges consecutive stream writes to the same output, so a burst becomes one op."""
    merged: list[Op] = []
    for op in ops:
        last = merged[-1] if merged else None
        if (
            isinstance(op, OutStream)
            and isinstance(last, OutStream)
            and (last.id, last.index) == (op.id, op.index)
        ):
            if op.keep >= last.keep:
                text = last.text[: op.keep - last.keep] + op.text
                merged[-1] = OutStream(id=op.id, index=op.index, keep=last.keep, text=text)
            else:
                merged[-1] = op
        else:
            merged.append(op)
    return merged
