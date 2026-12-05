"""The Git routes over real HTTP, on a repository made in the temp folder that the server serves."""

import asyncio
import json
import shutil
import subprocess
from urllib.parse import quote

import pytest
import uvicorn

from quire.agent.backends.base import Ended, Text
from quire.agent.prompt import PromptStore
from quire.app import create_app
from quire.auth import Access
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook

from ..unit.test_commit_message import FakeBackend
from .fakes import QuietAgent
from .test_app import fetch, free_port, login, served  # noqa: F401  (served is a fixture)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

IDENTITY = ["-c", "user.name=test", "-c", "user.email=test@example.com"]


def run_git(root, *args: str) -> None:
    subprocess.run(["git", *IDENTITY, *args], cwd=root, capture_output=True, check=True)


async def get(base: str, path: str, cookie: str, **options):
    status, _, text = await asyncio.to_thread(
        fetch, f"http://{base}{path}", headers={"Cookie": cookie}, **options
    )
    return status, text


async def test_the_git_routes(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    assert await get(base, "/api/git/status", "") == (401, "open the link that `quire` printed")
    for route in ("/api/git/status", "/api/git/notebook?path=a.ipynb", "/api/git/filter"):
        status, text = await get(base, route, cookie)
        assert (status, json.loads(text)) == (200, {"repo": False})

    run_git(root, "init", "-q", "-b", "work", ".")
    (root / ".gitignore").write_text(".venv/\n.quire/\n")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "first")
    ipynb.write(
        root / "a.ipynb", Notebook(cells=[Cell(id="c0", kind="code", source="x = 2")]), None, overwrite=True
    )

    status, text = await get(base, "/api/git/status", cookie)
    listed = json.loads(text)
    assert status == 200 and listed["branch"] == "work"
    assert [(entry["path"], entry["status"]) for entry in listed["files"]] == [("a.ipynb", "modified")]

    status, text = await get(base, "/api/git/notebook?path=a.ipynb&ref=HEAD", cookie)
    committed = json.loads(text)
    assert status == 200 and committed["strips_outputs"] is False
    assert [(cell["id"], cell["source"]) for cell in committed["cells"]] == [("c0", "x = 1")]
    missing = json.loads((await get(base, "/api/git/notebook?path=new.ipynb", cookie))[1])
    assert missing["cells"] is None
    assert (await get(base, f"/api/git/notebook?path={quote('../a.ipynb')}", cookie))[0] == 400
    assert (await get(base, f"/api/git/notebook?path=a.ipynb&ref={quote('--output=x')}", cookie))[0] == 400

    put = {"Cookie": cookie, "Content-Type": "application/json"}
    other_site = {**put, "Origin": "https://evil.example"}
    refused = await asyncio.to_thread(
        fetch, f"http://{base}/api/git/filter", headers=other_site, body={"on": True}, method="PUT"
    )
    assert refused[0] == 403
    bad = await asyncio.to_thread(
        fetch, f"http://{base}/api/git/filter", headers=put, body={"on": 1}, method="PUT"
    )
    assert bad[0] == 400
    status, _, text = await asyncio.to_thread(
        fetch, f"http://{base}/api/git/filter", headers=put, body={"on": True}, method="PUT"
    )
    assert status == 200 and json.loads(text)["on"] is True
    after = json.loads((await get(base, "/api/git/notebook?path=a.ipynb", cookie))[1])
    assert after["strips_outputs"] is True
    status, _, text = await asyncio.to_thread(
        fetch, f"http://{base}/api/git/filter", headers=put, body={"on": False}, method="PUT"
    )
    assert status == 200 and json.loads(text)["on"] is False


async def post(base: str, path: str, cookie: str, body: dict, **headers: str):
    sent = {"Cookie": cookie, "Content-Type": "application/json", **headers}
    status, _, text = await asyncio.to_thread(
        fetch, f"http://{base}{path}", headers=sent, body=body, method="POST"
    )
    return status, text


