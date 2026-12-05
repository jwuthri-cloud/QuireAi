/** Under the code of a cell: how long its last run took and when it was, or for how long it has run. */

import { Timer } from "lucide-react";
import { formatDuration, formatExact, formatWhen } from "../lib/format";
import { useNow } from "../lib/useNow";
import type { Cell } from "../protocol/types";
import { type RunTime, runTimeOf } from "./runTime";

function Running({ started }: { started: number }) {
  const seconds = Math.max(0, Math.floor((useNow(1000) - started) / 1000));
  return (
    <p className="run-info run-info--live" role="timer" aria-label="Running">
      <Timer aria-hidden="true" />
      running · {seconds < 10 ? `${seconds} s` : formatDuration(seconds)}
    </p>
  );
}

function LastRun({ run }: { run: RunTime }) {
  const now = new Date(useNow(30_000));
  const when = new Date(run.started);
  const exact = formatExact(when);
  if (run.seconds === null) {
    return (
      <p className="run-info" title={`Last run started ${exact}. Its end was not recorded.`}>
        <Timer aria-hidden="true" />
        started {formatWhen(when, now)} · no end recorded
      </p>
    );
  }
  return (
    <p className="run-info" title={`Last run: ${exact}, for ${formatDuration(run.seconds)}`}>
      <Timer aria-hidden="true" />
      <span className="run-took">{formatDuration(run.seconds)}</span>
      <span aria-hidden="true">·</span>
      ran {formatWhen(when, now)}
    </p>
  );
}

export function RunInfo({ cell, running }: { cell: Cell; running: boolean }) {
  const run = runTimeOf(cell);
  if (run === null) return null;
  // Until the server says that this run started, the cell still has the times of the run before.
  return running && run.seconds === null ? <Running started={run.started} /> : <LastRun run={run} />;
}
