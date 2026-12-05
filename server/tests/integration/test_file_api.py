"""The file routes over real HTTP: read a file, see an image, save a text file, in the served temp folder."""

import asyncio
import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote

from quire.file_api import TEXT_LIMIT

from .test_app import login, served  # noqa: F401  (served is a fixture)


def call(url: str, *, cookie: str, body: dict | None = None, origin: str | None = None):
    """(status, headers, body bytes). A body makes it a PUT."""
    headers = {"Cookie": cookie}
    if origin is not None:
        headers["Origin"] = origin
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "PUT")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


async def get(base: str, route: str, path: str, cookie: str):
    return await asyncio.to_thread(call, f"http://{base}{route}?path={quote(path, safe='')}", cookie=cookie)


async def put(base: str, body: dict, cookie: str, origin: str | None = None):
    return await asyncio.to_thread(call, f"http://{base}/api/file", cookie=cookie, body=body, origin=origin)


async def info(base: str, path: str, cookie: str) -> dict:
    status, _, data = await get(base, "/api/file", path, cookie)
    assert status == 200, data
    return json.loads(data)


async def test_a_file_is_described_by_its_kind(served, tmp_path_factory):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    (root / "sub").mkdir()
    (root / "sub" / "notes.md").write_text("# Title\nété\n")
    (root / "pic.PNG").write_bytes(b"\x89PNG\r\n\x1a\n")
    (root / "icon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    (root / "nul.txt").write_bytes(b"text\0more")
    (root / "latin.txt").write_bytes("caf\xe9".encode("latin-1"))
    (root / "big.txt").write_bytes(b"a" * (TEXT_LIMIT + 1))
    (root / "edge.txt").write_bytes(b"a" * TEXT_LIMIT)
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "secret.txt").write_text("outside")
    (root / "secret.txt").symlink_to(elsewhere / "secret.txt")

    text = await info(base, "sub/notes.md", cookie)
    assert text["kind"] == "text" and text["text"] == "# Title\nété\n"
    assert text["size"] == len("# Title\nété\n".encode()) and text["path"] == "sub/notes.md"
    stat = (root / "sub" / "notes.md").stat()
    assert text["version"] == f"{stat.st_mtime_ns}-{stat.st_size}"

    picture = await info(base, "pic.PNG", cookie)
    assert (picture["kind"], picture["media_type"], picture["size"], picture["text"]) == (
        "image",
        "image/png",
        8,
        None,
    )
    assert (await info(base, "icon.svg", cookie))["media_type"] == "image/svg+xml"

    for name in ("nul.txt", "latin.txt"):
        other = await info(base, name, cookie)
        assert (other["kind"], other["text"], other["too_large"]) == ("other", None, False), name
    big = await info(base, "big.txt", cookie)
    assert (big["kind"], big["size"], big["text"], big["too_large"]) == ("other", TEXT_LIMIT + 1, None, True)
    assert (await info(base, "edge.txt", cookie))["kind"] == "text"  # at most the limit: still text

    for outside in ("../x.txt", "/etc/hosts", "secret.txt", "sub/../../x"):
        assert (await get(base, "/api/file", outside, cookie))[0] == 400, outside
    assert (await get(base, "/api/file", "missing.txt", cookie))[0] == 404
    assert (await get(base, "/api/file", "sub", cookie))[0] == 404  # a folder is not a file
    assert (await get(base, "/api/file", "sub/notes.md", ""))[0] == 401
    assert (
        await asyncio.to_thread(
            call, f"http://{base}/api/file?path=pic.PNG", cookie=cookie, origin="https://evil.example"
        )
    )[0] == 403


