/**
 * The notebook as the editor has it now (typed text included) against its last commit, cell by cell.
 * Read-only, but for one action: a cell whose source changed can take its committed source back, through
 * the cell's editor when it is open (one undo takes it back) or as the typed text of the cell.
 */

import { ArrowDownUp, RotateCcw } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
import type { DiffLine } from "../lib/diff";
import type { Cell, CellKind } from "../protocol/types";
import type { NotebookClient } from "../sync/client";
import type { NotebookState } from "../sync/reducer";
import { readCommitted } from "./api";
import { type CellRow, type DiffCounts, cellsNow, notebookDiff } from "./model";
import { Modal } from "./Modal";
import type { CommittedNotebook, NotARepository } from "./types";

const KIND_NAME: Record<CellKind, string> = { code: "Code", markdown: "Text", raw: "Raw", agent: "Ask Claude" };
const REF = "HEAD";

type Loaded = { kind: "loading" } | { kind: "problem"; text: string } | { kind: "done"; committed: CommittedNotebook | NotARepository };

function Lines({ lines }: { lines: readonly DiffLine[] }) {
  return (
    <pre className="git-lines">
      {lines.map((line, index) => (
        <span key={index} className={line.kind === "same" ? "ln" : `ln ln-${line.kind}`}>
          <span className="git-sign" aria-hidden="true">
            {line.kind === "add" ? "+" : line.kind === "del" ? "−" : " "}
          </span>
          {line.text}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}

function allLines(cell: Cell, kind: "add" | "del"): DiffLine[] {
  return cell.source.split("\n").map((text) => ({ kind, text }));
}

function Counts({ counts }: { counts: DiffCounts }) {
  const parts = [
    { n: counts.added, text: "added", tone: "add" },
    { n: counts.removed, text: "removed", tone: "del" },
    { n: counts.changed, text: "changed", tone: "changed" },
    { n: counts.moved, text: "moved", tone: "moved" },
  ].filter((part) => part.n > 0);
  if (parts.length === 0) return <p className="git-note">No cell changed since the last commit.</p>;
  return (
    <p className="git-counts" aria-label="Counts">
      {parts.map((part) => (
        <span key={part.text} className={`git-count git-count--${part.tone}`}>
          {part.n} {part.text}
        </span>
      ))}
      <span className="git-count">{counts.same} unchanged</span>
    </p>
  );
}

function label(row: CellRow): string | null {
  if (row.change === "added") return "Added";
  if (row.change === "removed") return "Removed";
  if (row.change === "changed") return "Changed";
  return null;
}

function RowView({ row, onRestore }: { row: CellRow; onRestore(row: CellRow): void }) {
  const cell = (row.now ?? row.head)!;
  const tag = label(row);
  const notes = [
    row.kindChanged && `Kind: ${KIND_NAME[row.head!.kind]} → ${KIND_NAME[row.now!.kind]}`,
    row.metadataChanged && "Metadata changed",
    row.outputsChanged && "Outputs changed",
  ].filter((note): note is string => typeof note === "string");
  return (
    <li className={`git-cell git-cell--${row.change}`}>
      <div className="git-cell-head">
        {tag !== null && <span className={`git-tag git-tag--${row.change}`}>{tag}</span>}
        {row.moved && (
          <span className="git-tag git-tag--moved">
            <ArrowDownUp aria-hidden="true" />
            Moved
          </span>
        )}
        <span className="git-kind">{KIND_NAME[cell.kind]}</span>
        <span className="grow" />
        {row.source !== null && row.head !== null && (
          <button className="btn btn--sm btn--ghost" title="Put back the source of this cell as it is in HEAD" onClick={() => onRestore(row)}>
            <RotateCcw aria-hidden="true" />
            Restore from HEAD
          </button>
        )}
      </div>
      {row.source !== null && <Lines lines={row.source} />}
      {row.change === "added" && <Lines lines={allLines(cell, "add")} />}
      {row.change === "removed" && <Lines lines={allLines(cell, "del")} />}
      {notes.length > 0 && (
        <ul className="git-flags">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

/** Rows with groups of unchanged cells folded into one line each. */
function Rows({ rows, onRestore }: { rows: readonly CellRow[]; onRestore(row: CellRow): void }) {
  const items: ({ same: number; key: number } | { row: CellRow; key: number })[] = [];
  rows.forEach((row, index) => {
    const last = items.at(-1);
    if (row.change === "same" && !row.moved) {
      if (last !== undefined && "same" in last) last.same++;
      else items.push({ same: 1, key: index });
    } else items.push({ row, key: index });
  });
  return (
    <ol className="git-cells">
      {items.map((item) => (
        <Fragment key={item.key}>
          {"same" in item ? (
            <li className="git-same">{item.same === 1 ? "1 unchanged cell" : `${item.same} unchanged cells`}</li>
          ) : (
            <RowView row={item.row} onRestore={onRestore} />
          )}
        </Fragment>
      ))}
    </ol>
  );
}

interface GitDiffProps {
  path: string;
  client: NotebookClient;
  state: NotebookState;
  drafts: Readonly<Record<string, string>>;
  onClose(): void;
}

export function GitDiff({ path, client, state, drafts, onClose }: GitDiffProps) {
  const [loaded, setLoaded] = useState<Loaded>({ kind: "loading" });

  useEffect(() => {
    let live = true;
    readCommitted(path, REF).then(
      (committed) => live && setLoaded({ kind: "done", committed }),
      (error: unknown) => live && setLoaded({ kind: "problem", text: error instanceof Error ? error.message : String(error) }),
    );
    return () => {
      live = false;
    };
  }, [path]);

  const committed = loaded.kind === "done" && loaded.committed.repo ? loaded.committed : null;
  const diff = useMemo(
    () => (committed === null ? null : notebookDiff(committed.cells ?? [], cellsNow(state.cells, drafts), committed.strips_outputs)),
    [committed, state.cells, drafts],
  );

  const restore = (row: CellRow) => {
    const id = row.now!.id;
    const text = row.head!.source;
    const editor = client.editors.of(id);
    if (editor === undefined) client.editSource(id, text);
    else editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: text }, userEvent: "input.replace" });
  };

  const name = path.slice(path.lastIndexOf("/") + 1);
  return (
    <Modal title={`Changes in ${name} since ${REF}`} onClose={onClose} wide>
      {loaded.kind === "loading" && <p className="git-note">Reading the last commit…</p>}
      {loaded.kind === "problem" && (
        <p className="git-note git-note--bad" role="alert">
          {loaded.text}
        </p>
      )}
      {loaded.kind === "done" && !loaded.committed.repo && <p className="git-note">This folder is not in a Git repository.</p>}
      {committed !== null && diff !== null && (
        <>
          {committed.cells === null && <p className="git-note">This notebook is not in {REF} yet: every cell is new.</p>}
          {committed.strips_outputs && (
            <p className="git-note">Outputs are kept out of Git in this repository, so they are not compared.</p>
          )}
          <Counts counts={diff.counts} />
          <div className="git-scroll" tabIndex={0} aria-label="Cells">
            <Rows rows={diff.rows} onRestore={restore} />
          </div>
        </>
      )}
    </Modal>
  );
}
