"""The real HTTP and WebSocket surface, served by uvicorn on a free local port."""

import asyncio
import json
import socket
import urllib.error
import urllib.request

import pytest
import uvicorn
import websockets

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


def fetch(url: str, *, headers: dict[str, str] | None = None, body: dict | None = None):
    """(status, headers, text) without following redirects."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers or {})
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
    app = create_app(tmp_path, access, lambda room: QuietAgent(), None)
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
    assert [entry["path"] for entry in listed["files"]] == ["a.ipynb"]  # hidden folders are skipped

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
