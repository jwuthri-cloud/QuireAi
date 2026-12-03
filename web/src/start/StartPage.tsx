/** The start page: the notebooks under the folder `quire` was started in, and a way to make a new one. */

import { type FormEvent, useEffect, useState } from "react";
import { formatAgo } from "../lib/format";
import { toggleTheme } from "../lib/theme";
import type { FileList } from "../protocol/types";

type Load =
  | { status: "loading" }
  | { status: "ready"; list: FileList }
  | { status: "login" }
  | { status: "error"; message: string };

function notebookUrl(path: string): string {
  return `/?path=${encodeURIComponent(path)}`;
}

async function loadFiles(): Promise<Load> {
  const response = await fetch("/api/files");
  if (response.status === 401) return { status: "login" };
  if (!response.ok) return { status: "error", message: `The server answered ${response.status} ${response.statusText}.` };
  return { status: "ready", list: (await response.json()) as FileList };
}

function NewNotebook() {
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed === "") return;
    const path = trimmed.endsWith(".ipynb") ? trimmed : `${trimmed}.ipynb`;
    const response = await fetch("/api/notebooks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    if (response.status === 201) location.assign(notebookUrl(path));
    else if (response.status === 409) setProblem(`${path} already exists.`);
    else setProblem(`Could not create ${path}: ${response.status} ${response.statusText}.`);
  };

  return (
    <form className="start-new" onSubmit={(event) => void create(event)}>
      <input
        value={name}
        onChange={(event) => {
          setName(event.target.value);
          setProblem(null);
        }}
        placeholder="New notebook name, for example analysis/lr-sweep"
        aria-label="New notebook name"
      />
      <button className="btn btn--primary" type="submit" disabled={name.trim() === ""}>
        New notebook
      </button>
      {problem !== null && (
        <p className="start-problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  );
}

export function StartPage() {
  const [load, setLoad] = useState<Load>({ status: "loading" });

  useEffect(() => {
    let current = true;
    loadFiles()
      .catch((error: unknown): Load => ({ status: "error", message: `Cannot reach the Quire server (${String(error)}).` }))
      .then((result) => {
        if (current) setLoad(result);
      });
    return () => {
      current = false;
    };
  }, []);

  return (
    <div className="start">
      <header className="start-head">
        <span className="wordmark">Quire</span>
        <button className="btn btn--ghost btn--sm" onClick={toggleTheme}>
          Switch theme
        </button>
      </header>
      {load.status === "loading" && <p className="start-note">Looking for notebooks…</p>}
      {load.status === "login" && (
        <p className="start-note" role="alert">
          This browser is not signed in to the local Quire server. Open the link that <code>quire</code> printed in
          your terminal.
        </p>
      )}
      {load.status === "error" && (
        <p className="start-note" role="alert">
          {load.message}
        </p>
      )}
      {load.status === "ready" && (
        <>
          <h1>Notebooks</h1>
          <p className="start-root">{load.list.root}</p>
          <NewNotebook />
          {load.list.files.length === 0 ? (
            <p className="start-note">No notebook here yet. Name one above to start.</p>
          ) : (
            <ul className="start-list">
              {load.list.files.map((file) => (
                <li key={file.path}>
                  <a href={notebookUrl(file.path)}>
                    <span className="name">{file.path}</span>
                    <span className="when">{formatAgo(file.modified)}</span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
