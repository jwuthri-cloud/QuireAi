"""What the fake agent CLIs share: JSON-RPC over stdio, an MCP client, and the test's scenario.

A fake CLI is started by Quire like the real one. The test describes what it does in a JSON file named
by FAKE_CLI_SCENARIO:

    {"turns": [[step, ...], ...], "log": "<file>", "state": "<file>", "logged_in": true}

Each turn of the chat takes the next list of steps: ["text", "..."], ["tool", name, arguments] (a call
of a notebook tool over MCP, as the real CLI makes it), ["hang"] (waits to be interrupted) and, for
Codex, ["fail"] (replays the recorded not-logged-in failure). Every message the fake receives is
appended to the log file; the state file outlives the process, as the CLI's own session store does.
"""

import json
import os
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

RECORDED = Path(__file__).resolve().parents[1] / "recorded"


class Scenario:
    def __init__(self) -> None:
        self.data = json.loads(Path(os.environ["FAKE_CLI_SCENARIO"]).read_text())
        self.log = Path(self.data["log"])
        self.state_file = Path(self.data["state"])

    def record(self, entry: dict[str, Any]) -> None:
        with self.log.open("a") as out:
            out.write(json.dumps(entry) + "\n")

    @property
    def state(self) -> dict[str, Any]:
        return json.loads(self.state_file.read_text()) if self.state_file.exists() else {"turns": 0}

    def save(self, state: dict[str, Any]) -> None:
        self.state_file.write_text(json.dumps(state))

    def next_turn(self) -> list[list[Any]]:
        state = self.state
        steps = self.data["turns"][state["turns"]]
        state["turns"] += 1
        self.save(state)
        return steps


class Rpc:
    """Line-delimited JSON-RPC on stdin and stdout, as the real CLIs speak it."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self._write = threading.Lock()
        self._answers: dict[int, Any] = {}
        self._answered = threading.Condition()
        self._next = 1000

    def send(self, message: dict[str, Any]) -> None:
        with self._write:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            sys.stdout.flush()

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send({"method": method, "params": params})

    def ask(self, method: str, params: dict[str, Any]) -> Any:
        """A request from the CLI to Quire; waits for the answer."""
        with self._answered:
            self._next += 1
            number = self._next
        self.send({"id": number, "method": method, "params": params})
        with self._answered:
            self._answered.wait_for(lambda: number in self._answers, timeout=30)
            return self._answers.pop(number)

    def messages(self):
        """Every request and notification from Quire. Answers to `ask` are taken out on the way."""
        for line in sys.stdin:
            message = json.loads(line)
            self.scenario.record({"in": message})
            if "method" not in message:
                with self._answered:
                    self._answers[message["id"]] = message.get("result", message.get("error"))
                    self._answered.notify_all()
                continue
            yield message


class Mcp:
    """An MCP client of Quire's tool endpoint, as the real CLIs use it: plain JSON over POST."""

    def __init__(self, url: str, token: str) -> None:
        self.url, self.token, self._id = url, token, 0

    def _post(self, message: dict[str, Any]) -> Any:
        request = urllib.request.Request(
            self.url,
            data=json.dumps(message).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        with urllib.request.urlopen(request, timeout=600) as response:
            body = response.read()
        return json.loads(body) if body else None

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._id += 1
        return self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})

    def start(self) -> list[str]:
        """The handshake a CLI makes when its session starts. Returns the tool names it found."""
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return [tool["name"] for tool in self.call("tools/list")["result"]["tools"]]
