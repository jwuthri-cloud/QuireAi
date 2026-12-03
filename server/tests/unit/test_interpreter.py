import sys
from pathlib import Path

import pytest

from quire.kernel.interpreter import Interpreter, KernelUnavailable, choose_interpreter, require_ipykernel


def test_interpreter_choice(tmp_path):
    project = tmp_path / "project"
    deep = project / "notebooks" / "a"
    deep.mkdir(parents=True)
    assert choose_interpreter(deep, None).source == "builtin"

    venv_python = project / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.symlink_to(sys.executable)
    found = choose_interpreter(deep, None)
    assert (found.python, found.source, found.label) == (str(venv_python), "venv", ".venv")

    with pytest.raises(KernelUnavailable):
        choose_interpreter(deep, str(tmp_path / "missing" / "python"))


def test_missing_ipykernel_names_the_fix(tmp_path):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    with pytest.raises(KernelUnavailable, match="uv pip install --python"):
        require_ipykernel(Interpreter(str(fake), "chosen"))
    require_ipykernel(Interpreter(sys.executable, "builtin"))
    assert Path(sys.executable).exists()
