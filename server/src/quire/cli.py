"""`quire [folder or notebook]`: starts the local server and opens the browser.

`quire strip` is Git's clean filter instead: see quire.doc.strip.
"""

import argparse
import asyncio
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote

import uvicorn

from .agent.backends.base import Backend, find_cli
from .agent.backends.claude import ClaudeBackend
from .agent.backends.codex import CodexBackend
from .agent.backends.opencode import OpencodeBackend
from .agent.bridge import ToolBridge
from .agent.prompt import PromptStore
from .agent.session import NotebookAgent
from .agent.sidecar import folder_for
from .app import create_app
from .auth import Access
from .doc import strip
from .hub import Room

WEB_DIST = Path(__file__).resolve().parent / "static"  # the built web app (`npm run build` in web/)
DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")  # the Vite dev server


async def _check(backends: list[Backend]) -> None:
    """Asks each installed agent CLI, at once, whether it is logged in and which models it has."""
    await asyncio.gather(*(backend.refresh() for backend in backends))


def main() -> None:
    if sys.argv[1:] == ["strip"]:  # a folder named "strip" is served with `quire ./strip`
        strip.main()
        return
    parser = argparse.ArgumentParser(prog="quire", description="A notebook where Claude is a cell.")
    parser.add_argument("target", nargs="?", default=".", help="a folder, or a notebook to open")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", default=None, help="Claude model (default: your Claude Code default)")
    parser.add_argument("--dev", action="store_true", help="serve the API only, for the Vite dev server")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    target = Path(args.target).resolve()
    root, notebook = (target.parent, target.name) if target.suffix == ".ipynb" else (target, None)
    if not root.is_dir():
        parser.error(f"not a folder: {root}")
    if not args.dev and not WEB_DIST.is_dir():
        parser.error("the web app is not built: run `npm run build` in web/, or use --dev")

    claude = find_cli("claude")
    bridge = ToolBridge()  # the notebook tools over MCP, for Codex and opencode
    others = [CodexBackend(find_cli("codex"), bridge), OpencodeBackend(find_cli("opencode"), bridge)]
    asyncio.run(_check(others))

    prompts = PromptStore(Path.home() / ".quire" / "system_prompt.md")

    def make_agent(room: Room) -> NotebookAgent:
        return NotebookAgent(
            room,
            cli_path=claude,
            model=args.model,
            folder=folder_for(room.path),
            prompts=prompts,
            others=others,
        )

    access = Access(args.port, DEV_ORIGINS if args.dev else ())
    backends: list[Backend] = [ClaudeBackend(claude), *others]
    app = create_app(root, access, make_agent, None if args.dev else WEB_DIST, prompts, backends)
    front = DEV_ORIGINS[0] if args.dev else f"http://127.0.0.1:{args.port}"
    link = f"{front}/api/login?token={access.token}"
    if notebook is not None:
        link += f"&path={quote(notebook, safe='')}"
    print(f"Quire is serving {root}\n\n  {link}\n\nCtrl+C stops it.", flush=True)
    if not args.no_browser:
        webbrowser.open(link)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
