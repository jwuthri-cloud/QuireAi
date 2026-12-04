"""The adapters read real CLI output: recorded from codex-cli 0.166.0 and opencode 1.19.5 while neither
was logged in, then scrubbed (tests/fixtures/recorded)."""

import json
from pathlib import Path

from quire import protocol as p
from quire.agent.backends import codex, opencode
from quire.agent.backends.base import (
    Ended,
    SessionSpec,
    Text,
    TextStarted,
    ToolEnded,
    ToolStarted,
    prompt_for,
)
from quire.agent.bridge import Endpoint, ToolBridge
from quire.agent.tools import SPECS

RECORDED = Path(__file__).resolve().parents[1] / "fixtures" / "recorded"


def recorded(name):
    return [json.loads(line) for line in (RECORDED / name).read_text().splitlines()]


def spec():
    return SessionSpec(system_prompt="prompt", model=None, resume=None, cwd=Path("."), specs=SPECS, host=None)


def test_a_codex_turn_without_a_login_ends_with_the_401_and_the_fix():
    messages = recorded("codex_app_server_not_logged_in.jsonl")
    session = codex.CodexSession(spec(), "codex", ToolBridge())
    session._thread = next(m for m in messages if m.get("id") == 5)["result"]["thread"]["id"]
    events = []
    for message in messages:
        if "method" in message:
            events += session._translate(message["method"], message["params"])
    assert len(events) == 1 and isinstance(events[0], Ended)  # retries and warnings are not events
    ended = events[0]
    assert ended.session_id == session._thread and ended.usage is None
    assert ended.error.startswith(
        "unexpected status 401 Unauthorized: Missing bearer or basic authentication"
    )
    assert codex.with_fix(ended.error).endswith(codex.LOGIN_FIX)
    assert codex.with_fix("the model is busy") == "the model is busy"


def test_codex_lists_its_models_from_model_list():
    listed = next(m for m in recorded("codex_app_server_not_logged_in.jsonl") if m.get("id") == 3)["result"]
    models = codex.models_of(listed["data"] + [{"model": "secret", "displayName": "Hidden", "hidden": True}])
    assert models[0] == p.ModelOption(value=None, label="Default model")
    assert [(m.value, m.label) for m in models[1:]] == [
        (m["model"], m["displayName"]) for m in listed["data"]
    ]


def test_codex_items_become_events_and_the_notebook_tools_are_left_to_quire():
    session = codex.CodexSession(spec(), "codex", ToolBridge())
    session._thread = "t"
    translate = session._translate
    message = {"type": "agentMessage", "id": "m1", "text": "Hi"}
    assert translate("item/started", {"threadId": "t", "item": message}) == [TextStarted()]
    assert translate("item/completed", {"threadId": "t", "item": message}) == [Text("Hi")]  # no deltas came
    translate("item/agentMessage/delta", {"threadId": "t", "itemId": "m2", "delta": "Hel"})
    assert translate("item/completed", {"threadId": "t", "item": {**message, "id": "m2"}}) == []
    ours = {
        "type": "mcpToolCall",
        "id": "c1",
        "server": "nb",
        "tool": "read_cell",
        "arguments": {"cell": "1"},
    }
    assert translate("item/started", {"item": ours}) == []
    theirs = {**ours, "server": "docs", "tool": "search", "status": "failed"}
    assert translate("item/started", {"item": theirs}) == [
        ToolStarted(id="c1", name="docs.search", input={"cell": "1"})
    ]
    assert translate("item/completed", {"item": theirs}) == [ToolEnded(id="c1", error=True)]


def test_opencode_without_a_provider_has_no_model_and_its_error_gets_the_fix():
    messages = recorded("opencode_acp_no_provider.jsonl")
    capabilities = messages[0]["result"]["agentCapabilities"]
    assert capabilities["loadSession"] and capabilities["mcpCapabilities"]["http"]
    assert capabilities["promptCapabilities"]["image"]
    model = messages[1]["result"]["configOptions"][0]
    assert (model["id"], model["currentValue"], model["options"]) == ("model", "unknown/unknown", [])
    failure = messages[2]["error"]["message"]
    assert failure == "Internal error: OpenCode service failure"
    assert opencode.with_fix(failure).endswith(opencode.NO_MODEL_FIX)


def test_opencode_lists_its_models_from_opencode_models():
    output = "opencode/big-pickle\ngoogle-vertex/claude-haiku-4-5@20251001\n\nsome warning line\n"
    models = opencode.models_of(output)
    assert [m.value for m in models] == [
        None,
        "opencode/big-pickle",
        "google-vertex/claude-haiku-4-5@20251001",
    ]
    assert opencode.models_of("") == [p.ModelOption(value=None, label="Default model")]


def test_opencode_updates_become_events_and_the_notebook_tools_are_left_to_quire():
    session = opencode.OpencodeSession(spec(), "opencode", ToolBridge())
    translate = session._translate
    chunk = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hi"}}
    assert translate(chunk) == [TextStarted(), Text("Hi")]
    assert translate(chunk) == [Text("Hi")]  # the same block goes on
    ours = {"sessionUpdate": "tool_call", "toolCallId": "a", "title": "nb_list_cells", "rawInput": {}}
    assert (
        translate(ours) == []
        and translate({**ours, "sessionUpdate": "tool_call_update", "status": "completed"}) == []
    )
    theirs = {"sessionUpdate": "tool_call", "toolCallId": "b", "title": "bash", "rawInput": {"command": "ls"}}
    assert translate(theirs) == [ToolStarted(id="b", name="bash", input={"command": "ls"})]
    assert translate({"sessionUpdate": "tool_call_update", "toolCallId": "b", "status": "failed"}) == [
        ToolEnded(id="b", error=True)
    ]
    assert translate(chunk) == [TextStarted(), Text("Hi")]  # text after a tool call is a new block


def test_opencode_config_denies_every_tool_but_the_notebook_ones():
    config = opencode.config(Endpoint(url="http://127.0.0.1:1/mcp", token="secret"), "the prompt")
    assert config["permission"] == {"*": "deny", "nb_*": "allow"}
    assert config["agent"]["quire"]["prompt"] == "the prompt" and config["default_agent"] == "quire"
    assert "secret" not in json.dumps(config)  # the token is in the environment only
    assert config["mcp"]["nb"]["headers"] == {"Authorization": "Bearer {env:QUIRE_MCP_TOKEN}"}


def test_an_agent_that_is_not_claude_is_told_who_it_is():
    prompt = prompt_for("Codex", "You are Claude, working inside Quire.")
    assert prompt.startswith("You are Codex, not Claude.")
    assert prompt.endswith("\n\nYou are Claude, working inside Quire.")  # the user's prompt is kept whole