async def test_stage_and_commit(served, tmp_path_factory, monkeypatch):  # noqa: F811
    base, access, root = served
    # A commit is the user's own git: here with a config of its own, not this machine's.
    home = tmp_path_factory.mktemp("home")
    (home / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = test@example.com\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg"))
    cookie = await login(base, access)

    def paths(listed: dict, staged: bool) -> set[str]:
        return {entry["path"] for entry in listed["files"] if entry["staged"] is staged}

    assert json.loads((await get(base, "/api/git/changes", cookie))[1]) == {"repo": False}
    asked = {"paths": ["a.ipynb"], "staged": True}
    assert json.loads((await post(base, "/api/git/stage", cookie, asked))[1]) == {"repo": False}
    assert json.loads((await post(base, "/api/git/commit", cookie, {"message": "x"}))[1]) == {"repo": False}

    run_git(root, "init", "-q", "-b", "work", ".")
    (root / ".gitignore").write_text(".venv/\n.quire/\n")
    status, text = await get(base, "/api/git/changes?path=a.ipynb", cookie)
    listed = json.loads(text)
    assert status == 200 and (listed["branch"], listed["commit"], listed["folder"]) == ("work", None, "")
    assert listed["author"] == "Test Person <test@example.com>"
    assert paths(listed, False) == {".gitignore", "a.ipynb"} and paths(listed, True) == set()

    assert (await post(base, "/api/git/stage", "", asked))[0] == 401
    assert (await post(base, "/api/git/stage", cookie, asked, Origin="https://evil.example"))[0] == 403
    for bad in (
        {"paths": [], "staged": True},
        {"paths": ["a.ipynb"], "staged": 1},
        {"paths": ["../x"], "staged": True},
    ):
        assert (await post(base, "/api/git/stage", cookie, bad))[0] == 400
    status, text = await post(base, "/api/git/stage", cookie, asked)
    assert status == 200 and paths(json.loads(text), True) == {"a.ipynb"}

    assert (await post(base, "/api/git/commit", "", {"message": "first"}))[0] == 401
    assert (await post(base, "/api/git/commit", cookie, {"message": "first"}, Origin="https://evil.example"))[
        0
    ] == 403
    for bad in ({"message": " \n"}, {"message": 3}, {}):
        assert (await post(base, "/api/git/commit", cookie, bad))[0] == 400
    status, text = await post(base, "/api/git/commit", cookie, {"message": "first"})
    made = json.loads(text)
    assert status == 200 and made["commit"] is not None
    after = json.loads((await get(base, "/api/git/changes", cookie))[1])
    assert after["commit"].startswith(made["commit"]) and paths(after, False) == {".gitignore"}

    status, text = await post(base, "/api/git/commit", cookie, {"message": "second"})
    assert status == 200 and json.loads(text)["commit"] is None  # nothing is staged: git made no commit


async def test_an_agent_writes_the_commit_message(tmp_path):
    root = tmp_path / "served"
    root.mkdir()
    (root / "a.txt").write_text("one\n")
    run_git(root, "init", "-q", "-b", "work", ".")
    answer = [Text("```\nAdd the first file\n```"), Ended(session_id="s1")]
    agent = FakeBackend(answer, label="Codex")
    port = free_port()
    access = Access(port)
    prompts = PromptStore(tmp_path / "system_prompt.md")
    app = create_app(
        root, access, lambda room: QuietAgent(), None, prompts, [FakeBackend([], available=False), agent]
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    try:
        base = f"127.0.0.1:{port}"
        status, headers, _ = await asyncio.to_thread(fetch, f"http://{base}/api/login?token={access.token}")
        cookie = headers["set-cookie"].split(";")[0]

        listed = json.loads((await get(base, "/api/git/changes", cookie))[1])
        assert listed["writer"] == "Codex"  # the first agent that is connected
        assert (await post(base, "/api/git/message", "", {}))[0] == 401
        assert (await post(base, "/api/git/message", cookie, {}, Origin="https://evil.example"))[0] == 403
        assert (await post(base, "/api/git/message", cookie, {"path": "../x"}))[0] == 400
        assert (await post(base, "/api/git/message", cookie, {"message": "x"}))[0] == 400
        status, text = await post(base, "/api/git/message", cookie, {})
        assert (status, text) == (400, "nothing is staged: there is nothing to write about")
        assert agent.asked == []

        staged = json.loads(
            (await post(base, "/api/git/stage", cookie, {"paths": ["a.txt"], "staged": True}))[1]
        )
        assert staged["writer"] == "Codex"
        status, text = await post(base, "/api/git/message", cookie, {"path": "a.txt"})
        assert (status, json.loads(text)) == (
            200,
            {"repo": True, "message": "Add the first file", "agent": "Codex"},
        )
        spec, told = agent.asked[0]
        assert spec.specs == [] and spec.cwd == root.resolve()
        assert "added: a.txt" in told and "+one" in told

        agent.events = [Ended(session_id=None, error="not logged in.")]
        status, text = await post(base, "/api/git/message", cookie, {})
        assert (status, text) == (502, "not logged in. Fix: sign in.")
    finally:
        server.should_exit = True
        await task


async def test_no_agent_is_connected(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    run_git(root, "init", "-q", "-b", "work", ".")
    run_git(root, "add", "a.ipynb")
    assert json.loads((await get(base, "/api/git/changes", cookie))[1])["writer"] is None
    status, text = await post(base, "/api/git/message", cookie, {})
    assert status == 502 and text.startswith("No agent is connected.")
