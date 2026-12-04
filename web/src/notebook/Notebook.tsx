/** The notebook column: cells, the seams between them, and the keyboard hints. */

import { Fragment, useMemo } from "react";
import { type CellMark, CellView } from "../cells/CellView";
import type { MentionData } from "../editor/mentions";
import type { CellKind, CheckpointCell, Runtime, Turn } from "../protocol/types";
import { type NotebookState, turnsByCell } from "../sync/reducer";
import { useClient } from "../sync/store";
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
  if (runtime.running === cellId) return "running";
  if (runtime.queued.includes(cellId)) return "queued";
  if (runtime.stale.includes(cellId)) return "stale";
  return null;
}

function Seam({ index }: { index: number }) {
  const client = useClient();
  const actions = useUiActions();
  const add = (kind: CellKind) => actions.edit(client.insertCell(index, kind));
  return (
    <div className="seam">
      <div className="seam-btns">
        <button className="btn" onClick={() => add("code")}>
          + Code
        </button>
        <button className="btn" onClick={() => add("markdown")}>
          + Text
        </button>
        <button className="btn" onClick={() => add("agent")}>
          ✦ Ask Claude
        </button>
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

export function Notebook({ state, drafts, ui, mentions }: NotebookProps) {
  const turns = useMemo(() => turnsByCell(state.turns), [state.turns]);
  const proposals = useMemo(() => openProposals(state.turns), [state.turns]);
  return (
    <div className={state.cells.length === 0 ? "nb is-empty" : "nb"}>
      {state.cells.length === 0 && <p className="nb-empty">This notebook is empty. Add the first cell.</p>}
      <Seam index={0} />
      {state.cells.map((cell, index) => {
        const editing = ui.selected === cell.id && ui.mode === "edit";
        const turn = turns.get(cell.id);
        const proposal = proposals.get(cell.id);
        return (
          <Fragment key={cell.id}>
            <CellView
              cell={cell}
              position={index + 1}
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
              mentions={mentions}
            />
            <Seam index={index + 1} />
          </Fragment>
        );
      })}
      <Hints />
    </div>
  );
}
