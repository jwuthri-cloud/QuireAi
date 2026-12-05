/** Calls to the Git routes. A failure throws an Error whose message says why, for the user. */

import type { CommittedNotebook, FilterState, GitStatus, NotARepository } from "./types";

async function answer<T>(response: Response, what: string): Promise<T> {
  if (!response.ok) throw new Error(`Cannot ${what}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

async function call<T>(url: string, what: string, init?: RequestInit): Promise<T> {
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
