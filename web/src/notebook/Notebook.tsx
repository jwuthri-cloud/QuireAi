/** The notebook column: cells, the seams between them, and the keyboard hints. */

import { Fragment, type ReactNode, useContext, useEffect, useMemo, useRef } from "react";
import { type CellMark, CellView } from "../cells/CellView";
import type { MentionData } from "../editor/mentions";
import { PROBE, useFittingColumns } from "../lib/columns";
import { type Folds, folds } from "../outline/sections";
import type { CellKind, CheckpointCell, Runtime, Turn } from "../protocol/types";
import { type NotebookState, turnsByCell } from "../sync/reducer";
import { useClient } from "../sync/store";
import { ArmsBlock } from "./ArmsBlock";
import { ArmScope, armKey, armStart, isBlock, openArm, positions, rows } from "./arms";
import { type UiState, useUiActions } from "./ui";

interface Proposal {
  entry: CheckpointCell;
  turn: string;
}

/** Cells that hold an edit by Claude which the user has not kept or undone yet. */
function openProposals(turns: readonly Turn[]): Map<string, Proposal> {
  const proposals = new Map<string, Proposal>();
  for (const turn of turns) {
    for (const entry of turn.checkpoint.cells) {
      if (entry.change !== "deleted" && (entry.state === "open" || entry.state === "conflict")) {
        proposals.set(entry.id, { entry, turn: turn.id });
      }
    }
  }
  return proposals;
}

function markOf(cellId: string, runtime: Runtime): CellMark {
  if (runtime.running === cellId) return runtime.debug?.paused === true ? "paused" : "running";
  if (runtime.queued.includes(cellId)) return "queued";
  if (runtime.stale.includes(cellId)) return "stale";
  return null;
}

/** Claude is at work in this turn: its approval card must never be out of sight. */
function atWork(turn: Turn | undefined): boolean {
  return turn?.status === "queued" || turn?.status === "running";
}

/** The bar that adds a cell at `index`. Inside an arm, the new cell is one of that arm's cells. */
function Seam({ index }: { index: number }) {
  const client = useClient();
  const actions = useUiActions();
  const arm = useContext(ArmScope);
  const add = (kind: CellKind) => actions.edit(client.insertCell(index, kind, "", arm));
  return (
    <div className="seam">
      <div className="seam-btns">
        <button className="btn" onClick={() => add("code")}>
          + Code
        </button>
        <button className="btn" onClick={() => add("markdown")}>
          + Text
        </button>
        {arm === null && (
          <button className="btn" onClick={() => add("agent")}>
            ✦ Ask Claude
          </button>
        )}
      </div>
    </div>
  );
}

function Hints() {
  return (
    <div className="hints">
      <span>
        <kbd>esc</kbd> command
      </span>
      <span>
        <kbd>↵</kbd> edit
      </span>
      <span>
        <kbd>⇧</kbd>
        <kbd>↵</kbd> run
      </span>
      <span>
        <kbd>a</kbd>
        <kbd>b</kbd> insert
      </span>
      <span>
        <kbd>d</kbd>
        <kbd>d</kbd> delete
      </span>
      <span>
        <kbd>x</kbd>
        <kbd>v</kbd> cut, paste
      </span>
      <span>
        <kbd>z</kbd> undo delete
      </span>
      <span>
        <kbd>y</kbd>
        <kbd>m</kbd>
        <kbd>r</kbd> code, text, raw
      </span>
      <span>
        <kbd>←</kbd>
        <kbd>→</kbd> fold, unfold a section
      </span>
      <span>
        <kbd>c</kbd> ask Claude here
      </span>
      <span>
        <kbd>⌘</kbd>
        <kbd>K</kbd> ask in the panel
      </span>
      <span>
        <kbd>⌘</kbd>
        <kbd>⇧</kbd>
        <kbd>P</kbd> commands
      </span>
    </div>
  );
}

interface NotebookProps {
  state: NotebookState;
  drafts: Readonly<Record<string, string>>;
  ui: UiState;
  mentions: () => MentionData;
}

