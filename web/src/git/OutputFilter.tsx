/**
 * "Keep outputs out of Git": shows whether Quire's clean filter is on in the repository, and exactly what
 * turning it on or off writes, before the user's click. Nothing is written until that click.
 */

import { useEffect, useState } from "react";
import { readFilter, writeFilter } from "./api";
import { Modal } from "./Modal";
import type { FilterState, NotARepository } from "./types";

function reason(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function stateText(state: FilterState): string {
  if (state.on) return "On: commits of notebooks in this repository have no outputs. The files on disk keep them.";
  if (state.clean === null && !state.attributes) return "Off: outputs go into commits with the notebooks.";
  return "Partly set, so off: one of the two settings below is missing or names another command.";
}

function Changes({ state, on }: { state: FilterState; on: boolean }) {
  const configFile = state.config_path;
  if (on) {
    return (
      <ol className="git-steps">
        <li>
          In the repository's own config, <code>{configFile}</code>, set <code>{state.config_key}</code> to{" "}
          <code>{state.command}</code>
          {state.clean !== null && state.clean !== state.command && (
            <>
              {" "}
              (now <code>{state.clean}</code>)
            </>
          )}
          .
        </li>
        <li>
          In <code>{state.attributes_path}</code>, {state.attributes ? "keep" : "add"} the line <code>{state.attributes_line}</code>.
        </li>
      </ol>
    );
  }
  return (
    <ol className="git-steps">
      {state.clean !== null && (
        <li>
          In <code>{configFile}</code>, remove the section <code>filter.quire-strip</code>.
        </li>
      )}
      {state.attributes && (
        <li>
          In <code>{state.attributes_path}</code>, remove the line <code>{state.attributes_line}</code>.
        </li>
      )}
    </ol>
  );
}

export function OutputFilter({ onClose, onChanged }: { onClose(): void; onChanged(): void }) {
  const [state, setState] = useState<FilterState | NotARepository | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    readFilter().then(
      (read) => live && setState(read),
      (error: unknown) => live && setProblem(reason(error)),
    );
    return () => {
      live = false;
    };
  }, []);

  const apply = async (on: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      setState(await writeFilter(on));
      onChanged();
    } catch (error) {
      setProblem(reason(error));
    } finally {
      setBusy(false);
    }
  };

  const ready = state !== null && state.repo ? state : null;
  const partly = ready !== null && !ready.on && (ready.clean !== null || ready.attributes);
  return (
    <Modal title="Keep outputs out of Git" onClose={onClose}>
      {state === null && problem === null && <p className="git-note">Reading the repository's settings…</p>}
      {state !== null && !state.repo && <p className="git-note">This folder is not in a Git repository.</p>}
      {ready !== null && (
        <>
          <p className="git-state" role="status">
            {stateText(ready)}
          </p>
          <p className="git-note">
            With it on, Git runs <code>quire strip</code> on each notebook it reads, for every notebook of{" "}
            <code>{ready.toplevel}</code>: commits keep the cells and lose the outputs, the execution counts and the
            run times. Both settings are local to this clone; no tracked file changes, and Quire makes no commit. A
            notebook committed with outputs shows as changed until its next commit, which takes them out.
          </p>
          {!ready.on && (
            <section className="git-plan" aria-label="What turning it on changes">
              <h3>Turning it on changes:</h3>
              <Changes state={ready} on />
            </section>
          )}
          {(ready.on || partly) && (
            <section className="git-plan" aria-label="What turning it off changes">
              <h3>Turning it off changes:</h3>
              <Changes state={ready} on={false} />
            </section>
          )}
        </>
      )}
      {problem !== null && (
        <p className="git-note git-note--bad" role="alert">
          {problem}
        </p>
      )}
      <footer>
        <span className="grow" />
        <button className="btn" onClick={onClose}>
          Close
        </button>
        {ready !== null && (ready.on || partly) && (
          <button className="btn" disabled={busy} onClick={() => void apply(false)}>
            Turn off
          </button>
        )}
        {ready !== null && !ready.on && (
          <button className="btn btn--primary" disabled={busy} onClick={() => void apply(true)}>
            Turn on
          </button>
        )}
      </footer>
    </Modal>
  );
}
