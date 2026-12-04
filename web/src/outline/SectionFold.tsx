/** The fold of a section, on the heading cell that starts it: the chevron, and the line that says how much is folded. */

import "../styles/outline.css";
import { ChevronDown, ChevronRight } from "lucide-react";
import { plural } from "../lib/format";
import { useUiActions } from "../notebook/ui";
import type { Cell } from "../protocol/types";
import { flagsOf } from "../sync/ops";

export function FoldToggle({ cell }: { cell: Cell }) {
  const actions = useUiActions();
  const folded = flagsOf(cell).folded === true;
  return (
    <button
      className={folded ? "icon-btn section-toggle is-on" : "icon-btn section-toggle"}
      aria-expanded={!folded}
      aria-label={folded ? "Unfold section" : "Fold section"}
      title={folded ? "Unfold section (→)" : "Fold section (←)"}
      onClick={() => actions.run("cell.fold", cell.id)}
    >
      {folded ? <ChevronRight /> : <ChevronDown />}
    </button>
  );
}

/** `count`: the cells of the section. They are off the page only: Claude still reads them, "run all" still runs them. */
export function FoldNote({ cell, count }: { cell: Cell; count: number }) {
  const actions = useUiActions();
  if (flagsOf(cell).folded !== true) return null;
  return (
    <button className="section-note" title="Unfold section (→)" onClick={() => actions.run("cell.fold-open", cell.id)}>
      {plural(count, "cell")} folded
    </button>
  );
}
