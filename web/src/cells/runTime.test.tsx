import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { makeCell } from "../sync/testing";
import { RunInfo } from "./RunInfo";
import { runTimeOf } from "./runTime";

const ran = (execution: Record<string, unknown>) => makeCell("c", { metadata: { execution } });

describe("the times of a cell's last run", () => {
  it("reads what Quire's server writes", () => {
    const cell = ran({ "iopub.execute_input": "2026-12-05T16:00:00.000000Z", "shell.execute_reply": "2026-12-05T16:00:02.500000Z" });
    expect(runTimeOf(cell)).toEqual({ started: Date.parse("2026-12-05T16:00:00Z"), seconds: 2.5 });
    expect(runTimeOf(ran({ "iopub.execute_input": "2026-12-05T16:00:00.000000Z" }))?.seconds).toBeNull();
  });

  it("reads what JupyterLab and the ExecuteTime extension write", () => {
    const lab = ran({
      "iopub.status.busy": "2026-12-05T16:00:00.100Z",
      "iopub.execute_input": "2026-12-05T16:00:00.200Z",
      "shell.execute_reply.started": "2026-12-05T16:00:00.150Z",
      "shell.execute_reply": "2026-12-05T16:00:01.150Z",
      "iopub.status.idle": "2026-12-05T16:00:01.300Z",
    });
    expect(runTimeOf(lab)).toEqual({ started: Date.parse("2026-12-05T16:00:00.150Z"), seconds: 1 });
    const old = makeCell("c", { metadata: { ExecuteTime: { start_time: "2026-12-05T16:00:00.000Z", end_time: "2026-12-05T16:01:00.000Z" } } });
    expect(runTimeOf(old)?.seconds).toBe(60);
  });

  it("has nothing for a cell that never ran, or whose entry is not times", () => {
    expect(runTimeOf(makeCell("c"))).toBeNull();
    expect(runTimeOf(ran({ "iopub.execute_input": "soon" }))).toBeNull();
    expect(runTimeOf(makeCell("c", { metadata: { execution: "yes" } }))).toBeNull();
    // An end before the start (two clocks) is no time at all, not a negative one.
    const backwards = ran({ "iopub.execute_input": "2026-12-05T16:00:05Z", "shell.execute_reply": "2026-12-05T16:00:00Z" });
    expect(runTimeOf(backwards)?.seconds).toBe(0);
  });

  it("shows the last run under the code, and a timer while the cell runs", () => {
    const done = ran({ "iopub.execute_input": "2020-03-01T10:00:00Z", "shell.execute_reply": "2020-03-01T10:00:03.210Z" });
    const html = renderToString(<RunInfo cell={done} running={false} />);
    expect(html).toContain('<span class="run-took">3.2 s</span>');
    expect(html).toMatch(/ran <!-- -->\d+ \w+ 2020, \d\d:\d\d|ran <!-- -->\w+ \d+, 2020/);
    expect(html).toContain("Last run: ");

    const going = ran({ "iopub.execute_input": new Date(Date.now() - 65_000).toISOString() });
    expect(renderToString(<RunInfo cell={going} running />)).toMatch(/role="timer".*running · <!-- -->1 min [5-9] s/s);
    // Not running, and no end: the server stopped before the run did.
    expect(renderToString(<RunInfo cell={going} running={false} />)).toContain("no end recorded");
    // The run was asked for, but the server has not said yet that it started: still the run before.
    expect(renderToString(<RunInfo cell={done} running />)).toContain("run-took");
    expect(renderToString(<RunInfo cell={makeCell("c")} running />)).toBe("");
  });
});
