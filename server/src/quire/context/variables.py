"""Text views of kernel variables: one line each for the table, a detail block on demand."""

from typing import Any

from ..protocol import Variable


def variable_line(variable: Variable, position: int | None) -> str:
    parts = [variable.name, variable.type]
    if variable.shape:
        parts.append(f"({variable.shape})")
    if variable.summary:
        parts.append(variable.summary)
    if position is not None:
        parts.append(f"<- #{position}")
    return "  ".join(parts)


def _table(columns: list[str], index: list[Any], rows: list[list[Any]]) -> str:
    lines = [" | ".join(["", *columns])]
    lines += [
        " | ".join(str(value) for value in [label, *row]) for label, row in zip(index, rows, strict=False)
    ]
    return "\n".join(lines)


def format_detail(detail: dict[str, Any]) -> str:
    """Formats what the kernel helper's `inspect()` returned."""
    if "error" in detail:
        return detail["error"]
    head = f"{detail['name']}: {detail['type']}"
    if detail.get("shape"):
        head += f" ({detail['shape']})"
    lines = [head]
    if "columns" in detail:
        listed = ", ".join(f"{column['name']} {column['dtype']}" for column in detail["columns"])
        lines.append(f"columns ({detail['column_count']}): {listed}")
        if "sample" in detail:
            names = [column["name"] for column in detail["columns"]]
            lines.append("first rows:\n" + _table(names, detail["sample"]["index"], detail["sample"]["rows"]))
    for key in ("dtype", "min", "max", "mean"):
        if detail.get(key) is not None:
            lines.append(f"{key}: {detail[key]}")
    if "first" in detail:
        lines.append("first values: " + ", ".join(str(value) for value in detail["first"]))
    if "keys" in detail:
        lines.append("keys: " + ", ".join(f"{entry['key']!r} ({entry['type']})" for entry in detail["keys"]))
    if detail.get("doc"):
        lines.append("doc: " + detail["doc"])
    for key in ("signature", "source", "text"):
        if detail.get(key):
            lines.append(f"{key}:\n{detail[key]}")
    if "attributes" in detail:
        lines.append("attributes: " + ", ".join(detail["attributes"]))
    if not any(
        key in detail for key in ("columns", "first", "keys", "source", "text", "attributes", "dtype")
    ):
        lines.append(detail.get("summary", ""))
    if detail.get("note"):
        lines.append("note: " + detail["note"])
    return "\n".join(line for line in lines if line)
