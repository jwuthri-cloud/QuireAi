"""What Quire remembers about a notebook's chats with Claude between server runs.

Kept outside the notebook, in `~/.quire/sessions/<hash of the notebook path>/`: session ids and
transcripts do not belong in a file that is committed to git and shared.

`state.json` lists the chats; each chat's turns and Claude session are in `chats/<chat id>.json`.
"""

import hashlib
import json
import uuid
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..protocol import BackendId, ChatInfo, Turn

MAX_SAVED_TURNS = 50
TITLE_LENGTH = 80


class SavedLedger(BaseModel):
    primed: bool = False
    cells: dict[str, list[int]] = Field(default_factory=dict)
    variables: dict[str, str] = Field(default_factory=dict)


class SavedChat(BaseModel):
    """One chat: its turns, and the agent's session that holds the conversation."""

    prompt_version: str
    backend: BackendId = "claude"  # the agent the session belongs to (a file from before backends: Claude)
    session_id: str | None = None
    session_turns: int = 0
    ledger: SavedLedger = Field(default_factory=SavedLedger)
    turns: list[Turn] = Field(default_factory=list)


class SavedState(BaseModel):
    model: str | None = None  # the Claude model chosen in the UI
    models: dict[BackendId, str] = Field(default_factory=dict)  # the model chosen for each other agent
    backend: BackendId = "claude"  # the agent of the last chat: a new chat starts on it
    current: str | None = None  # id of the chat that was open
    chats: list[ChatInfo] = Field(default_factory=list)


def folder_for(notebook: Path) -> Path:
    digest = hashlib.sha256(str(notebook.resolve()).encode()).hexdigest()[:16]
    return Path.home() / ".quire" / "sessions" / digest


def new_chat_id() -> str:
    return uuid.uuid4().hex[:10]


def title_of(prompt: str) -> str:
    """A chat is named after its first question: one line, cut short."""
    line = " ".join(prompt.split())
    return line if len(line) <= TITLE_LENGTH else f"{line[: TITLE_LENGTH - 1]}…"


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_suffix(".tmp")
    temporary.write_text(text)
    temporary.replace(file)


class Sidecar:
    def __init__(self, folder: Path) -> None:
        self._file = folder / "state.json"
        self._chats = folder / "chats"

    def load(self) -> SavedState | None:
        """The saved state, or None when there is none or it cannot be read (then Claude starts fresh)."""
        try:
            data = json.loads(self._file.read_text())
            if isinstance(data, dict) and "turns" in data:
                return self._from_single_chat(data)
            return SavedState.model_validate(data)
        except (OSError, ValueError):  # ValueError: bad JSON, or a shape pydantic refuses
            return None

    def _from_single_chat(self, data: dict) -> SavedState:
        """A state file from before chats existed held one conversation: it becomes the first chat."""
        chat = SavedChat.model_validate(data)
        state = SavedState(model=data.get("model"))
        if chat.turns:
            last = chat.turns[-1]
            info = ChatInfo(
                id=new_chat_id(),
                title=title_of(chat.turns[0].prompt),
                updated_at=last.started_at + (last.seconds or 0),
                turns=len(chat.turns),
            )
            self.save_chat(info.id, chat)
            state.current, state.chats = info.id, [info]
        self.save(state)
        return state

    def save(self, state: SavedState) -> None:
        _write(self._file, state.model_dump_json())

    def load_chat(self, chat_id: str) -> SavedChat | None:
        """A chat's turns and session, or None when its file is gone or cannot be read."""
        try:
            return SavedChat.model_validate_json((self._chats / f"{chat_id}.json").read_text())
        except (OSError, ValidationError):
            return None

    def save_chat(self, chat_id: str, chat: SavedChat) -> None:
        chat.turns = chat.turns[-MAX_SAVED_TURNS:]
        _write(self._chats / f"{chat_id}.json", chat.model_dump_json())
