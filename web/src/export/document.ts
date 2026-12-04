/** What an export holds: the notebook as it is on the page now, with the edits that are not saved yet. */

import { armKey } from "../notebook/arms";
import type { ArmInfo, ArmsBlock, Cell, Turn } from "../protocol/types";
import { flagsOf } from "../sync/ops";
import { type NotebookState, turnsByCell } from "../sync/reducer";

export interface ExportDoc {
  /** The notebook's name: its file name without the folder and `.ipynb`. */
  name: string;
  /** Every cell, in order. Folded, collapsed and hidden cells too: those are view settings. */
  cells: readonly Cell[];
  /** The latest turn asked from each agent cell in this session, by cell id. */
  turns: ReadonlyMap<string, Turn>;
  /** The work of each arm in this session, by arm key. */
  armTurns: ReadonlyMap<string, Turn>;
}

export function notebookName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1).replace(/\.ipynb$/i, "");
}

export function fileName(name: string, extension: "py" | "html"): string {
  return `${name}.${extension}`;
}

/** `sourceOf` gives a cell's text with its local draft, as the page shows it. */
export function exportDocOf(state: NotebookState, sourceOf: (cell: Cell) => string): ExportDoc {
  return {
    name: notebookName(state.path),
    cells: state.cells.map((cell) => ({ ...cell, source: sourceOf(cell) })),
    turns: turnsByCell(state.turns),
    armTurns: new Map(state.arm_turns.flatMap((turn) => (turn.arm === null ? [] : [[armKey(turn.arm), turn]]))),
  };
}

/** The answer an agent cell shows: the turn of this session, else the one stored in the file. */
export function answerOf(doc: ExportDoc, cell: Cell): string {
  const turn = doc.turns.get(cell.id);
  return turn === undefined ? (flagsOf(cell).answer ?? "") : turn.answer;
}

/** What an arm did and found: its work in this session, else its verdict stored in the file. */
export function verdictOf(doc: ExportDoc, block: ArmsBlock, arm: ArmInfo): string {
  const turn = doc.armTurns.get(armKey({ group: block.id, id: arm.id }));
  return turn === undefined ? arm.verdict : turn.answer;
}
