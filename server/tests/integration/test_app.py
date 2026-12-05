"""The real HTTP and WebSocket surface, served by uvicorn on a free local port."""

import asyncio
import json
import socket
import urllib.error
import urllib.request
from urllib.parse import quote

import pytest
import uvicorn
import websockets

from quire.agent.prompt import SYSTEM_PROMPT, PromptStore
from quire.app import create_app
from quire.auth import Access
from quire.doc import ipynb
from quire.doc.model import Cell, Notebook

from .fakes import QuietAgent


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(
    url: str, *, headers: dict[str, str] | None = None, body: dict | None = None, method: str | None = None
):
    """(status, headers, text) without following redirects."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as response:
            return response.status, response.headers, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read().decode()


@pytest.fixture
async def served(tmp_path):
    ipynb.write(tmp_path / "a.ipynb", Notebook(cells=[Cell(id="c0", kind="code", source="x = 1")]), None)
    (tmp_path / ".venv").mkdir()
    ipynb.write(tmp_path / ".venv" / "hidden.ipynb", Notebook(cells=[]), None)
    port = free_port()
    access = Access(port)
    app = create_app(
        tmp_path,
        access,
        lambda room: QuietAgent(),
        None,
        PromptStore(tmp_path / ".quire" / "system_prompt.md"),
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    yield f"127.0.0.1:{port}", access, tmp_path
    server.should_exit = True
    await task


async def login(base: str, access: Access) -> str:
    status, headers, _ = await asyncio.to_thread(
        fetch, f"http://{base}/api/login?token={access.token}&path=a.ipynb"
    )
    assert status == 307 and headers["location"] == "/?path=a.ipynb"
    cookie = headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    return cookie.split(";")[0]


async def test_login_cookie_guards_the_api(served):
    base, access, root = served
    assert (await asyncio.to_thread(fetch, f"http://{base}/api/files"))[0] == 401
    assert (await asyncio.to_thread(fetch, f"http://{base}/api/login?token=wrong"))[0] == 401
    cookie = await login(base, access)
    port = base.rsplit(":", 1)[1]
    assert cookie.startswith(f"quire_session_{port}=")  # named after the port: see quire.auth

    status, _, text = await asyncio.to_thread(fetch, f"http://{base}/api/files", headers={"Cookie": cookie})
    listed = json.loads(text)
    assert status == 200 and listed["root"] == str(root.resolve())
    assert [entry["path"] for entry in listed["entries"]] == ["a.ipynb"]  # hidden folders are skipped

    other_site = {"Cookie": cookie, "Origin": "https://evil.example"}
    assert (await asyncio.to_thread(fetch, f"http://{base}/api/files", headers=other_site))[0] == 403
    rebound = {"Cookie": cookie, "Host": "evil.example"}
    assert (await asyncio.to_thread(fetch, f"http://{base}/api/files", headers=rebound))[0] == 403

    post = {"Cookie": cookie, "Content-Type": "application/json"}
    created = await asyncio.to_thread(
        fetch, f"http://{base}/api/notebooks", headers=post, body={"path": "sub/new.ipynb"}
    )
    assert created[0] == 201 and (root / "sub" / "new.ipynb").exists()
    again = await asyncio.to_thread(
        fetch, f"http://{base}/api/notebooks", headers=post, body={"path": "sub/new.ipynb"}
    )
    outside = await asyncio.to_thread(
        fetch, f"http://{base}/api/notebooks", headers=post, body={"path": "../x.ipynb"}
    )
    assert (again[0], outside[0]) == (409, 400)


async def test_files_lists_one_folder_and_stays_inside_the_root(served, tmp_path_factory):
    base, access, root = served
    for notebook in ("B.ipynb", "sub/c.ipynb", "sub/deeper/d.ipynb", "node_modules/x.ipynb", "env/y.ipynb"):
        (root / notebook).parent.mkdir(parents=True, exist_ok=True)
        ipynb.write(root / notebook, Notebook(cells=[]), None)
    (root / "env" / "pyvenv.cfg").write_text("home = /usr/bin\n")  # a virtual environment without a dot
    (root / "__pycache__").mkdir()
    (root / "Zeta").mkdir()
    (root / "sub" / "notes.txt").write_text("not a notebook")
    (root / ".hidden.ipynb").write_text("{}")
    (root / ".env").write_text("hidden file")
    (root / "notes.md").write_text("# notes")
    (root / "pic.png").write_bytes(b"\x89PNG\r\n")
    (root / "data.bin").write_bytes(b"\0\1")
    (root / "node_modules" / "lib.js").write_text("tool file")
    (root / "gone.txt").symlink_to(root / "missing.txt")  # a broken symlink: not a file
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    ipynb.write(elsewhere / "out.ipynb", Notebook(cells=[]), None)
    (root / "out").symlink_to(elsewhere, target_is_directory=True)
    (root / "out.ipynb").symlink_to(elsewhere / "out.ipynb")
    (elsewhere / "secret.txt").write_text("outside")
    (root / "secret.txt").symlink_to(elsewhere / "secret.txt")
    (root / "sub" / "link.ipynb").symlink_to(root / "a.ipynb")  # stays inside: listed
    cookie = {"Cookie": await login(base, access)}

    async def listing(folder: str | None):
        query = "" if folder is None else f"?folder={quote(folder, safe='')}"
        status, _, text = await asyncio.to_thread(fetch, f"http://{base}/api/files{query}", headers=cookie)
        return status, json.loads(text) if status == 200 else text

    status, top = await listing(None)
    assert status == 200 and top["folder"] == ""
    assert [(e["name"], e["path"], e["kind"]) for e in top["entries"]] == [
        ("sub", "sub", "folder"),  # folders first, then the files, each by name whatever the case
        ("Zeta", "Zeta", "folder"),
        ("a.ipynb", "a.ipynb", "notebook"),
        ("B.ipynb", "B.ipynb", "notebook"),
        ("data.bin", "data.bin", "file"),
        ("notes.md", "notes.md", "file"),
        ("pic.png", "pic.png", "file"),
    ]
    assert all(entry["kernel"] is None for entry in top["entries"])
    status, sub = await listing("sub/")
    assert status == 200 and sub["folder"] == "sub"
    assert [e["path"] for e in sub["entries"]] == [
        "sub/deeper",
        "sub/c.ipynb",
        "sub/link.ipynb",
        "sub/notes.txt",
    ]
    assert [e["path"] for e in (await listing("./sub/deeper"))[1]["entries"]] == ["sub/deeper/d.ipynb"]
    assert (await listing(""))[1] == top

    for outside in ("..", "../elsewhere", "/etc", str(root), "sub/../..", "sub/..", "out", "a\0b"):
        assert (await listing(outside))[0] == 400, outside
    assert (await listing("missing"))[0] == 404
    assert (await listing("a.ipynb"))[0] == 404  # a notebook is not a folder
    assert (await asyncio.to_thread(fetch, f"http://{base}/api/files?folder=sub"))[0] == 401


async def test_socket_sends_a_snapshot_and_echoes_edits(served):
    base, access, _ = served
    cookie = await login(base, access)
    with pytest.raises(websockets.exceptions.InvalidStatus):
        await websockets.connect(f"ws://{base}/ws?path=a.ipynb")  # no cookie
    with pytest.raises(websockets.exceptions.InvalidStatus):
        await websockets.connect(f"ws://{base}/ws?path=../a.ipynb", additional_headers={"Cookie": cookie})

    async with websockets.connect(
        f"ws://{base}/ws?path=a.ipynb", additional_headers={"Cookie": cookie}
    ) as ws:
        snapshot = json.loads(await ws.recv())
        assert snapshot["t"] == "snapshot" and snapshot["path"] == "a.ipynb"
        edit = {
            "t": "op",
            "id": "e1",
            "ops": [{"type": "cell.source", "id": "c0", "source": "x = 2"}],
            "base": {"c0": 0},
        }
        await ws.send(json.dumps(edit))
        echo = json.loads(await ws.recv())
        assert (echo["t"], echo["ack"], echo["actor"]) == ("ops", "e1", snapshot["conn"])
        await ws.send("{not json")
        await ws.send(
            json.dumps({"t": "op", "id": "e2", "ops": [{"type": "out.append", "id": "c0", "output": {}}]})
        )
        notices = [json.loads(await ws.recv()) for _ in range(3)]
        assert [n["t"] for n in notices if n["t"] == "error"] == ["error", "error"]  # the socket stays open


async def read_until(socket, needle: bytes) -> bytes:
    """The terminal's output up to and including `needle`."""
    seen = b""
    async with asyncio.timeout(10):
        while needle not in seen:
            frame = await socket.recv()
            assert isinstance(frame, bytes), f"the shell ended early: {frame}"
            seen += frame
    return seen


