"""The saved chats of a notebook."""

import json

from quire.agent.sidecar import SavedChat, SavedState, Sidecar, title_of
from quire.protocol import ChatInfo, Turn


def test_state_and_chats_round_trip(tmp_path):
    sidecar = Sidecar(tmp_path)
    assert sidecar.load() is None and sidecar.load_chat("0123456789") is None
    info = ChatInfo(id="0123456789", title="why?", updated_at=5.0, turns=1)
    sidecar.save(SavedState(model="opus", current=info.id, chats=[info]))
    sidecar.save_chat(
        info.id, SavedChat(prompt_version="1", session_id="s", turns=[Turn(id="t", prompt="why?")])
    )
    assert sidecar.load() == SavedState(model="opus", current=info.id, chats=[info])
    chat = sidecar.load_chat(info.id)
    assert chat is not None and (chat.session_id, chat.turns[0].prompt) == ("s", "why?")

    (tmp_path / "state.json").write_text("{not json")
    assert sidecar.load() is None  # unreadable: Claude starts fresh


def test_a_state_file_from_before_chats_becomes_the_first_chat(tmp_path):
    turns = [
        Turn(id="a", prompt="what is in df?", started_at=100.0, seconds=2.0).model_dump(),
        Turn(id="b", prompt="plot it", started_at=200.0, seconds=3.0).model_dump(),
    ]
    old = {
        "prompt_version": "1",
        "session_id": "s-1",
        "model": "haiku",
        "ledger": {"primed": True},
        "turns": turns,
    }
    (tmp_path / "state.json").write_text(json.dumps(old))
    sidecar = Sidecar(tmp_path)
    state = sidecar.load()
    assert state is not None and state.model == "haiku" and len(state.chats) == 1
    info = state.chats[0]
    assert (info.id, info.title, info.updated_at, info.turns) == (state.current, "what is in df?", 203.0, 2)
    chat = sidecar.load_chat(info.id)
    assert chat is not None and (chat.session_id, chat.ledger.primed, len(chat.turns)) == ("s-1", True, 2)
    assert sidecar.load() == state  # converted once: the file now has the new shape


def test_a_chat_is_named_after_its_first_question():
    assert title_of("  why is\n the loss   flat? ") == "why is the loss flat?"
    assert title_of("x" * 200) == "x" * 79 + "…"
