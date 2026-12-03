"""Spike C: drive a Jupyter kernel directly with jupyter_client, started from an interpreter path.

Records the iopub message sequence of each scenario as a JSON fixture for the output-reducer tests,
and measures the things the design depends on:
  - a kernel started from an arbitrary interpreter path (no installed kernelspec)
  - display_id updates, clear_output(wait), stderr, errors, images, carriage-return progress
  - what happens to an introspection request while a cell is running (queued, or served by a subshell)
  - interrupt

One reader per channel routes messages by parent msg_id: two coroutines must never read the same channel.

Run: cd server && uv run python ../spikes/spike_c_kernel.py
"""

import asyncio
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from jupyter_client import AsyncKernelManager
from jupyter_client.kernelspec import KernelSpec, KernelSpecManager

FIXTURES = Path(__file__).resolve().parent.parent / "server" / "tests" / "fixtures" / "iopub"

PNG_HEX = (
    "89504e470d0a1a0a0000000d49484452000000010000000108020000009077"
    "53de0000000c4944415478da63f8cfc000000301010018dd8db00000000049454e44ae426082"
)

SCENARIOS = {
    "stream": 'import sys\nprint("out 1")\nprint("err 1", file=sys.stderr)\nprint("out 2")',
    "execute_result": "6 * 7",
    "display_update": (
        "from IPython.display import display, update_display, Markdown\n"
        'display(Markdown("v1"), display_id="d1")\n'
        'update_display(Markdown("v2"), display_id="d1")'
    ),
    "clear_output_wait": (
        "from IPython.display import clear_output\n"
        "for i in range(3):\n"
        "    clear_output(wait=True)\n"
        "    print(i)"
    ),
    "carriage_return": 'import sys\nfor i in range(3):\n    sys.stdout.write(f"\\r{i + 1}/3")\n    sys.stdout.flush()',
    "error": "def f():\n    return 1 / 0\nf()",
    "image": f'from IPython.display import Image\nImage(data=bytes.fromhex("{PNG_HEX}"))',
}


