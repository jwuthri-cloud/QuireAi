"""Spike D: the Jupyter debug protocol (kernel protocol 5.5) against a real ipykernel, with Quire's helper.

Records, in the order they arrive, the control replies and the iopub messages of one debug session:
initialize, attach, debugInfo, dumpCell, setBreakpoints, configurationDone, an execute that stops on a
breakpoint, stackTrace, scopes, variables, the steps and continue, disconnect. It also measures what the
design depends on:
  - which frames the stack shows (the cell, the helper, IPython, ipykernel, debugpy)
  - whether a step walks into Quire's `print` (the helper module) and what `setDebuggerProperty` changes
  - a breakpoint in a function that an earlier cell defined, before the debugger started
  - whether a subshell answers while the main shell is paused
  - what an interrupt does to a paused kernel

The trimmed message flow is written to server/tests/fixtures/debug/session.json for the reducer tests.

Run: cd server && uv run python ../spikes/spike_d_debugger.py
"""

import asyncio
import json
import sys
import time
from pathlib import Path

from jupyter_client import AsyncKernelManager

from quire.kernel.interpreter import InterpreterSpecs
from quire.kernel.session import _INSTALL_HELPER, _lent_folders

FIXTURE = Path(__file__).resolve().parent.parent / "server" / "tests" / "fixtures" / "debug" / "session.json"

CELL_A = "def double(x):\n    y = x * 2\n    return y\n"
CELL_B = "a = 20\nb = double(a)\nprint(b)\nc = a + b\nc\n"


class Probe:
    def __init__(self, kc) -> None:
        self.kc = kc
        self.log: list[dict] = []  # every message, in order: {"channel", "msg_type", "parent", "content"}
        self.replies: dict[str, dict] = {}
        self.events: list[dict] = []
        self.idle: set[str] = set()
        self.changed = asyncio.Condition()
        self.seq = 0
        self.tasks = [
            asyncio.create_task(self._pump("iopub", kc.get_iopub_msg)),
            asyncio.create_task(self._pump("shell", kc.get_shell_msg)),
            asyncio.create_task(self._pump("control", kc.get_control_msg)),
        ]

    async def _pump(self, channel: str, receive) -> None:
        while True:
            message = await receive()
            parent = message["parent_header"].get("msg_id", "")
            entry = {
                "channel": channel,
                "msg_type": message["msg_type"],
                "parent": parent,
                "content": message["content"],
            }
            self.log.append(entry)
            if channel == "iopub":
                if message["msg_type"] == "debug_event":
                    self.events.append(message["content"])
                if message["msg_type"] == "status" and message["content"]["execution_state"] == "idle":
                    self.idle.add(parent)
            else:
                self.replies[parent] = message["content"]
            async with self.changed:
                self.changed.notify_all()

    def send(self, channel, msg_type: str, content: dict, subshell: str | None = None) -> str:
        message = self.kc.session.msg(msg_type, content)
        if subshell is not None:
            message["header"]["subshell_id"] = subshell
        channel.send(message)
        _ = channel.socket.EVENTS
        return message["header"]["msg_id"]

    async def wait(self, predicate, timeout: float) -> None:
        async with self.changed:
            await asyncio.wait_for(self.changed.wait_for(predicate), timeout)

    async def debug(self, command: str, arguments: dict | None = None, timeout: float = 15) -> dict:
        self.seq += 1
        content = {"type": "request", "seq": self.seq, "command": command, "arguments": arguments or {}}
        started = time.monotonic()
        msg_id = self.send(self.kc.control_channel, "debug_request", content)
        await self.wait(lambda: msg_id in self.replies, timeout)
        reply = self.replies[msg_id]
        print(f"  [{command}] {time.monotonic() - started:.2f} s success={reply.get('success')}")
        return reply

    def execute(self, code: str, subshell: str | None = None, silent: bool = False, **extra) -> str:
        content = {
            "code": code,
            "silent": silent,
            "store_history": not silent,
            "allow_stdin": False,
            "stop_on_error": False,
            **extra,
        }
        return self.send(self.kc.shell_channel, "execute_request", content, subshell)

    async def done(self, msg_id: str, timeout: float = 30) -> dict:
        await self.wait(lambda: msg_id in self.replies and msg_id in self.idle, timeout)
        return self.replies[msg_id]

    def begin(self) -> None:
        """A new session: stopped events are counted from here."""
        self.events = []

    async def stopped(self, count: int, timeout: float = 15) -> dict:
        """Waits for the `count`-th stopped event of the session."""
        await self.wait(lambda: sum(e.get("event") == "stopped" for e in self.events) >= count, timeout)
        return [e for e in self.events if e.get("event") == "stopped"][count - 1]

    def close(self) -> None:
        for task in self.tasks:
            task.cancel()


