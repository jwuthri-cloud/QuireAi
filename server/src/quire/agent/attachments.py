"""Files attached to a panel message: Claude gets an image as an image and a text file as text.

Quire does not keep the files. They go to Claude with the turn, and the turn records their names. If the
Claude session is later replaced (context full, resume failed), Claude no longer has them.
"""

import base64
import binascii
from typing import Any

from .. import protocol as p
from ..context.tokens import clip

IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
MAX_BYTES = 5 * 1024 * 1024  # one file; also the most Claude takes for one image
MAX_TOTAL_BYTES = 10 * 1024 * 1024  # one message: as base64 it must fit a 16 MB WebSocket frame
TEXT_TOKENS = 20_000  # a text file longer than this is cut: head and tail stay


class AttachmentError(ValueError):
    """The user attached something Quire cannot send. The message is shown to them."""


def to_blocks(attachments: list[p.Attachment]) -> tuple[list[dict[str, Any]], list[p.AttachmentInfo]]:
    """The content blocks to send to Claude, and what the turn records about each file."""
    blocks: list[dict[str, Any]] = []
    infos: list[p.AttachmentInfo] = []
    total = 0
    for attachment in attachments:
        name = attachment.name
        try:
            raw = base64.b64decode(attachment.data, validate=True)
        except binascii.Error as error:
            raise AttachmentError(f"{name} did not arrive whole. Attach it again.") from error
        total += len(raw)
        if len(raw) > MAX_BYTES:
            raise AttachmentError(f"{name} is larger than 5 MB.")
        if total > MAX_TOTAL_BYTES:
            raise AttachmentError("The attached files are larger than 10 MB together.")
        if attachment.media_type in IMAGE_TYPES:
            source = {"type": "base64", "media_type": attachment.media_type, "data": attachment.data}
            blocks.append({"type": "image", "source": source})
        else:
            blocks.append({"type": "text", "text": _as_text(name, raw)})
        infos.append(p.AttachmentInfo(name=name, media_type=attachment.media_type, size=len(raw)))
    return blocks, infos


def _as_text(name: str, raw: bytes) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise AttachmentError(f"{name} is not an image (PNG, JPEG, GIF, WebP) or a text file.") from error
    if "\x00" in text:
        raise AttachmentError(f"{name} is not an image (PNG, JPEG, GIF, WebP) or a text file.")
    body = clip(text, TEXT_TOKENS, "The user attached a longer file: ask them for the part you need.")
    label = name.replace('"', "'").replace("\n", " ")
    return f'<attached-file name="{label}">\n{body}\n</attached-file>'
