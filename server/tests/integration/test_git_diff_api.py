"""The route of a file's changes over real HTTP, on a repository made in the folder the server serves."""

import json
import shutil
from urllib.parse import quote

import pytest

from .test_app import login, served  # noqa: F401  (served is a fixture)
from .test_git_api import get, run_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


async def test_the_diff_route(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    assert (await get(base, "/api/git/diff?path=notes.txt", ""))[0] == 401
    status, text = await get(base, "/api/git/diff?path=notes.txt", cookie)
    assert (status, json.loads(text)) == (200, {"repo": False})

    run_git(root, "init", "-q", "-b", "work", ".")
    (root / ".gitignore").write_text(".venv/\n.quire/\n")
    (root / "notes.txt").write_text("one\ntwo\n")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "first")
    (root / "notes.txt").write_text("one\n2\n")
    run_git(root, "mv", ".gitignore", "ignored")

    status, text = await get(base, "/api/git/diff?path=notes.txt", cookie)
    found = json.loads(text)
    assert status == 200 and (found["ref"], found["state"]) == ("HEAD", "changed")
    assert (found["added"], found["removed"], found["old_lines"], found["new_lines"]) == (1, 1, 2, 2)
    assert found["hunks"] == [
        {
            "old_start": 1,
            "new_start": 1,
            "lines": [
                {"kind": "same", "text": "one"},
                {"kind": "del", "text": "two"},
                {"kind": "add", "text": "2"},
            ],
        }
    ]
    renamed = json.loads((await get(base, "/api/git/diff?path=ignored&old=.gitignore", cookie))[1])
    assert renamed["state"] == "same"

    assert (await get(base, "/api/git/diff?path=no-such-file.txt", cookie))[0] == 404
    assert (await get(base, f"/api/git/diff?path={quote('../notes.txt')}", cookie))[0] == 400
    assert (await get(base, f"/api/git/diff?path=notes.txt&ref={quote('--output=x')}", cookie))[0] == 400
    assert (await get(base, "/api/git/diff", cookie))[0] == 400
