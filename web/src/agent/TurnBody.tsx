/** What Claude did in one turn: tool trace, approval, answer, and the Keep/Undo strip. Used by cells and the panel. */

import { Fragment, type ReactNode, useState } from "react";
import { Markdown } from "../lib/Markdown";
import { formatSeconds, plural } from "../lib/format";
import { splitMentions } from "../lib/mentions";
import { useUiActions } from "../notebook/ui";
import type { KernelEffects, PermissionRequest, ToolCall, Turn } from "../protocol/types";
import { useClient } from "../sync/store";

/** A prompt with its `@cell` and `$variable` mentions shown as chips. */
export function PromptText({ text }: { text: string }) {
  return splitMentions(text).map((part, index) =>
    typeof part === "string" ? (
      <Fragment key={index}>{part}</Fragment>
    ) : (
      <span key={index} className="mention">
        {part.text}
      </span>
    ),
  );
}

export function turnStatusText(turn: Turn): string {
  switch (turn.status) {
    case "queued":
      return "queued";
    case "running":
      return turn.permission === null ? "working…" : "waiting for you";
    case "done":
      return turn.seconds === null ? "done" : formatSeconds(turn.seconds);
    case "error":
      return "failed";
    case "interrupted":
      return "stopped";
  }
}

const INPUT_KEYS = ["code", "source", "name", "cell", "query"];

/** One line that says what a tool call was about. */
function shortInput(input: Record<string, unknown>): string {
  for (const key of INPUT_KEYS) {
    const value = input[key];
    if (typeof value === "string" && value !== "") return value.split("\n")[0]!;
  }
  const rest = JSON.stringify(input);
  return rest === "{}" ? "" : rest;
}

const STATUS_TEXT: Record<ToolCall["status"], string> = {
  run: "running",
  wait: "needs you",
  done: "",
  error: "failed",
  denied: "denied",
};

const TRACE_LIMIT = 6;
const TRACE_TAIL = 3;

function ToolTrace({ tools, live }: { tools: ToolCall[]; live: boolean }) {
  const actions = useUiActions();
  const [open, setOpen] = useState(false);
  const folds = !live && tools.length > TRACE_LIMIT;
  const shown = folds && !open ? tools.slice(-TRACE_TAIL) : tools;
  return (
    <>
      {folds && (
        <button className="more more--trace" onClick={() => setOpen(!open)}>
          {open ? "Show the last steps only" : `Show all ${tools.length} steps`}
        </button>
      )}
      <ol className="trace">
        {shown.map((call) => (
          <li key={call.id} className={`tool is-${call.status}`}>
            {call.cell === null ? (
              <span className="name">{call.name}</span>
            ) : (
              <button className="name" title="Go to the cell" onClick={() => actions.select(call.cell)}>
                {call.name}
              </button>
            )}
            <span className="arg">{shortInput(call.input)}</span>
            <span className="meta">{call.summary || STATUS_TEXT[call.status]}</span>
          </li>
        ))}
      </ol>
    </>
  );
}

function PermissionCard({ request }: { request: PermissionRequest }) {
  const client = useClient();
  const [note, setNote] = useState("");
  return (
    <div className="approval" role="group" aria-label="Claude asks for your permission">
      <div className="what">{request.title}</div>
      {request.detail !== "" && (
        // Code to run is shown as it is; the list of arms to start is text, so its lines wrap.
        <pre className={request.tool === "start_arms" ? "approval-detail is-text" : "approval-detail"}>
          {request.detail}
        </pre>
      )}
      <input
        className="approval-note"
        value={note}
        onChange={(event) => setNote(event.target.value)}
        placeholder="If you deny: a note for Claude (optional)"
        aria-label="Note for Claude if you deny"
      />
      <div className="row">
        <button className="btn btn--sm btn--primary" onClick={() => client.answerPermission(request.id, true, null)}>
          Allow
        </button>
        <button
          className="btn btn--sm btn--ghost"
          onClick={() => client.answerPermission(request.id, false, note.trim() === "" ? null : note.trim())}
        >
          Deny
        </button>
      </div>
    </div>
  );
}

function names(list: string[]): ReactNode {
  return list.map((name, index) => (
    <Fragment key={name}>
      {index > 0 && ", "}
      <code>{name}</code>
    </Fragment>
  ));
}

function KernelEffectsLine({ kernel }: { kernel: KernelEffects }) {
  const ran = [
    kernel.ran.length > 0 ? plural(kernel.ran.length, "cell") : null,
    kernel.scratch > 0 ? `${kernel.scratch} scratch` : null,
  ].filter((part) => part !== null);
  return (
    <div>
      <b>Kernel effects</b> · ran {ran.join(", ")}
      {kernel.new.length > 0 && <> · new: {names(kernel.new)}</>}
      {kernel.rebound.length > 0 && <> · rebound: {names(kernel.rebound)}</>}
      {" · cannot be undone"}
    </div>
  );
}

function TurnFoot({ turn }: { turn: Turn }) {
  const client = useClient();
  const { cells, kernel } = turn.checkpoint;
  const touchedKernel = kernel.ran.length > 0 || kernel.scratch > 0;
  if (cells.length === 0 && !touchedKernel) return null;
  const count = (change: string) => cells.filter((cell) => cell.change === change).length;
  const edits = [
    count("created") > 0 ? `${count("created")} new` : null,
    count("edited") > 0 ? `${count("edited")} edited` : null,
    count("deleted") > 0 ? `${count("deleted")} deleted` : null,
  ].filter((part) => part !== null);
  const open = cells.filter((cell) => cell.state === "open").length;
  const conflicts = cells.filter((cell) => cell.state === "conflict").length;
  const settled = open === 0 && conflicts === 0 && cells.length > 0;
  return (
    <footer className="turn-foot">
      <div className="effects">
        {touchedKernel && <KernelEffectsLine kernel={kernel} />}
        {cells.length > 0 && (
          <div>
            <b>Edits</b> · {edits.join(", ")}
            {settled && ` · ${cells.every((cell) => cell.state === "undone") ? "undone" : "settled"}`}
            {conflicts > 0 && ` · ${plural(conflicts, "cell")} changed by you afterwards`}
          </div>
        )}
      </div>
      {open > 0 && (
        <>
          <button className="btn btn--sm btn--ghost" onClick={() => client.checkpoint(turn.id, "undo")}>
            Undo all
          </button>
          <button className="btn btn--sm btn--primary" onClick={() => client.checkpoint(turn.id, "keep")}>
            Keep all
          </button>
        </>
      )}
    </footer>
  );
}

function Thinking({ text }: { text: string }) {
  return (
    <details className="thinking">
      <summary>Thinking</summary>
      <div>{text}</div>
    </details>
  );
}

export function TurnBody({ turn }: { turn: Turn }) {
  const live = turn.status === "running" || turn.status === "queued";
  return (
    <>
      {turn.thinking !== "" && <Thinking text={turn.thinking} />}
      {turn.tools.length > 0 && <ToolTrace tools={turn.tools} live={live} />}
      {turn.permission !== null && <PermissionCard request={turn.permission} />}
      {turn.answer !== "" && (
        <div className="prose answer">
          <Markdown text={turn.answer} />
        </div>
      )}
      {live && turn.permission === null && <span className="caret" role="status" aria-label="Claude is working" />}
      {turn.error !== null && <pre className="out-error turn-error">{turn.error}</pre>}
      <TurnFoot turn={turn} />
    </>
  );
}
