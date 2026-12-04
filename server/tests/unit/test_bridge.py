"""The MCP endpoint that CLIs outside Quire use to reach the notebook tools."""

import asyncio
import http.client
import json
from urllib.parse import urlsplit

from quire.agent.bridge import ToolBridge
from quire.agent.tools import SPECS, ToolResult


def post(url, token, message, *, headers=None, method="POST"):
    """One HTTP request, the way a CLI sends it. Returns (status, JSON body or None)."""
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    fields = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token is not None:
        fields["Authorization"] = f"Bearer {token}"
    fields.update(headers or {})
    connection.request(
        method, parts.path, body=json.dumps(message) if message is not None else None, headers=fields
    )
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response.status, json.loads(body) if body else None


async def call(*args, **kwargs):
    return await asyncio.to_thread(post, *args, **kwargs)


async def test_a_cli_lists_and_calls_the_tools_of_its_own_conversation():
    bridge = ToolBridge()
    calls = []

    async def serve(name, arguments):
        calls.append((name, arguments))
        return ToolResult("2 cells\n#1 ...", images=[("image/png", "aGk=")])

    endpoint = await bridge.open(SPECS, serve)
    assert endpoint.url.startswith("http://127.0.0.1:") and endpoint.url.endswith("/mcp")

    status, answer = await call(
        endpoint.url,
        endpoint.token,
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
    )
    assert status == 200 and answer["result"]["protocolVersion"] == "2025-06-18"
    assert answer["result"]["capabilities"] == {"tools": {"listChanged": False}}
    status, answer = await call(
        endpoint.url, endpoint.token, {"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert (status, answer) == (202, None)
    _, answer = await call(
        endpoint.url,
        endpoint.token,
        {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
    )
    assert answer["result"]["protocolVersion"] == "2025-11-25"  # unknown: the newest one this server speaks

    _, answer = await call(endpoint.url, endpoint.token, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = {tool["name"]: tool for tool in answer["result"]["tools"]}
    assert set(tools) == {spec.name for spec in SPECS}
    assert tools["read_cell"]["inputSchema"]["required"] == ["cell"]
    assert tools["read_cell"]["annotations"] == {"readOnlyHint": True, "destructiveHint": False}
    assert tools["run_cell"]["annotations"] == {"readOnlyHint": False, "destructiveHint": True}

    request = {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "list_cells", "arguments": {}},
    }
    _, answer = await call(endpoint.url, endpoint.token, request)
    assert answer == {
        "jsonrpc": "2.0",
        "id": 4,
        "result": {
            "content": [
                {"type": "text", "text": "2 cells\n#1 ..."},
                {"type": "image", "data": "aGk=", "mimeType": "image/png"},
            ],
            "isError": False,
        },
    }
    unknown = {
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {"name": "start_arms", "arguments": {}},
    }
    _, answer = await call(endpoint.url, endpoint.token, unknown)  # not one of this conversation's tools
    assert answer["result"]["isError"] is True and calls == [("list_cells", {})]
    _, answer = await call(
        endpoint.url, endpoint.token, {"jsonrpc": "2.0", "id": 6, "method": "resources/list"}
    )
    assert answer["error"]["code"] == -32601
    await bridge.stop()


async def test_nothing_else_reaches_the_tools():
    bridge = ToolBridge()

    async def serve(name, arguments):
        raise AssertionError("must not be called")

    first = await bridge.open(SPECS, serve)
    second = await bridge.open(SPECS, serve)
    assert first.token != second.token and first.url == second.url  # one server, a token per conversation
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert (await call(first.url, None, ping))[0] == 401
    assert (await call(first.url, "made-up", ping))[0] == 401
    assert (await call(first.url, first.token, ping, headers={"Origin": "http://evil.example"}))[0] == 403
    assert (await call(first.url, first.token, ping, headers={"Host": "attacker.example"}))[0] == 403
    assert (await call(first.url.replace("/mcp", "/other"), first.token, ping))[0] == 404
    assert (await call(first.url, first.token, None, method="GET"))[0] == 405
    assert (await call(first.url, first.token, [ping]))[0] == 400  # no batches
    assert await call(first.url, first.token, ping) == (200, {"jsonrpc": "2.0", "id": 1, "result": {}})

    bridge.close(first)
    assert (await call(first.url, first.token, ping))[0] == 401  # a closed conversation is gone
    assert (await call(second.url, second.token, ping))[0] == 200
    await bridge.stop()


async def test_a_failing_tool_is_reported_to_the_agent():
    bridge = ToolBridge()

    async def serve(name, arguments):
        raise RuntimeError("boom")

    endpoint = await bridge.open(SPECS, serve)
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_cells"}}
    _, answer = await call(endpoint.url, endpoint.token, request)
    assert answer["error"] == {
        "code": -32603,
        "message": "list_cells failed inside Quire: RuntimeError: boom",
    }
    await bridge.stop()
