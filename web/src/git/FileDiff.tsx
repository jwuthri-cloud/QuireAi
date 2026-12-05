/**
 * A file that is not a notebook, as it is on disk now, against its last commit: the changed lines with
 * a few unchanged ones around them. Read-only. A notebook has its own view, cell by cell (GitDiff).
 */

import { Fragment, useEffect, useMemo, useState } from "react";
import { plural } from "../lib/format";
import { type FileDiff as Answer, type NumberedLine, changedFile, noteOf, readFileDiff, shownOf } from "./fileChanges";
import { useGitView } from "./GitParts";
import { Modal } from "./Modal";
import type { NotARepository } from "./types";

const REF = "HEAD";
/** Lines drawn at most: a long new file would make the window slow, and is better read in its tab. */
const MAX_SHOWN = 3000;

type Loaded = { kind: "loading" } | { kind: "problem"; text: string } | { kind: "done"; diff: Answer | NotARepository };

const SIGN = { same: " ", add: "+", del: "−" } as const;

function Lines({ lines }: { lines: readonly NumberedLine[] }) {
  return (
    <pre className="git-lines">
      {lines.map((line, index) => (
        <span key={index} className={line.kind === "same" ? "ln" : `ln ln-${line.kind}`}>
          <span className="git-no" aria-hidden="true">
            {line.old ?? ""}
          </span>
          <span className="git-no" aria-hidden="true">
            {line.now ?? ""}
          </span>
          <span className="git-sign" aria-hidden="true">
            {SIGN[line.kind]}
          </span>
          {line.text}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}

function Skipped({ lines }: { lines: number }) {
  return lines > 0 ? <p className="git-skip">{plural(lines, "unchanged line")}</p> : null;
}

function Changes({ diff }: { diff: Answer }) {
  const shown = useMemo(() => shownOf(diff, MAX_SHOWN), [diff]);
  const note = noteOf(diff);
  return (
    <>
      {note !== null && <p className="git-note">{note}</p>}
      {(diff.added > 0 || diff.removed > 0) && (
        <p className="git-counts" aria-label="Counts">
          {diff.added > 0 && <span className="git-count git-count--add">{plural(diff.added, "line")} added</span>}
          {diff.removed > 0 && <span className="git-count git-count--del">{plural(diff.removed, "line")} removed</span>}
        </p>
      )}
      {shown.parts.length > 0 && (
        <div className="git-scroll" tabIndex={0} aria-label="Changed lines">
          <div className="git-file-lines">
            {shown.parts.map((part, index) => (
              <Fragment key={index}>
                <Skipped lines={part.skipped} />
                <Lines lines={part.lines} />
              </Fragment>
            ))}
            {shown.cut === 0 ? (
              <Skipped lines={shown.rest} />
            ) : (
              <p className="git-skip">{plural(shown.cut, "more line")} of the changes are not shown here.</p>
            )}
          </div>
        </div>
      )}
    </>
  );
}

interface FileDiffProps {
  /** The file, relative to the served folder. */
  path: string;
  /** Its tab has edits that are not saved: they are not on disk, so not in the comparison. */
  unsaved: boolean;
  onClose(): void;
}

export function FileDiff({ path, unsaved, onClose }: FileDiffProps) {
  const old = changedFile(useGitView(), path)?.old_path ?? null;
  const [loaded, setLoaded] = useState<Loaded>({ kind: "loading" });

  useEffect(() => {
    let live = true;
    readFileDiff(path, old, REF).then(
      (diff) => live && setLoaded({ kind: "done", diff }),
      (error: unknown) => live && setLoaded({ kind: "problem", text: error instanceof Error ? error.message : String(error) }),
    );
    return () => {
      live = false;
    };
  }, [path, old]);

  const name = path.slice(path.lastIndexOf("/") + 1);
  // As tall as the window only when there are lines to read.
  const lines = loaded.kind === "done" && loaded.diff.repo && loaded.diff.hunks.length > 0;
  return (
    <Modal title={`Changes in ${name} since ${REF}`} onClose={onClose} wide={lines}>
      <p className="git-note git-path">
        <code>{path}</code>
        {old !== null && (
          <>
            {" "}
            (was <code>{old}</code>)
          </>
        )}
      </p>
      {unsaved && <p className="git-note git-note--warn">The tab has unsaved edits: save the file to compare them too.</p>}
      {loaded.kind === "loading" && <p className="git-note">Reading the last commit…</p>}
      {loaded.kind === "problem" && (
        <p className="git-note git-note--bad" role="alert">
          {loaded.text}
        </p>
      )}
      {loaded.kind === "done" && (loaded.diff.repo ? <Changes diff={loaded.diff} /> : <p className="git-note">This file is not in a Git repository.</p>)}
    </Modal>
  );
}
