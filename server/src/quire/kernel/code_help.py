"""Completion and inspection for the code editor: the kernel's own `complete_request` and
`inspect_request`, so IPython's completer and inspector see the live objects.

The requests go to the kernel's subshell when it has one, so they are answered while a cell runs. When
the kernel cannot answer (none runs, it is starting, it is busy and has no subshell, it is slow), the
answer is empty and the page offers what its editor finds by itself. That is not an error to report:
the user is typing, and the kernel never starts because of it.
"""

from typing import Any

from .. import protocol as p
from .session import KernelBusy, KernelDied, KernelSession

COMPLETE_TIMEOUT = 3.0  # seconds: the first completion imports jedi, which takes a moment
INSPECT_TIMEOUT = 3.0
MAX_MATCHES = 500  # more than anyone reads in a list; it keeps the message small
MAX_DOC_CHARS = 30_000  # the tooltip scrolls, but a huge docstring need not cross the socket whole
TYPES_KEY = "_jupyter_types_experimental"  # IPython's matches with their kind and signature


def _can_answer(session: KernelSession) -> bool:
    if session.state in ("dead", "starting"):
        return False
    # Without a subshell, the request would wait for the running cell, and hold up the cells after it.
    return session.state != "busy" or session.has_subshell


async def _query(
    session: KernelSession | None, msg_type: str, content: dict[str, Any], timeout: float
) -> dict[str, Any] | None:
    """The reply's content, or None when the kernel cannot answer now."""
    if session is None or not _can_answer(session):
        return None
    try:
        reply = await session.query(msg_type, content, timeout=timeout)
    except (KernelBusy, KernelDied):
        return None
    return reply if reply.get("status") == "ok" else None


def completions(reply: dict[str, Any]) -> tuple[int, int, list[p.Completion]]:
    """The range the matches replace and the matches, from a `complete_reply`. IPython gives each match
    its kind in the metadata; a match with another range than the reply's is left out (IPython lines
    them all up, so this happens only with other kernels)."""
    start, end = reply["cursor_start"], reply["cursor_end"]
    typed = reply.get("metadata", {}).get(TYPES_KEY)
    if typed is None:
        matches = [p.Completion(text=text) for text in reply["matches"]]
    else:
        matches = [
            p.Completion(
                text=item["text"],
                type=item.get("type") if item.get("type") not in (None, "", "<unknown>") else None,
                signature=item.get("signature") or None,
            )
            for item in typed
            if (item.get("start"), item.get("end")) == (start, end)
        ]
    return start, end, matches[:MAX_MATCHES]


def _cut(text: str) -> str:
    """A docstring that is too long ends at a line break, so no colour code is cut in two."""
    if len(text) <= MAX_DOC_CHARS:
        return text
    return text[: text.rfind("\n", 0, MAX_DOC_CHARS)] + "\n…"


async def complete(session: KernelSession | None, request: p.CompleteRequest) -> p.CompleteReply:
    content = {"code": request.code, "cursor_pos": request.cursor}
    reply = await _query(session, "complete_request", content, COMPLETE_TIMEOUT)
    if reply is None:
        return p.CompleteReply(id=request.id, start=request.cursor, end=request.cursor)
    start, end, matches = completions(reply)
    return p.CompleteReply(id=request.id, start=start, end=end, matches=matches)


async def inspect(session: KernelSession | None, request: p.InspectRequest) -> p.InspectReply:
    content = {"code": request.code, "cursor_pos": request.cursor, "detail_level": 0}
    reply = await _query(session, "inspect_request", content, INSPECT_TIMEOUT)
    text = reply.get("data", {}).get("text/plain", "") if reply is not None and reply.get("found") else ""
    return p.InspectReply(id=request.id, found=text != "", text=_cut(text))


async def answer(
    session: KernelSession | None, request: p.CompleteRequest | p.InspectRequest
) -> p.CompleteReply | p.InspectReply:
    if isinstance(request, p.CompleteRequest):
        return await complete(session, request)
    return await inspect(session, request)
