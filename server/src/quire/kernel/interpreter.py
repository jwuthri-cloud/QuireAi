"""Which Python runs a notebook's kernel.

Order: the interpreter the user chose for this notebook, else the nearest `.venv` above the notebook,
else Quire's own interpreter (shown in the UI as "built-in": it has no project packages).
A chosen or discovered interpreter without ipykernel is an error with the fix, never a quiet fallback.
"""

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from jupyter_client.kernelspec import KernelSpec, KernelSpecManager


class KernelUnavailable(Exception):
    """The kernel cannot start. The message says what to do."""


@dataclass(frozen=True)
class Interpreter:
    python: str
    source: Literal["chosen", "venv", "builtin"]

    @property
    def label(self) -> str:
        if self.source == "builtin":
            return "built-in"
        parent = Path(self.python).parent.parent
        return parent.name if parent.name.startswith(".") else str(parent)


def nearest_venv(start: Path) -> Path | None:
    for folder in [start, *start.parents]:
        candidate = folder / ".venv" / "bin" / "python"
        if candidate.exists():
            return candidate
    return None


def choose_interpreter(notebook_dir: Path, chosen: str | None) -> Interpreter:
    if chosen is not None:
        if not Path(chosen).exists():
            raise KernelUnavailable(f"The interpreter chosen for this notebook does not exist: {chosen}")
        return Interpreter(chosen, "chosen")
    venv = nearest_venv(notebook_dir)
    if venv is not None:
        return Interpreter(str(venv), "venv")
    return Interpreter(sys.executable, "builtin")


def require_ipykernel(interpreter: Interpreter) -> None:
    probe = subprocess.run(
        [interpreter.python, "-c", "import ipykernel"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if probe.returncode != 0:
        raise KernelUnavailable(
            f"{interpreter.python} has no ipykernel. Install it into that environment, for example:\n"
            f"  uv pip install --python {interpreter.python} ipykernel"
        )


class InterpreterSpecs(KernelSpecManager):
    """Lets jupyter_client start a kernel from an interpreter path: the kernel name IS the path."""

    def get_kernel_spec(self, kernel_name: str) -> KernelSpec:
        return KernelSpec(
            argv=[kernel_name, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            display_name=kernel_name,
            language="python",
        )
