"""A stand-in for `opencode models` and `opencode acp`: the ACP messages of opencode 1.19.5, from the
Agent Client Protocol schema and from recorded output (tests/fixtures/recorded). See common.py.

It reads the config Quire hands over in OPENCODE_CONFIG_CONTENT as opencode does: the MCP server of the
notebook tools, with `{env:NAME}` in its headers filled in from the environment.
"""

import json
import os
import re
import sys
import threading

from common import RECORDED, Mcp, Rpc, Scenario

RECORDING = [
    json.loads(line) for line in (RECORDED / "opencode_acp_no_provider.jsonl").read_text().splitlines()
]
MODELS = ["opencode/big-pickle", "google-vertex/claude-haiku-4-5@20251001"]
SESSION = "ses_dbce86768ffeewXo8p4VpCkmJz"

scenario = Scenario()
rpc = Rpc(scenario)
cancelled = threading.Event()
mcp: Mcp | None = None


def answer(message, result):
    rpc.send({"id": message["id"], "result": result})


def update(change):
    rpc.notify("session/update", {"sessionId": SESSION, "update": change})


def connect():
    """opencode connects to the MCP servers of its config when a session starts."""
    global mcp
    config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
    server = config["mcp"]["nb"]
    header = re.sub(
        r"\{env:(\w+)\}", lambda match: os.environ.get(match[1], ""), server["headers"]["Authorization"]
    )
    mcp = Mcp(server["url"], header.removeprefix("Bearer "))
    scenario.record(
        {
            "tools": mcp.start(),
            "config": config,
            "claude_code": os.environ.get("OPENCODE_DISABLE_CLAUDE_CODE"),
        }
    )


def session_result():
    recorded = next(m["result"] for m in RECORDING if m.get("id") == 2)
    options = [{"value": name, "name": name} for name in MODELS] if scenario.data["logged_in"] else []
    current = MODELS[0] if options else "unknown/unknown"
    model = {**recorded["configOptions"][0], "options": options, "currentValue": current}
    return {"sessionId": SESSION, "configOptions": [model, *recorded["configOptions"][1:]]}


def prompt(message):
    if not scenario.data["logged_in"]:
        rpc.send({"id": message["id"], "error": next(m["error"] for m in RECORDING if m.get("id") == 3)})
        return
    cancelled.clear()
    for number, step in enumerate(scenario.next_turn()):
        if cancelled.is_set():
            break
        if step[0] == "text":
            update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": step[1]}})
        elif step[0] == "tool":
            call = f"call_{number}"
            title = f"nb_{step[1]}"
            update(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": call,
                    "title": title,
                    "kind": "other",
                    "status": "pending",
                    "rawInput": step[2],
                }
            )
            result = mcp.call("tools/call", {"name": step[1], "arguments": step[2]})["result"]
            scenario.record({"tool": step[1], "result": result})
            status = "failed" if result["isError"] else "completed"
            update({"sessionUpdate": "tool_call_update", "toolCallId": call, "status": status})
        elif step[0] == "ask_tool":  # a tool whose rule says `ask`: opencode asks the client first
            options = [
                {"optionId": "once", "name": "Allow", "kind": "allow_once"},
                {"optionId": "reject", "name": "Reject", "kind": "reject_once"},
            ]
            outcome = rpc.ask(
                "session/request_permission",
                {"sessionId": SESSION, "options": options, "toolCall": {"toolCallId": "p", "title": step[1]}},
            )
            scenario.record({"permission": step[1], "outcome": outcome})
        elif step[0] == "hang":
            cancelled.wait(60)
    update({"sessionUpdate": "usage_update", "used": 1800, "size": 200000})
    answer(message, {"stopReason": "cancelled" if cancelled.is_set() else "end_turn"})


def main():
    if sys.argv[1:] == ["models"]:
        print("\n".join(MODELS if scenario.data["logged_in"] else []))
        return
    if sys.argv[1:2] != ["acp"]:
        sys.exit(f"the fake knows `models` and `acp` only, not {sys.argv[1:]}")
    for message in rpc.messages():
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            answer(message, next(m["result"] for m in RECORDING if m.get("id") == 1))
        elif method == "session/new":
            connect()
            state = scenario.state
            state["sessions"] = [SESSION]
            scenario.save(state)
            answer(message, session_result())
        elif method == "session/load":
            if params["sessionId"] not in scenario.state.get("sessions", []):
                rpc.send(
                    {"id": message["id"], "error": next(m["error"] for m in RECORDING if m.get("id") == 4)}
                )
                continue
            connect()
            update(
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "(replayed)"}}
            )
            answer(message, {"configOptions": session_result()["configOptions"]})
        elif method == "session/set_config_option":
            answer(message, {"configOptions": session_result()["configOptions"]})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(message,), daemon=True).start()
        elif method == "session/cancel":
            cancelled.set()
        elif "id" in message:
            rpc.send({"id": message["id"], "error": {"code": -32601, "message": f"unknown {method}"}})


main()