def frames_of(reply: dict) -> list[tuple[str, str, int]]:
    return [
        (frame["name"], (frame.get("source") or {}).get("path", "?"), frame["line"])
        for frame in reply["body"]["stackFrames"]
    ]


async def session(probe: Probe, km, subshell: str | None, dont_trace: bool) -> None:
    print(f"\n=== session (justMyCode and setDebuggerProperty dontTrace: {dont_trace}) ===")
    probe.begin()
    start_index = len(probe.log)
    await probe.done(probe.execute(CELL_A))  # defined before the debugger starts
    init = await probe.debug(
        "initialize",
        {
            "clientID": "quire",
            "clientName": "Quire",
            "adapterID": "python",
            "pathFormat": "path",
            "linesStartAt1": True,
            "columnsStartAt1": True,
            "supportsVariableType": True,
            "supportsVariablePaging": True,
            "supportsRunInTerminalRequest": False,
            "locale": "en",
        },
    )
    print("  initialize body keys:", sorted((init.get("body") or {}).keys())[:8], "...")
    attach = await probe.debug("attach", {"justMyCode": True} if dont_trace else {})
    print("  attach:", attach.get("success"), attach.get("message"))
    if dont_trace:
        prop = await probe.debug(
            "setDebuggerProperty", {"dontTraceStartPatterns": [], "dontTraceEndPatterns": ["_quire_helper"]}
        )
        print("  setDebuggerProperty:", prop.get("success"), prop.get("message"))
    info = await probe.debug("debugInfo")
    body = info["body"]
    print("  debugInfo:", {k: body[k] for k in ("isStarted", "hashMethod", "hashSeed", "tmpFilePrefix")})
    path_a = (await probe.debug("dumpCell", {"code": CELL_A}))["body"]["sourcePath"]
    path_b = (await probe.debug("dumpCell", {"code": CELL_B}))["body"]["sourcePath"]
    print("  paths:", path_a, path_b)
    for path, lines in ((path_a, [2]), (path_b, [2])):
        reply = await probe.debug(
            "setBreakpoints",
            {"source": {"path": path}, "breakpoints": [{"line": line} for line in lines], "sourceModified": False},
        )
        print("  setBreakpoints:", reply["body"]["breakpoints"])
    await probe.debug("configurationDone")
    run = probe.execute(CELL_B)
    stop = await probe.stopped(1)
    print("  stopped:", stop["body"])
    thread = stop["body"]["threadId"]
    trace = await probe.debug("stackTrace", {"threadId": thread})
    print("  stack (all frames):")
    for frame in frames_of(trace):
        print("    ", frame)
    top = trace["body"]["stackFrames"][0]["id"]
    scopes = await probe.debug("scopes", {"frameId": top})
    print("  scopes:", [(s["name"], s["variablesReference"]) for s in scopes["body"]["scopes"]])
    ref = scopes["body"]["scopes"][0]["variablesReference"]
    variables = await probe.debug("variables", {"variablesReference": ref})
    print("  variables:", [(v["name"], v.get("type"), v["value"][:30]) for v in variables["body"]["variables"]][:12])
    evaluate = await probe.debug("evaluate", {"expression": "a * 3", "frameId": top, "context": "repl"})
    print("  evaluate a * 3:", evaluate.get("body"))

    if subshell is not None:
        started = time.monotonic()
        asked = probe.execute("", subshell=subshell, silent=True, user_expressions={"r": "1 + 1"})
        try:
            reply = await probe.done(asked, timeout=4)
            print(f"  subshell while paused: answered in {time.monotonic() - started:.2f} s:",
                  reply["user_expressions"]["r"].get("data"))
        except TimeoutError:
            print("  subshell while paused: no answer in 4 s")

    print("  stepIn (into double):")
    await probe.debug("stepIn", {"threadId": thread})
    stop = await probe.stopped(2)
    print("   stopped:", stop["body"].get("reason"))
    print("   ", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:3])
    await probe.debug("stepOut", {"threadId": thread})
    stop = await probe.stopped(3)
    print("  stepOut stopped:", stop["body"].get("reason"))
    print("   ", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:2])
    await probe.debug("next", {"threadId": thread})  # onto the print line
    await probe.stopped(4)
    print("   next ->", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:2])
    await probe.debug("stepIn", {"threadId": thread})  # into Quire's print?
    await probe.stopped(5)
    print("   stepIn on print ->", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:3])
    stops = 5
    if frames_of(await probe.debug("stackTrace", {"threadId": thread}))[0][0] == "_print":
        await probe.debug("stepOut", {"threadId": thread})
        stops += 1
        await probe.stopped(stops)
        print("   stepOut of print ->", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:2])
    # Step over to the end of the cell, to see where stepping off the last line lands.
    for step in range(stops + 1, stops + 12):
        await probe.debug("next", {"threadId": thread})
        try:
            await probe.stopped(step, timeout=5)
        except TimeoutError:
            print("   next: no more stops (the cell ran to its end)")
            break
        print("   next ->", frames_of(await probe.debug("stackTrace", {"threadId": thread}))[:2])
    reply = await probe.done(run)
    print("  execute reply:", reply["status"], reply.get("execution_count"))
    outputs = [
        (m["msg_type"], m["content"].get("text") or m["content"].get("data", {}).get("text/plain"))
        for m in probe.log
        if m["channel"] == "iopub" and m["parent"] == run and m["msg_type"] in ("stream", "execute_result")
    ]
    print("  outputs of the run:", outputs)
    await probe.debug("disconnect", {"restart": False, "terminateDebuggee": False})
    if dont_trace:  # the settings Quire uses: this session is the fixture
        write_fixture(probe.log[start_index:], run, body["tmpFilePrefix"])


