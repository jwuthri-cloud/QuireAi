/** The outputs of a code cell, and the strip on their left: one click there hides them, as in Jupyter. */

import { plural } from "../lib/format";
import { useUiActions } from "../notebook/ui";
import { Outputs } from "../outputs/Outputs";
import type { Cell } from "../protocol/types";
import { flagsOf } from "../sync/ops";

/** Hidden outputs are off the page only: they stay in the file, and Claude still reads them. */
export function CellOutputs({ cell }: { cell: Cell }) {
  const actions = useUiActions();
  if (cell.outputs.length === 0) return null;
  const hidden = flagsOf(cell).collapsed === true;
  const toggle = () => actions.run("cell.collapse", cell.id);
  const failed = cell.outputs.some((output) => output.output_type === "error");
  return (
    <div className="outs">
      {/* Not a tab stop: `o` and the cell's menu do the same from the keyboard. */}
      <button
        className="outs-rail"
        tabIndex={-1}
        aria-expanded={!hidden}
        aria-label={hidden ? "Show outputs" : "Hide outputs"}
        title={hidden ? "Show outputs (o)" : "Hide outputs (o)"}
        onClick={toggle}
      />
      {hidden ? (
        <button className="outs-note" title="Show outputs (o)" onClick={toggle}>
          {plural(cell.outputs.length, "output")} hidden{failed && ", with an error"}
        </button>
      ) : (
        <Outputs outputs={cell.outputs} />
      )}
    </div>
  );
}