class InterpreterSpecs(KernelSpecManager):
    """Treats the kernel name as the path of a Python interpreter that has ipykernel installed."""

    def get_kernel_spec(self, kernel_name: str) -> KernelSpec:
        return KernelSpec(
            argv=[kernel_name, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            display_name=kernel_name,
            language="python",
        )


class Router:
    """Single reader per channel; messages are filed under the msg_id of the request that caused them."""

    def __init__(self, kc) -> None:
        self.kc = kc
        self.iopub: dict[str, list[dict]] = defaultdict(list)
        self.replies: dict[str, dict] = {}
        self.changed = asyncio.Condition()
        self.tasks = [asyncio.create_task(self._pump(kc.get_iopub_msg, self._on_iopub)),
                      asyncio.create_task(self._pump(kc.get_shell_msg, self._on_reply)),
                      asyncio.create_task(self._pump(kc.get_control_msg, self._on_reply))]

    async def _pump(self, receive, handle) -> None:
        while True:
            message = await receive()
            handle(message)
            async with self.changed:
                self.changed.notify_all()

    def _on_iopub(self, message: dict) -> None:
        self.iopub[message["parent_header"].get("msg_id", "")].append(message)

    def _on_reply(self, message: dict) -> None:
        self.replies[message["parent_header"].get("msg_id", "")] = message

    def send(self, channel, msg_type: str, content: dict, subshell: str | None = None) -> str:
        message = self.kc.session.msg(msg_type, content)
        if subshell is not None:
            message["header"]["subshell_id"] = subshell
        channel.send(message)
        return message["header"]["msg_id"]

    def execute(self, code: str, *, silent: bool = False, subshell: str | None = None) -> str:
        content = {"code": code, "silent": silent, "store_history": not silent,
                   "allow_stdin": False, "stop_on_error": True}
        return self.send(self.kc.shell_channel, "execute_request", content, subshell)

    def _idle(self, msg_id: str) -> bool:
        return any(m["msg_type"] == "status" and m["content"]["execution_state"] == "idle"
                   for m in self.iopub[msg_id])

    async def reply(self, msg_id: str, timeout: float = 60) -> dict:
        async with self.changed:
            await asyncio.wait_for(self.changed.wait_for(lambda: msg_id in self.replies), timeout)
        return self.replies[msg_id]

    async def done(self, msg_id: str, timeout: float = 60) -> tuple[dict, list[dict]]:
        """Waits for the shell reply and the idle status of one execution."""
        async with self.changed:
            await asyncio.wait_for(
                self.changed.wait_for(lambda: msg_id in self.replies and self._idle(msg_id)), timeout
            )
        slim = [{"msg_type": m["msg_type"], "content": m["content"]} for m in self.iopub[msg_id]]
        return self.replies[msg_id], slim

    def close(self) -> None:
        for task in self.tasks:
            task.cancel()


async def main() -> None:
    km = AsyncKernelManager(kernel_spec_manager=InterpreterSpecs(), kernel_name=sys.executable)
    await km.start_kernel()
    kc = km.client()
    kc.start_channels()
    router = None
    try:
        await kc.wait_for_ready(timeout=60)
        router = Router(kc)
        info = (await router.reply(router.send(kc.shell_channel, "kernel_info_request", {})))["content"]
        features = info.get("supported_features", [])
        print(f"[kernel] {info['implementation']} {info['implementation_version']} "
              f"protocol={info['protocol_version']} features={features}")

        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, code in SCENARIOS.items():
            reply, iopub = await router.done(router.execute(code))
            (FIXTURES / f"{name}.json").write_text(json.dumps({"code": code, "iopub": iopub}, indent=1) + "\n")
            print(f"[{name}] status={reply['content']['status']} iopub={[m['msg_type'] for m in iopub]}")

        # Introspection while a cell runs, on the main shell: it waits for the cell.
        cell = router.execute("import time\ntime.sleep(2)")
        await asyncio.sleep(0.3)
        started = time.monotonic()
        probe = router.execute("1", silent=True)
        await router.done(probe)
        print(f"[busy/main-shell] silent probe answered after {time.monotonic() - started:.2f} s "
              "(queued behind the 2 s cell)")
        await router.done(cell)

        # The same on a subshell (ipykernel 7+): answered while the cell is still running.
        if "kernel subshells" in features:
            created = await router.reply(router.send(kc.control_channel, "create_subshell_request", {}))
            subshell = created["content"]["subshell_id"]
            await router.done(router.execute("probe_value = 41"))
            cell = router.execute("import time\ntime.sleep(2)")
            await asyncio.sleep(0.3)
            started = time.monotonic()
            probe = router.execute("probe_value + 1", subshell=subshell)
            _, iopub = await router.done(probe)
            answer = next(m["content"]["data"]["text/plain"] for m in iopub if m["msg_type"] == "execute_result")
            print(f"[busy/subshell] answer={answer} after {time.monotonic() - started:.2f} s "
                  "while the 2 s cell was still running")
            await router.done(cell)
        else:
            print("[busy/subshell] not supported by this kernel")

        # Interrupt.
        cell = router.execute("import time\ntime.sleep(30)")
        await asyncio.sleep(0.5)
        started = time.monotonic()
        await km.interrupt_kernel()
        reply, iopub = await router.done(cell)
        (FIXTURES / "interrupt.json").write_text(
            json.dumps({"code": "import time\ntime.sleep(30)", "iopub": iopub}, indent=1) + "\n"
        )
        print(f"[interrupt] status={reply['content']['status']} ename={reply['content'].get('ename')} "
              f"after {time.monotonic() - started:.2f} s iopub={[m['msg_type'] for m in iopub]}")
    finally:
        if router is not None:
            router.close()
        kc.stop_channels()
        await km.shutdown_kernel(now=True)


asyncio.run(asyncio.wait_for(main(), timeout=90))
