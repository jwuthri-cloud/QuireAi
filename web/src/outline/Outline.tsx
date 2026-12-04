/** The outline: the headings of the notebook as a tree, on the left of the notebook. A click goes to the cell. */

import "../styles/outline.css";
import { ChevronRight } from "lucide-react";
import { type CSSProperties, useMemo } from "react";
import { useUiActions } from "../notebook/ui";
import type { Cell } from "../protocol/types";
import { outline } from "./sections";

export function Outline({ cells, selected }: { cells: readonly Cell[]; selected: string | null }) {
  const actions = useUiActions();
  const entries = useMemo(() => outline(cells, selected), [cells, selected]);
  const go = (cell: string) => {
    // A cell under a fold is not on the page yet. Selecting it opens the folds over it (the page keeps
    // the selection off the folded cells), and a cell that comes on the page selected scrolls into view.
    actions.select(cell);
    document.querySelector(`[data-cell="${CSS.escape(cell)}"]`)?.scrollIntoView({ block: "start" });
  };
  return (
    <nav className="outline" aria-label="Outline">
      <div className="outline-title">Outline</div>
      {entries.length === 0 ? (
        <p className="outline-none">{cells.length === 0 ? "This notebook is empty." : "No headings in this notebook."}</p>
      ) : (
        <ul>
          {entries.map((entry) => (
            <li key={entry.key}>
              <button
                className={entry.away ? "outline-entry is-away" : "outline-entry"}
                style={{ "--depth": entry.depth } as CSSProperties}
                aria-current={entry.current ? "location" : undefined}
                title={entry.text}
                onClick={() => go(entry.cell)}
              >
                <span className="outline-mark">{entry.folded && <ChevronRight aria-label="Folded" />}</span>
                <span className="outline-text">{entry.text}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </nav>
  );
}
