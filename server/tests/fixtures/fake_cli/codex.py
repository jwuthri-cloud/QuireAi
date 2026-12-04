"""A stand-in for `codex app-server`: the methods and notification shapes of codex-cli 0.166.0, from its
generated JSON schema and from recorded output (tests/fixtures/recorded). See common.py for scenarios."""

import json
import os
import sys
import threading

from common import RECORDED, Mcp, Rpc, Scenario

THREAD = "01a24316-dee4-76e2-be07-b38c3b2b9eb6"
RECORDING = [
    json.loads(line) for line in (RECORDED / "codex_app_server_not_logged_in.jsonl").read_text().splitlines()
]

scenario = Scenario()
rpc = Rpc(scenario)
stop = threading.Event()
mcp: Mcp | None = None


def answer(message, result):
    rpc.send({"id": message["id"], "result": result})


def item(kind, number, turn, **fields):
    return {"type": kind, "id": f"{turn}-{number}", **fields}


def run_turn(steps, turn):
    rpc.notify(
        "turn/started", {"threadId": THREAD, "turn": {"id": turn, "items": [], "status": "inProgress"}}
    )
    for number, step in enumerate(steps):
        if stop.is_set():
            break
        if step[0] == "text":
            message = item("agentMessage", number, turn, text=step[1], phase=None)
            rpc.notify("item/started", {"threadId": THREAD, "turnId": turn, "item": {**message, "text": ""}})
            half = len(step[1]) // 2
            for delta in (step[1][:half], step[1][half:]):
                params = {"threadId": THREAD, "turnId": turn, "itemId": message["id"], "delta": delta}
                rpc.notify("item/agentMessage/delta", params)
            rpc.notify("item/completed", {"threadId": THREAD, "turnId": turn, "item": message})
        elif step[0] == "tool":
            call = item(
                "mcpToolCall", number, turn, server="nb", tool=step[1], arguments=step[2], status="inProgress"
            )
            rpc.notify("item/started", {"threadId": THREAD, "turnId": turn, "item": call})
            result = mcp.call("tools/call", {"name": step[1], "arguments": step[2]})["result"]
            scenario.record({"tool": step[1], "result": result})
            status = "failed" if result["isError"] else "completed"
            done = {**call, "status": status, "result": result}
            rpc.notify("item/completed", {"threadId": THREAD, "turnId": turn, "item": done})
        elif step[0] == "own_tool":  # one of Codex's own tools, as when the user's config turns it on
            call = item("commandExecution", number, turn, command=step[1], status="inProgress")
            rpc.notify("item/started", {"threadId": THREAD, "turnId": turn, "item": call})
            done = {**call, "status": "declined"}
            rpc.notify("item/completed", {"threadId": THREAD, "turnId": turn, "item": done})
        elif step[0] == "hang":
            stop.wait(60)
        elif step[0] == "fail":
            for recorded in RECORDING:
                if recorded.get("method") in ("error", "turn/completed"):
                    params = {**recorded["params"], "threadId": THREAD}
                    if "turnId" in params:
                        params["turnId"] = turn
                    if "turn" in params:
                        params["turn"] = {**params["turn"], "id": turn}
                    rpc.notify(recorded["method"], params)
            return
    usage = {
        "inputTokens": 120,
        "cachedInputTokens": 20,
        "outputTokens": 9,
        "reasoningOutputTokens": 0,
        "totalTokens": 129,
    }
    token = {"total": usage, "last": usage, "modelContextWindow": 272000}
    rpc.notify("thread/tokenUsage/updated", {"threadId": THREAD, "turnId": turn, "tokenUsage": token})
    status = "interrupted" if stop.is_set() else "completed"
    rpc.notify(
        "turn/completed",
        {"threadId": THREAD, "turn": {"id": turn, "items": [], "status": status, "error": None}},
    )


def main():
    global mcp
    if sys.argv[1:] != ["app-server"]:
        sys.exit(f"the fake knows `app-server` only, not {sys.argv[1:]}")
    for message in rpc.messages():
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            answer(message, next(m["result"] for m in RECORDING if m.get("id") == 1))
        elif method == "account/read":
            account = {"type": "chatgpt", "email": "user@example.com", "planType": "plus"}
            answer(
                message,
                {"account": account if scenario.data["logged_in"] else None, "requiresOpenaiAuth": True},
            )
        elif method == "model/list":
            answer(message, next(m["result"] for m in RECORDING if m.get("id") == 3))
        elif method in ("thread/start", "thread/resume"):
            state = scenario.state
            if method == "thread/resume" and params["threadId"] not in state.get("threads", []):
                no_rollout = f"no rollout found for thread id {params['threadId']}"
                rpc.send({"id": message["id"], "error": {"code": -32600, "message": no_rollout}})
                continue
            config = params["config"]
            token = os.environ[config["mcp_servers.nb.bearer_token_env_var"]]
            mcp = Mcp(config["mcp_servers.nb.url"], token)
            scenario.record({"tools": mcp.start(), "env_has_token": True})
            state["threads"] = [THREAD]
            scenario.save(state)
            answer(
                message,
                {"thread": {"id": THREAD, "turns": []}, "model": params.get("model") or "gpt-6.1-sol"},
            )
        elif method == "turn/start":
            turn = f"turn-{scenario.state['turns']}"
            steps = scenario.next_turn()
            answer(message, {"turn": {"id": turn, "items": [], "status": "inProgress", "error": None}})
            stop.clear()
            threading.Thread(target=run_turn, args=(steps, turn), daemon=True).start()
        elif method == "turn/interrupt":
            stop.set()
            answer(message, {})
        elif "id" in message:
            rpc.send({"id": message["id"], "error": {"code": -32601, "message": f"unknown {method}"}})


main()
