"""Text views of cells and outputs: one line per cell for the inventory, full blocks on demand."""

import re
from typing import Any

from ..doc.model import Cell
from .tokens import clip

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
IMAGE_TYPES = ("image/png", "image/jpeg")
SVG = "image/svg+xml"
SVG_TOKENS = 2000  # the source of one SVG image in a tool result


def text_of(value: Any) -> str:
    """nbformat stores text as a string or a list of lines."""
    return "".join(value) if isinstance(value, list) else str(value)


def plain(value: Any) -> str:
    return _ANSI.sub("", text_of(value))


def first_line(source: str, width: int) -> str:
    lines = source.strip().splitlines()
    if not lines:
        return "(empty)"
    head = lines[0].strip()
    if len(head) > width:
        head = head[: width - 1] + "…"
    return head + (f" (+{len(lines) - 1} lines)" if len(lines) > 1 else "")


def describe_output(output: dict[str, Any]) -> str:
    """A few words about one output, for the inventory line."""
    kind = output["output_type"]
    if kind == "stream":
        text = plain(output.get("text", ""))
        return f"{output.get('name', 'stdout')} {len(text.splitlines())} lines"
    if kind == "error":
        return f"error {output.get('ename', '')}: {first_line(str(output.get('evalue', '')), 80)}"
    data = output.get("data", {})
    if any(mime in data for mime in (*IMAGE_TYPES, SVG)):
        return "image"
    if "<table" in text_of(data.get("text/html", "")):
        return "table"
    if "text/plain" in data:
        return "result " + first_line(plain(data["text/plain"]), 60)
    return ", ".join(data) or "empty output"


def outputs_preview(cell: Cell, limit: int = 4) -> str:
    parts = [describe_output(output) for output in cell.outputs[:limit]]
    if len(cell.outputs) > limit:
        parts.append(f"+{len(cell.outputs) - limit} more")
    return "; ".join(parts)


def cell_line(position: int, cell: Cell, *, width: int, asking: bool, stale: bool, running: bool) -> str:
    marks = []
    if cell.kind == "code":
        marks.append(f"[{cell.execution_count}]" if cell.execution_count else "not run")
        if stale:
            marks.append("stale")
        if running:
            marks.append("running")
    if cell.flags.get("pinned"):
        marks.append("pinned")
    line = f"{'>> ' if asking else ''}#{position} {cell.id} {' '.join([cell.kind, *marks])} | "
    line += first_line(cell.source, width)
    preview = outputs_preview(cell)
    if preview:
        line += f" -> {preview}"
    if cell.kind == "agent" and cell.flags.get("answer"):
        line += " -> answered: " + first_line(str(cell.flags["answer"]), 60)
    return line


def output_text(output: dict[str, Any], *, svg_source: bool = False) -> str:
    """Everything readable in one output. Images are named, not included.

    With `svg_source`, an image that exists only as SVG is given as its source. Claude gets PNG and JPEG
    as pictures (`images_of`), and an SVG it can only read.
    """
    kind = output["output_type"]
    if kind == "stream":
        return plain(output.get("text", ""))
    if kind == "error":
        traceback = "\n".join(plain(line) for line in output.get("traceback", []))
        return traceback or f"{output.get('ename', '')}: {output.get('evalue', '')}"
    data = output.get("data", {})
    parts = []
    if "text/plain" in data:
        parts.append(plain(data["text/plain"]))  # with rich output on, a result has colour codes
    elif "text/markdown" in data:
        parts.append(text_of(data["text/markdown"]))
    images = [mime for mime in (*IMAGE_TYPES, SVG) if mime in data]
    if svg_source and images == [SVG]:
        source = clip(text_of(data[SVG]).strip(), SVG_TOKENS, "To look at a plot, display it as PNG as well.")
        parts.append(f"[{SVG}, as its source: you cannot look at it]\n{source}")
    elif images:
        parts.append(f"[{', '.join(images)}: call read_output to look at it]")
    return "\n".join(parts) or f"[{', '.join(data) or 'empty'}]"


def images_of(cell: Cell) -> list[tuple[str, str]]:
    """(mime type, base64 data) of the PNG and JPEG outputs of a cell."""
    found = []
    for output in cell.outputs:
        data = output.get("data", {})
        for mime in IMAGE_TYPES:
            if mime in data:
                found.append((mime, text_of(data[mime]).strip()))
                break
    return found


def cell_block(position: int, cell: Cell, *, output_tokens: int) -> str:
    """One cell in full: its source, and its outputs cut to `output_tokens`."""
    count = f" [{cell.execution_count}]" if cell.execution_count else ""
    fence = "python" if cell.kind == "code" else "markdown"
    block = f"#{position} {cell.id} {cell.kind}{count}\n```{fence}\n{cell.source}\n```"
    if cell.kind == "agent" and cell.flags.get("answer"):
        block += f"\nAnswer:\n{cell.flags['answer']}"
    if cell.outputs:
        outputs = "\n".join(output_text(output) for output in cell.outputs).rstrip()
        block += "\nOutput:\n" + clip(outputs, output_tokens, f"read_output('{cell.id}') returns more.")
    return block