KEPT_EVENTS = ("initialized", "stopped", "continued", "terminated")


def write_fixture(log: list[dict], run: str, tmp_prefix: str) -> None:
    """The DAP replies and the main events of one session, with the paths of this machine replaced."""
    flow = [
        {k: m[k] for k in ("channel", "msg_type", "content")}
        for m in log
        if (m["msg_type"] == "debug_reply" and m["content"].get("command") != "initialize")
        or (m["msg_type"] == "debug_event" and m["content"].get("event") in KEPT_EVENTS)
        or (m["msg_type"] == "execute_reply" and m["parent"] == run)
    ]
    text = json.dumps({"cell_a": CELL_A, "cell_b": CELL_B, "flow": flow}, indent=1)
    site = str(Path(json.__file__).parent.parent)  # the standard library
    for real, placeholder in (
        (tmp_prefix, "/tmp/ipykernel_1/"),
        (str(Path(sys.prefix) / "lib"), "/env/lib"),
        (site, "/python/lib"),
        (str(Path.home()), "/home/user"),
    ):
        text = text.replace(real, placeholder)
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(text + "\n")
    print(f"  wrote {len(flow)} messages to {FIXTURE}")


async def paused_interrupt(probe: Probe, km) -> None:
    print("\n=== interrupt while paused ===")
    probe.begin()
    await probe.debug("initialize", {"clientID": "quire", "adapterID": "python", "pathFormat": "path",
                                     "linesStartAt1": True, "columnsStartAt1": True})
    await probe.debug("attach", {})
    code = "import time\nfor i in range(3):\n    time.sleep(0.1)\nprint('end')\n"
    path = (await probe.debug("dumpCell", {"code": code}))["body"]["sourcePath"]
    await probe.debug("setBreakpoints", {"source": {"path": path}, "breakpoints": [{"line": 3}]})
    await probe.debug("configurationDone")
    run = probe.execute(code)
    await probe.stopped(1)
    print("  paused; interrupting")
    await km.interrupt_kernel()
    try:
        reply = await probe.done(run, timeout=5)
        print("  after interrupt alone:", reply["status"], reply.get("ename"))
    except TimeoutError:
        print("  interrupt alone: no reply in 5 s; disconnecting")
        await probe.debug("disconnect", {"restart": False, "terminateDebuggee": False})
        reply = await probe.done(run, timeout=10)
        print("  after disconnect:", reply["status"], reply.get("ename"))
        return
    await probe.debug("disconnect", {"restart": False, "terminateDebuggee": False})


