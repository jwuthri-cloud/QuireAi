"""One running kernel.

Exactly one reader per channel: each reader files messages under the id of the request that caused
them, so concurrent executions never steal each other's messages.

Introspection (`evaluate`) runs on a kernel subshell when the kernel has them (ipykernel 7+), so the
agent can look at variables while a cell is running. Without subshells it waits for the main shell
and raises KernelBusy after a short timeout.

A request can name an arm (see kernel_helper): it then runs with that arm's variables.

The kernel's widget models (ipywidgets) live in `widgets`: comm messages go there, whatever request
caused them, and so does the output that an Output widget captures.

Rich output (see kernel_helper) is turned on when the kernel starts, unless the notebook says no.
"""

import ast
import asyncio
import importlib.metadata
import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from jupyter_client import AsyncKernelManager

from .interpreter import Interpreter, InterpreterSpecs, require_ipykernel
from .kernel_helper import ARM_KEY, COLUMNS_KEY, TABLE_MODULE
from .widgets import WidgetStore

KernelState = Literal["starting", "idle", "busy", "dead"]
IopubHandler = Callable[[str, dict[str, Any]], None]

WIDGET_FLUSH_SECONDS = 0.03  # captured output is batched this long, like the output of a cell
DEFAULT_COLUMNS = 100  # characters on a line of output, until a page says how many fit
RICH_START_SECONDS = 30.0  # the first import of rich in a cold environment
NO_DEBUGGER = "this kernel has no debugger (it needs ipykernel 6 or later, with debugpy)"
_LENT_PACKAGES = ("rich", "markdown_it", "mdurl")  # pygments, the other one rich needs, comes with IPython
HELPER_MODULE = "_quire_helper"
_HELPER_SOURCE = (Path(__file__).parent / "kernel_helper.py").read_text()
_TABLE_SOURCE = (Path(__file__).parent / "table_helper.py").read_text()  # the helper calls it for frames
_INSTALL_HELPER = (
    "import sys as _s, types as _t\n"
    f"_m = _t.ModuleType({TABLE_MODULE!r})\n"
    f"exec(compile({_TABLE_SOURCE!r}, {TABLE_MODULE!r}, 'exec'), _m.__dict__)\n"
    f"_s.modules[{TABLE_MODULE!r}] = _m\n"
    f"_m = _t.ModuleType({HELPER_MODULE!r})\n"
    f"exec(compile({_HELPER_SOURCE!r}, {HELPER_MODULE!r}, 'exec'), _m.__dict__)\n"
    f"_s.modules[{HELPER_MODULE!r}] = _m\n"
    "_m.install()\n"
    "del _s, _t, _m\n"
)


class KernelBusy(Exception):
    """The kernel is running a cell and cannot answer right now."""


class KernelDied(Exception):
    """The kernel process ended while a request was waiting."""


class EvaluationError(Exception):
    """An introspection expression raised inside the kernel."""


def _lent_folders() -> dict[str, str]:
    """Where Quire's own copy of each package that rich output needs is: lent to a kernel without rich."""
    folders = {}
    for name in _LENT_PACKAGES:
        spec = importlib.util.find_spec(name)
        assert spec is not None and spec.origin is not None, f"{name} is a dependency of Quire"
        folders[name] = str(Path(spec.origin).parent.parent)
    return folders


