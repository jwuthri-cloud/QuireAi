/** One cell: gutter, body by kind, and the actions column. Memoised: a keystroke re-renders one cell. */

import { ChevronDown, ChevronRight, EyeOff, Pause, Pin, Play, Sparkles, Square } from "lucide-react";
import { memo, useEffect, useRef } from "react";
import type { Point } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { useUiActions } from "../notebook/ui";
import { FoldNote, FoldToggle } from "../outline/SectionFold";
import type { Cell, CheckpointCell, ContextReport, Turn } from "../protocol/types";
import { flagsOf } from "../sync/ops";
import { useClient } from "../sync/store";
import { AgentBody } from "./AgentBody";
import { CellMenu } from "./CellMenu";
import { CodeBody, MarkdownBody, RawBody } from "./bodies";

/** "paused": the cell runs under the debugger, and its code is stopped (in it, or in a cell it called). */
export type CellMark = "running" | "paused" | "queued" | "stale" | null;

export interface CellViewProps {
  cell: Cell;
  /**
   * 1-based place in the notebook: `@3` in a prompt means the cell at position 3. A cell of an arm has
   * the place it gets when its arm is kept; `@` never points into an arm.
   */
  position: number;
  /** Local text not yet on the server, if any. */
  draft: string | undefined;
  selected: boolean;
  editing: boolean;
  focusPoint: Point | null;
  mark: CellMark;
  /** Agent cells: the latest turn asked here, and the context packet it was sent with. */
  turn: Turn | undefined;
  report: ContextReport | undefined;
  /** Set while this cell holds an edit by Claude that the user has not kept or undone. */
  proposal: CheckpointCell | undefined;
  proposalTurn: string | undefined;
  /** Agent cells: the next cell is an agent cell too, so this question already has its follow-up. */
  hasReply: boolean;
  /** A text cell that starts with a heading: the number of cells in the section under it. Null for any other cell. */
  section: number | null;
  mentions: () => MentionData;
}

function Gutter({ cell, mark }: { cell: Cell; mark: CellMark }) {
  if (cell.kind === "agent") return <div className="cell-gutter">✦</div>;
  if (cell.kind !== "code") return <div className="cell-gutter" />;
  if (mark === "running") {
    return (
      <div className="cell-gutter" aria-label="Running">
        <span className="spinner" />
      </div>
    );
  }
  if (mark === "paused") {
    return (
      <div className="cell-gutter" aria-label="Paused in the debugger" title="Paused in the debugger">
        <Pause className="paused-mark" />
      </div>
    );
  }
  if (mark === "queued") return <div className="cell-gutter">[…]</div>;
  const count = `[${cell.execution_count ?? " "}]`;
  return (
    <div className="cell-gutter">
      {mark === "stale" ? (
        <span className="stale" title="Its inputs changed since it last ran">
          {count}
        </span>
      ) : (
        count
      )}
    </div>
  );
}

function Byline({ cell, proposal, turn }: { cell: Cell; proposal: CheckpointCell; turn: string }) {
  const client = useClient();
  const conflict = proposal.state === "conflict";
  return (
    <div className="byline">
      <span>
        ✦ {proposal.change === "created" ? "written" : "edited"} by Claude
        {conflict && " · you changed it afterwards"}
      </span>
      <span className="grow" />
      <button className="btn btn--sm btn--ghost" onClick={() => client.checkpoint(turn, "undo", [cell.id], conflict)}>
        {conflict ? "Undo anyway" : "Undo"}
      </button>
      <button className="btn btn--sm" onClick={() => client.checkpoint(turn, "keep", [cell.id])}>
        Keep
      </button>
    </div>
  );
}

/**
 * `folded`: a collapsed agent cell shows only what a short cell has room for: expand, and its flags.
 * `section`: the cell starts a section, which folds.
 */