async def test_the_raw_route_serves_images_only_with_safe_headers(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
    (root / "icon.svg").write_bytes(svg)
    (root / "page.html").write_text("<script>alert(1)</script>")

    status, headers, data = await get(base, "/api/file/raw", "icon.svg", cookie)
    assert (status, data) == (200, svg)
    assert headers["Content-Type"] == "image/svg+xml"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Security-Policy"] == "sandbox; default-src 'none'"
    assert headers["Cache-Control"] == "no-store"

    assert (await get(base, "/api/file/raw", "page.html", cookie))[0] == 415
    assert (await get(base, "/api/file/raw", "a.ipynb", cookie))[0] == 415
    assert (await get(base, "/api/file/raw", "../icon.svg", cookie))[0] == 400
    assert (await get(base, "/api/file/raw", "missing.png", cookie))[0] == 404
    assert (await get(base, "/api/file/raw", "icon.svg", ""))[0] == 401


async def test_a_text_file_is_saved_at_its_version(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    script = root / "run.sh"
    script.write_text("echo one\n")
    script.chmod(0o750)
    read = await info(base, "run.sh", cookie)

    status, _, data = await put(
        base, {"path": "run.sh", "text": "echo two\n", "version": read["version"]}, cookie
    )
    saved = json.loads(data)
    assert status == 200 and script.read_text() == "echo two\n"
    assert saved["version"] == (await info(base, "run.sh", cookie))["version"] != read["version"]
    assert saved["size"] == len("echo two\n")
    assert script.stat().st_mode & 0o777 == 0o750  # the mode is kept
    assert sorted(path.name for path in root.iterdir() if "quire-tmp" in path.name) == []  # no temp file left

    # Another program changes the file: a save at the old version is refused, and overwrite wins.
    script.write_text("echo from elsewhere, longer\n")
    stale = {"path": "run.sh", "text": "echo three\n", "version": saved["version"]}
    status, _, data = await put(base, stale, cookie)
    assert status == 409 and script.read_text() == "echo from elsewhere, longer\n"
    status, _, data = await put(base, {**stale, "overwrite": True}, cookie)
    assert status == 200 and script.read_text() == "echo three\n"


async def test_a_save_is_refused_where_it_must_not_write(served):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    (root / "a.txt").write_text("x")
    (root / "pic.png").write_bytes(b"\x89PNG")
    (root / "data.bin").write_bytes(b"\0\1")
    version = (await info(base, "a.txt", cookie))["version"]
    notebook = (root / "a.ipynb").read_bytes()

    async def refused(body: dict) -> int:
        return (await put(base, {"version": version, "text": "y", "overwrite": True, **body}, cookie))[0]

    assert await refused({"path": "a.ipynb"}) == 400 and (root / "a.ipynb").read_bytes() == notebook
    assert await refused({"path": "new.txt"}) == 404 and not (root / "new.txt").exists()
    assert await refused({"path": "../a.txt"}) == 400
    assert await refused({"path": "pic.png"}) == 400 and (root / "pic.png").read_bytes() == b"\x89PNG"
    assert await refused({"path": "data.bin"}) == 400
    assert await refused({"path": "a.txt", "text": "a\0b"}) == 400
    assert await refused({"path": "a.txt", "text": "a" * (TEXT_LIMIT + 1)}) == 413
    assert (await put(base, {"path": "a.txt", "text": 3}, cookie))[0] == 400  # not a file write
    other_site = await put(
        base, {"path": "a.txt", "text": "y", "version": version}, cookie, "https://evil.example"
    )
    assert other_site[0] == 403
    assert (root / "a.txt").read_text() == "x"


async def test_a_save_through_a_symlink_stays_inside_the_root(served, tmp_path_factory):  # noqa: F811
    base, access, root = served
    cookie = await login(base, access)
    (root / "real.txt").write_text("one")
    (root / "link.txt").symlink_to(root / "real.txt")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "secret.txt").write_text("outside")
    os.symlink(elsewhere / "secret.txt", root / "secret.txt")

    version = (await info(base, "link.txt", cookie))["version"]
    assert (await put(base, {"path": "link.txt", "text": "two", "version": version}, cookie))[0] == 200
    assert (root / "link.txt").is_symlink() and (root / "real.txt").read_text() == "two"
    out = await put(base, {"path": "secret.txt", "text": "y", "version": "0-0", "overwrite": True}, cookie)
    assert out[0] == 400 and (elsewhere / "secret.txt").read_text() == "outside"