class KernelSession:
    def __init__(
        self,
        interpreter: Interpreter,
        cwd: Path,
        on_state: Callable[[KernelState], None],
        *,
        rich_output: bool = True,
    ) -> None:
        self.interpreter = interpreter
        self.cwd = cwd
        self.state: KernelState = "starting"
        self.columns = DEFAULT_COLUMNS
        self.rich: str | None = None  # one line for the page: the rich in use, or why output is plain
        self._rich_output = rich_output
        self._on_state = on_state
        self._km: AsyncKernelManager | None = None
        self._kc: Any = None
        self._subshell: str | None = None
        self._handlers: dict[str, IopubHandler] = {}
        self._replies: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._running = 0
        self.widgets = WidgetStore(self.send_comm)
        self._widget_flush: asyncio.TimerHandle | None = None
        self.no_debugger: str | None = None  # why this kernel cannot debug (quire.kernel.debugger)
        self.on_debug_event: Callable[[dict[str, Any]], None] | None = None

    # ---- lifecycle ----
    async def start(self) -> None:
        await asyncio.to_thread(require_ipykernel, self.interpreter)
        self._km = AsyncKernelManager(
            kernel_spec_manager=InterpreterSpecs(), kernel_name=self.interpreter.python
        )
        await self._km.start_kernel(cwd=str(self.cwd))
        await self._connect()

    async def _connect(self) -> None:
        assert self._km is not None
        self._kc = self._km.client()
        self._kc.start_channels()
        await self._kc.wait_for_ready(timeout=60)
        self._tasks = [
            asyncio.create_task(self._pump(self._kc.get_iopub_msg, self._on_iopub)),
            asyncio.create_task(self._pump(self._kc.get_shell_msg, self._on_reply)),
            asyncio.create_task(self._pump(self._kc.get_control_msg, self._on_reply)),
            asyncio.create_task(self._watch()),
        ]
        info = await self._request(self._kc.shell_channel, "kernel_info_request", {})
        debugs = "debugger" in info.get("supported_features", []) or info.get("debugger") is True
        self.no_debugger = None if debugs else NO_DEBUGGER
        self._subshell = None
        if "kernel subshells" in info.get("supported_features", []):
            created = await self._request(self._kc.control_channel, "create_subshell_request", {})
            self._subshell = created["subshell_id"]
        reply = await self.execute(_INSTALL_HELPER, silent=True)
        if reply["status"] != "ok":
            raise RuntimeError(f"could not install the inspection helper: {reply.get('evalue')}")
        self.rich = await self._start_rich() if self._rich_output else "off for this notebook"
        self._set_state("idle")

    async def _start_rich(self) -> str:
        call = f"rich_output({_lent_folders()!r}, {self.columns})"
        answer = await self.helper(call, timeout=RICH_START_SECONDS, on_main=True)
        if "error" in answer:
            return f"off: {answer['error']}"
        if answer["origin"] == "quire":
            return f"rich {importlib.metadata.version('rich')}, Quire's copy (the environment has none)"
        return f"rich {answer['version']}, from the notebook's environment"

    async def _disconnect(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks = []
        for future in self._replies.values():
            if not future.done():
                future.set_exception(KernelDied("the kernel was stopped"))
        self._replies.clear()
        self._handlers.clear()
        self._running = 0
        self._drop_widgets()
        if self._kc is not None:
            self._kc.stop_channels()
            self._kc = None

    def _drop_widgets(self) -> None:
        """The kernel process is gone, or about to be: so are its widget models."""
        if self._widget_flush is not None:
            self._widget_flush.cancel()
            self._widget_flush = None
        self.widgets.clear()

    async def shutdown(self) -> None:
        await self._disconnect()
        if self._km is not None:
            await self._km.shutdown_kernel(now=True)
            self._km = None
        self._set_state("dead")

    async def restart(self) -> None:
        assert self._km is not None
        self._set_state("starting")
        await self._disconnect()
        await self._km.restart_kernel(now=True)
        await self._connect()

    async def interrupt(self) -> None:
        if self._km is not None:
            await self._km.interrupt_kernel()

    @property
    def has_subshell(self) -> bool:
        return self._subshell is not None

    # ---- message routing ----
    def _set_state(self, state: KernelState) -> None:
        if state != self.state:
            self.state = state
            self._on_state(state)

    async def _pump(self, receive: Callable[[], Any], handle: Callable[[dict[str, Any]], None]) -> None:
        while True:
            handle(await receive())

    async def _watch(self) -> None:
        assert self._km is not None
        while await self._km.is_alive():
            await asyncio.sleep(1)
        for future in self._replies.values():
            if not future.done():
                future.set_exception(KernelDied("the kernel process ended"))
        self._drop_widgets()
        self._set_state("dead")

    def _on_iopub(self, message: dict[str, Any]) -> None:
        if message["msg_type"] == "debug_event":  # whatever request it follows
            if self.on_debug_event is not None:
                self.on_debug_event(message["content"])
            return
        if self.widgets.take(message):
            if self.widgets.pending and self._widget_flush is None:
                loop = asyncio.get_running_loop()
                self._widget_flush = loop.call_later(WIDGET_FLUSH_SECONDS, self._flush_widgets)
            return
        handler = self._handlers.get(message["parent_header"].get("msg_id", ""))
        if handler is not None:
            handler(message["msg_type"], message["content"])

    def _flush_widgets(self) -> None:
        self._widget_flush = None
        self.widgets.flush()

    def _on_reply(self, message: dict[str, Any]) -> None:
        future = self._replies.get(message["parent_header"].get("msg_id", ""))
        if future is not None and not future.done():
            future.set_result(message["content"])

    def _send(
        self,
        channel: Any,
        msg_type: str,
        content: dict[str, Any],
        subshell: str | None,
        metadata: dict[str, Any] | None = None,
        buffers: list[bytes] | None = None,
        replies: bool = True,
    ) -> str:
        message = self._kc.session.msg(msg_type, content, metadata=metadata)
        if subshell is not None:
            message["header"]["subshell_id"] = subshell
        if buffers:
            message["buffers"] = buffers
        msg_id = message["header"]["msg_id"]
        if replies:
            self._replies[msg_id] = asyncio.get_running_loop().create_future()
        channel.send(message)
        # A zmq socket tells its reader about new messages once (its file descriptor is edge-triggered),
        # and sending on the socket can use up that one signal for a reply that is just arriving. The
        # reply then stays unread for ever. Reading the socket's EVENTS option makes pyzmq look again.
        _ = channel.socket.EVENTS
        return msg_id

    async def _request(self, channel: Any, msg_type: str, content: dict[str, Any]) -> dict[str, Any]:
        msg_id = self._send(channel, msg_type, content, None)
        try:
            return await self._replies[msg_id]
        finally:
            self._replies.pop(msg_id, None)

    # ---- comms ----
    def send_comm(
        self,
        msg_type: str,
        comm_id: str,
        data: dict[str, Any],
        buffers: list[bytes],
        on_idle: Callable[[], None] | None = None,
    ) -> str:
        """Sends a comm message (`comm_msg`, `comm_close`) to the kernel, as a front end does, and returns
        its id. The kernel does not reply to one; `on_idle` is called once the kernel has handled it."""
        if self._kc is None:
            raise KernelDied("the kernel is not running")
        content = {"comm_id": comm_id, "data": data}
        msg_id = self._send(self._kc.shell_channel, msg_type, content, None, buffers=buffers, replies=False)
        if on_idle is not None:

            def route(kind: str, message: dict[str, Any]) -> None:
                if kind == "status" and message["execution_state"] == "idle":
                    del self._handlers[msg_id]
                    on_idle()

            self._handlers[msg_id] = route
        return msg_id

    # ---- execution ----
    async def execute(
        self,
        code: str,
        *,
        on_iopub: IopubHandler | None = None,
        silent: bool = False,
        store_history: bool = True,
        user_expressions: dict[str, str] | None = None,
        on_subshell: bool = False,
        arm: str | None = None,
    ) -> dict[str, Any]:
        """Runs code and returns the kernel's execute_reply content, after all its output has arrived.

        `silent` hides all output and never counts as a run. `store_history=False` keeps output but
        leaves the execution counter and the input history alone (used for scratch runs). With `arm`,
        the code runs with that arm's variables instead of the notebook's.
        """
        if self._kc is None:
            raise KernelDied("the kernel is not running")
        content = {
            "code": code,
            "silent": silent,
            "store_history": store_history and not silent,
            "user_expressions": user_expressions or {},
            "allow_stdin": False,
            # The executor stops the runs queued behind an error itself. The kernel's own rule would
            # also drop a request that arrives just after one, such as the next run of another arm.
            "stop_on_error": False,
        }
        subshell = self._subshell if on_subshell else None
        idle = asyncio.Event()

        def route(msg_type: str, message: dict[str, Any]) -> None:
            if msg_type == "status" and message["execution_state"] == "idle":
                idle.set()
            elif on_iopub is not None:
                on_iopub(msg_type, message)

        metadata: dict[str, Any] = {} if silent else {COLUMNS_KEY: self.columns}
        if arm is not None:
            metadata[ARM_KEY] = arm
        msg_id = self._send(self._kc.shell_channel, "execute_request", content, subshell, metadata or None)
        self._handlers[msg_id] = route
        counts = subshell is None and not silent
        if counts:
            self._running += 1
            self._set_state("busy")
        try:
            reply = await self._replies[msg_id]
            await idle.wait()
            return reply
        finally:
            self._handlers.pop(msg_id, None)
            self._replies.pop(msg_id, None)
            if counts:
                self._running -= 1
                if self._running == 0 and self.state == "busy":
                    self._set_state("idle")

    async def evaluate(self, expression: str, *, timeout: float | None = 5.0, on_main: bool = False) -> Any:
        """Evaluates an expression that returns a JSON string, without touching history or outputs.

        `on_main` runs it on the main shell, in turn with the cells: for calls that change kernel state.
        """
        call = self.execute("", silent=True, user_expressions={"r": expression}, on_subshell=not on_main)
        try:
            reply = await asyncio.wait_for(call, timeout)
        except TimeoutError:
            raise KernelBusy("the kernel is busy running a cell") from None
        result = reply.get("user_expressions", {}).get("r", {})
        if result.get("status") != "ok":
            raise EvaluationError(f"{result.get('ename')}: {result.get('evalue')}")
        return json.loads(ast.literal_eval(result["data"]["text/plain"]))

    async def helper(self, call: str, *, timeout: float | None = 5.0, on_main: bool = False) -> Any:
        """Calls a function of the injected helper, for example helper("variables()")."""
        expression = f"__import__({HELPER_MODULE!r}).{call}"
        return await self.evaluate(expression, timeout=timeout, on_main=on_main)

    async def query(self, msg_type: str, content: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        """Sends a request that only reads the kernel (`complete_request`, `inspect_request`) and returns
        its reply's content. Like `evaluate`, it goes to the subshell when there is one, so it is answered
        while a cell runs; it raises KernelBusy when no reply comes within `timeout` seconds."""
        if self._kc is None:
            raise KernelDied("the kernel is not running")
        msg_id = self._send(self._kc.shell_channel, msg_type, content, self._subshell)
        try:
            return await asyncio.wait_for(self._replies[msg_id], timeout)
        except TimeoutError:
            raise KernelBusy("the kernel did not answer in time") from None
        finally:
            self._replies.pop(msg_id, None)

    # ---- debugging (quire.kernel.debugger) ----
    async def debug_request(self, request: dict[str, Any], timeout: float) -> dict[str, Any]:
        """Sends one Debug Adapter Protocol request on the control channel and returns the content of its
        `debug_reply`. Raises TimeoutError when the kernel does not answer within `timeout` seconds."""
        if self._kc is None:
            raise KernelDied("the kernel is not running")
        call = self._request(self._kc.control_channel, "debug_request", request)
        return await asyncio.wait_for(call, timeout)