/**
 * Puts the cells on the page. `views` holds every cell's view, in the order of the cells. A block of
 * arms takes the place of all its cells and shows those of the arm whose tab is open. `under` holds the
 * cells of the folded sections.
 */
function layout(
  state: NotebookState,
  ui: UiState,
  places: ReadonlyMap<string, number>,
  under: Folds["under"],
  views: ReactNode[],
): ReactNode[] {
  const turns = new Map(state.arm_turns.flatMap((turn) => (turn.arm === null ? [] : [[armKey(turn.arm), turn]])));
  return rows(state.cells).map((row) => {
    if (!isBlock(row)) return views[row.index];
    // Under a fold, the block is off the page as a whole. Not while one of its arms is at work.
    const busy = row.block.arms.some((arm) => atWork(turns.get(armKey({ group: row.block.id, id: arm.id }))));
    if (under.has(row.header.id) && !busy) return null;
    const open = openArm(row.block, ui.tabs);
    const start = armStart(row, open);
    return (
      <Fragment key={row.header.id}>
        <ArmsBlock
          row={row}
          position={places.get(row.header.id) ?? 0}
          open={open}
          turns={turns}
          live={state.runtime.arms}
          selected={ui.selected === row.header.id}
        >
          <Seam index={start} />
          {views.slice(start, start + (row.cells[open]?.length ?? 0))}
        </ArmsBlock>
        <Seam index={row.end} />
      </Fragment>
    );
  });
}

/** A hidden cell with one line of output: it tells the client how many characters fit on a line of
 * output, so the kernel lays its text out (a traceback's box, a log line) to this page. */
function OutputRuler() {
  const client = useClient();
  const box = useRef<HTMLDivElement>(null);
  const probe = useRef<HTMLSpanElement>(null);
  const columns = useFittingColumns(box, probe);
  useEffect(() => {
    client.outputColumns = columns;
  }, [client, columns]);
  return (
    <div className="cell out-ruler" aria-hidden="true">
      <div />
      <div className="cell-body">
        <div className="out" ref={box}>
          <pre className="out-stream">
            <span ref={probe}>{PROBE}</span>
          </pre>
        </div>
      </div>
    </div>
  );
}

export function Notebook({ state, drafts, ui, mentions }: NotebookProps) {
  const turns = useMemo(() => turnsByCell(state.turns), [state.turns]);
  const proposals = useMemo(() => openProposals(state.turns), [state.turns]);
  const places = useMemo(() => positions(state.cells), [state.cells]);
  const { sections, under } = useMemo(() => folds(state.cells), [state.cells]);
  return (
    <div className={state.cells.length === 0 ? "nb is-empty" : "nb"}>
      <OutputRuler />
      {state.cells.length === 0 && <p className="nb-empty">This notebook is empty. Add the first cell.</p>}
      <Seam index={0} />
      {layout(state, ui, places, under, state.cells.map((cell, index) => {
        const editing = ui.selected === cell.id && ui.mode === "edit";
        const turn = turns.get(cell.id);
        // Under a fold, a cell is off the page. Not while its text is typed or on its way to the server (a
        // heading that is being typed is not one at every keystroke), nor while Claude is at work in it.
        const typing = editing || drafts[cell.id] !== undefined;
        if (under.has(cell.id) && !typing && !atWork(turn)) return null;
        const proposal = proposals.get(cell.id);
        return (
          <Fragment key={cell.id}>
            <CellView
              cell={cell}
              position={places.get(cell.id) ?? index + 1}
              draft={drafts[cell.id]}
              selected={ui.selected === cell.id}
              editing={editing}
              focusPoint={editing ? ui.focusPoint : null}
              mark={markOf(cell.id, state.runtime)}
              turn={turn}
              report={turn === undefined ? undefined : state.reports[turn.id]}
              proposal={proposal?.entry}
              proposalTurn={proposal?.turn}
              hasReply={state.cells[index + 1]?.kind === "agent"}
              section={sections.get(cell.id) ?? null}
              mentions={mentions}
            />
            <Seam index={index + 1} />
          </Fragment>
        );
      }))}
      <Hints />
    </div>
  );
}