function Actions({ cell, mark, folded, section }: { cell: Cell; mark: CellMark; folded: boolean; section: boolean }) {
  const actions = useUiActions();
  const flags = flagsOf(cell);
  const runs = (cell.kind === "code" || cell.kind === "agent") && !folded;
  return (
    <div className="cell-actions">
      {runs && (mark === "running" || mark === "paused") && (
        <button className="icon-btn" aria-label="Interrupt the kernel" onClick={() => actions.run("kernel.interrupt")}>
          <Square />
        </button>
      )}
      {runs && mark !== "running" && mark !== "paused" && (
        <button
          className="icon-btn"
          aria-label={cell.kind === "agent" ? "Ask Claude" : "Run cell"}
          onClick={() => actions.run("cell.run", cell.id)}
        >
          {cell.kind === "agent" ? <Sparkles /> : <Play />}
        </button>
      )}
      {cell.kind === "agent" && (
        <button
          className={flags.collapsed === true ? "icon-btn is-on" : "icon-btn"}
          aria-expanded={flags.collapsed !== true}
          aria-label={flags.collapsed === true ? "Expand" : "Collapse"}
          title={flags.collapsed === true ? "Expand (o)" : "Collapse (o)"}
          onClick={() => actions.run("cell.collapse", cell.id)}
        >
          {flags.collapsed === true ? <ChevronRight /> : <ChevronDown />}
        </button>
      )}
      {section && <FoldToggle cell={cell} />}
      {flags.pinned === true && (
        <button
          className="icon-btn is-on"
          aria-pressed
          aria-label="Pinned: always in Claude's context. Click to unpin."
          onClick={() => actions.run("cell.pin", cell.id)}
        >
          <Pin />
        </button>
      )}
      {flags.hidden === true && (
        <button
          className="icon-btn is-on"
          aria-pressed
          aria-label="Hidden from Claude. Click to show."
          onClick={() => actions.run("cell.hide", cell.id)}
        >
          <EyeOff />
        </button>
      )}
      {!folded && <CellMenu cell={cell} />}
    </div>
  );
}

export const CellView = memo(function CellView(props: CellViewProps) {
  const { cell, position, draft, selected, editing, focusPoint, mark, proposal, proposalTurn, section } = props;
  const actions = useUiActions();
  const root = useRef<HTMLElement>(null);
  const source = draft ?? cell.source;

  useEffect(() => {
    if (selected) root.current?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  const waiting = props.turn?.status === "queued" || props.turn?.status === "running";
  // A turn that is running stays open: its approval card must never be out of sight.
  const folded = cell.kind === "agent" && flagsOf(cell).collapsed === true && !waiting && !editing;

  const classes = ["cell"];
  if (cell.kind === "agent") classes.push("cell--agent");
  if (selected) classes.push("is-selected");
  if (editing) classes.push("is-editing");
  if (proposal !== undefined) classes.push("is-proposed");
  if (proposal?.change === "created") classes.push("is-new");
  if (flagsOf(cell).hidden === true) classes.push("is-hidden");

  const body = { cell, source, selected, editing, focusPoint };
  const diffBefore = proposal?.change === "edited" ? proposal.before : null;
  return (
    <section
      ref={root}
      className={classes.join(" ")}
      data-cell={cell.id}
      // Any click in the cell selects it; clicks on code or an editor go on to edit mode themselves.
      onMouseDown={() => {
        if (!selected) actions.select(cell.id);
      }}
    >
      {flagsOf(cell).arm === undefined ? (
        <span className="cell-pos" title={`Cell ${position}. In a question to Claude, @${position} points at it.`}>
          @{position}
        </span>
      ) : (
        <span className="cell-pos" title={`Cell ${position} once this arm is kept. Until then, @ in a question does not point into an arm.`}>
          #{position}
        </span>
      )}
      <Gutter cell={cell} mark={mark} />
      <div className="cell-body">
        {proposal !== undefined && proposalTurn !== undefined && (
          <Byline cell={cell} proposal={proposal} turn={proposalTurn} />
        )}
        {cell.kind === "code" && <CodeBody {...body} diffBefore={diffBefore} running={mark === "running" || mark === "paused"} />}
        {cell.kind === "markdown" && <MarkdownBody {...body} />}
        {section !== null && <FoldNote cell={cell} count={section} />}
        {cell.kind === "raw" && <RawBody {...body} />}
        {cell.kind === "agent" && (
          <AgentBody
            {...body}
            turn={props.turn}
            report={props.report}
            hasReply={props.hasReply}
            folded={folded}
            mentions={props.mentions}
          />
        )}
      </div>
      <Actions cell={cell} mark={mark} folded={folded} section={section !== null} />
    </section>
  );
});