async def disconnect_paused(probe: Probe, km) -> None:
    print("\n=== disconnect while paused, then interrupt ===")
    probe.begin()
    await probe.debug("initialize", {"clientID": "quire", "adapterID": "python", "pathFormat": "path",
                                     "linesStartAt1": True, "columnsStartAt1": True})
    await probe.debug("attach", {})
    code = "import time\nfor i in range(30):\n    time.sleep(0.1)\nprint('end')\n"
    path = (await probe.debug("dumpCell", {"code": code}))["body"]["sourcePath"]
    await probe.debug("setBreakpoints", {"source": {"path": path}, "breakpoints": [{"line": 3}]})
    await probe.debug("configurationDone")
    run = probe.execute(code)
    await probe.stopped(1)
    await probe.debug("disconnect", {"restart": False, "terminateDebuggee": False})
    await asyncio.sleep(0.2)
    await km.interrupt_kernel()
    reply = await probe.done(run, timeout=10)
    print("  after disconnect + interrupt:", reply["status"], reply.get("ename"))
    after = await probe.done(probe.execute("1 + 1"))
    print("  next run:", after["status"])


async def main() -> None:
    km = AsyncKernelManager(kernel_spec_manager=InterpreterSpecs(), kernel_name=sys.executable)
    await km.start_kernel()
    kc = km.client()
    kc.start_channels()
    probe = None
    try:
        await kc.wait_for_ready(timeout=60)
        probe = Probe(kc)
        info_id = probe.send(kc.shell_channel, "kernel_info_request", {})
        await probe.wait(lambda: info_id in probe.replies, 30)
        info = probe.replies[info_id]
        features = info.get("supported_features", [])
        print(f"[kernel] {info['implementation']} {info['implementation_version']} "
              f"protocol={info['protocol_version']} debugger={info.get('debugger')} features={features}")
        subshell = None
        if "kernel subshells" in features:
            created_id = probe.send(kc.control_channel, "create_subshell_request", {})
            await probe.wait(lambda: created_id in probe.replies, 30)
            subshell = probe.replies[created_id]["subshell_id"]
        await probe.done(probe.execute(_INSTALL_HELPER, silent=True))
        lend = _lent_folders()
        await probe.done(probe.execute(f"__import__('_quire_helper').rich_output({lend!r}, 100)", silent=True))
        await session(probe, km, subshell, dont_trace=False)
        await session(probe, km, subshell, dont_trace=True)
        await paused_interrupt(probe, km)
        await disconnect_paused(probe, km)
    finally:
        if probe is not None:
            probe.close()
        kc.stop_channels()
        await km.shutdown_kernel(now=True)


asyncio.run(asyncio.wait_for(main(), timeout=240))