async def test_terminal_is_a_shell_in_the_notebooks_folder_that_outlives_the_page(served, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    base, access, root = served
    with pytest.raises(websockets.exceptions.InvalidStatus):
        await websockets.connect(f"ws://{base}/terminal?path=a.ipynb")  # no cookie
    cookie = await login(base, access)
    headers = {"Cookie": cookie}
    with pytest.raises(websockets.exceptions.InvalidStatus):
        await websockets.connect(f"ws://{base}/terminal?path=../a.ipynb", additional_headers=headers)

    def send(socket, **message):
        return socket.send(json.dumps(message))

    async with websockets.connect(f"ws://{base}/terminal?path=a.ipynb", additional_headers=headers) as page:
        assert await page.recv() == b""  # a new shell: nothing to replay
        await send(page, t="size", cols=97, rows=31)
        await send(page, t="in", data="stty size; pwd; echo quire-$((6 * 7)); KEPT=here\n")
        seen = await read_until(page, b"quire-42")
        assert b"31 97" in seen and str(root.resolve()).encode() in seen
        await send(page, t="in", data='echo run""ning; sleep 30\n')  # with quotes: only the output matches
        await read_until(page, b"running")
        await asyncio.sleep(0.3)  # sleep has the terminal now
        await send(page, t="in", data="\x03")  # Ctrl+C reaches it: the terminal is the controlling one
        await send(page, t="in", data="echo after-$?\n")
        assert b"after-130" in await read_until(page, b"after-130")

    # The page went away; the same shell is still there, and shows what it printed before.
    async with websockets.connect(f"ws://{base}/terminal?path=a.ipynb", additional_headers=headers) as page:
        assert b"quire-42" in await page.recv()
        await send(page, t="in", data="echo still-$KEPT\n")
        await read_until(page, b"still-here")
        await send(page, t="in", data="exit 3\n")
        async with asyncio.timeout(10):
            while isinstance(frame := await page.recv(), bytes):
                pass
        assert json.loads(frame) == {"t": "exit", "code": 3}

    # After the shell ended, the notebook gets a new one.
    async with websockets.connect(f"ws://{base}/terminal?path=a.ipynb", additional_headers=headers) as page:
        assert await page.recv() == b""
        await send(page, t="in", data="echo new-${KEPT:-shell}\n")
        await read_until(page, b"new-shell")
        await send(page, t="end")
        async with asyncio.timeout(10):
            while isinstance(frame := await page.recv(), bytes):
                pass
        assert json.loads(frame)["t"] == "exit"


async def test_the_system_prompt_can_be_read_changed_and_set_back(served):
    base, access, root = served
    url = f"http://{base}/api/prompt"
    file = root / ".quire" / "system_prompt.md"
    assert (await asyncio.to_thread(fetch, url))[0] == 401
    cookie = {"Cookie": await login(base, access)}

    async def call(body: dict | None = None, headers: dict[str, str] = cookie):
        method = None if body is None else "PUT"
        status, _, text = await asyncio.to_thread(fetch, url, headers=headers, body=body, method=method)
        return status, json.loads(text) if status == 200 else text

    built_in = {"text": SYSTEM_PROMPT, "custom": False, "builtin": SYSTEM_PROMPT}
    mine = {"text": "Be brief.", "custom": True, "builtin": SYSTEM_PROMPT}
    assert await call() == (200, built_in)
    assert await call({"text": "Be brief."}) == (200, mine)
    assert file.read_text() == "Be brief."

    status, why = await call({"text": "  "})
    assert status == 400 and "empty" in why
    status, why = await call({"text": 7})
    assert status == 400 and "string" in why
    status, _ = await call({"text": "x"}, {**cookie, "Origin": "http://evil.example"})
    assert status == 403
    assert await call() == (200, mine)  # none of these changed it

    assert await call({"text": SYSTEM_PROMPT}) == (200, built_in)  # the built-in text again: no copy is kept
    assert not file.exists()
