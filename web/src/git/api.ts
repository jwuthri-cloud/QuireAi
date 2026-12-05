/** Calls to the Git routes. A failure throws an Error whose message says why, for the user. */

import type { Changes, Committed, CommittedNotebook, FilterState, GitStatus, NotARepository, Written } from "./types";

async function answer<T>(response: Response, what: string): Promise<T> {
  if (!response.ok) throw new Error(`Cannot ${what}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function call<T>(url: string, what: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    throw new Error(`Cannot reach the Quire server (${String(error)}).`);
  }
  return answer<T>(response, what);
}

export function readStatus(): Promise<GitStatus | NotARepository> {
  return call("/api/git/status", "read the Git status");
}

function post<T>(url: string, what: string, body: object): Promise<T> {
  return call(url, what, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

/** The repository that holds `path` (a file or a folder; "" is the served folder), and its changes. */
export function readChanges(path: string): Promise<Changes | NotARepository> {
  return call(`/api/git/changes?path=${encodeURIComponent(path)}`, "read the Git changes");
}

/** Puts `paths` into the next commit of the repository that holds `path`, or takes them out of it. */
export function writeStage(path: string, paths: string[], staged: boolean): Promise<Changes | NotARepository> {
  return post("/api/git/stage", staged ? "stage" : "unstage", { path, paths, staged });
}

/** Commits what is staged in the repository that holds `path`. */
export function writeCommit(path: string, message: string): Promise<Committed | NotARepository> {
  return post("/api/git/commit", "commit", { path, message });
}

/** Has a connected agent write a commit message for what is staged in the repository that holds `path`. */
export function writeMessage(path: string): Promise<Written | NotARepository> {
  return post("/api/git/message", "write the commit message", { path });
}

export function readCommitted(path: string, ref = "HEAD"): Promise<CommittedNotebook | NotARepository> {
  const query = `path=${encodeURIComponent(path)}&ref=${encodeURIComponent(ref)}`;
  return call(`/api/git/notebook?${query}`, `read ${path} at ${ref}`);
}

export function readFilter(): Promise<FilterState | NotARepository> {
  return call("/api/git/filter", "read the Git output filter");
}

export function writeFilter(on: boolean): Promise<FilterState | NotARepository> {
  return call("/api/git/filter", `turn the Git output filter ${on ? "on" : "off"}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ on }),
  });
}
