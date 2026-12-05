/**
 * One open file that is not a notebook: what the server said about it, and for a text file the text
 * being edited. The window keeps one for each open file tab, so unsaved edits stay while another tab
 * is on show, and closing the tab can ask first.
 */

import type { FileInfo, FileSaved } from "./fileKinds";

export interface FileView {
  /** What the server said at the last read; null before the first answer, or when it failed. */
  info: FileInfo | null;
  /** Text files: the text in the editor now. */
  text: string | null;
  /** Text files: the text as it is on disk at `version`. */
  saved: string | null;
  /** The version of the file the page read or wrote last. */
  version: string | null;
  loading: boolean;
  saving: boolean;
  /** The file changed on disk since it was read, and the page has edits of its own: the user chooses. */
  conflict: boolean;
  /** Why the last read or save failed. */
  problem: string | null;
  /** Counts the times the text was read from disk again: the editor then takes it. */
  reads: number;
}

export type FileStatus = "loading" | "failed" | "saved" | "unsaved" | "saving" | "changed on disk";

const START: FileView = {
  info: null,
  text: null,
  saved: null,
  version: null,
  loading: false,
  saving: false,
  conflict: false,
  problem: null,
  reads: 0,
};

/** The text in the editor is not the text on disk. */
export function isUnsaved(view: FileView): boolean {
  return view.text !== view.saved;
}

/** What the bar of a file says. */
export function fileStatus(view: FileView): FileStatus {
  if (view.info === null) return view.problem === null ? "loading" : "failed";
  if (view.conflict) return "changed on disk";
  if (view.saving) return "saving";
  return isUnsaved(view) ? "unsaved" : "saved";
}

export function fileUrl(path: string): string {
  return `/api/file?path=${encodeURIComponent(path)}`;
}

/** The address of an image's bytes. The version makes the browser fetch it again when the file changes. */
export function rawUrl(path: string, version: string): string {
  return `/api/file/raw?path=${encodeURIComponent(path)}&v=${encodeURIComponent(version)}`;
}

async function failure(response: Response): Promise<string> {
  return `${response.status} ${(await response.text()) || response.statusText}`;
}

export class FileDocument {
  private view: FileView = START;
  private readonly listeners = new Set<() => void>();
  private started = false;

  constructor(readonly path: string) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): FileView => this.view;

  private publish(change: Partial<FileView>): void {
    this.view = { ...this.view, ...change };
    for (const listener of this.listeners) listener();
  }

  /** Reads the file the first time its page shows. */
  start(): void {
    if (this.started) return;
    this.started = true;
    void this.load();
  }

  /** What the server says about the file now, or why it could not say. */
  private async fetchInfo(): Promise<FileInfo | string> {
    try {
      const response = await fetch(fileUrl(this.path));
      if (response.status === 404) return `${this.path} is not on disk any more.`;
      if (!response.ok) return `Cannot read ${this.path}: ${await failure(response)}`;
      return (await response.json()) as FileInfo;
    } catch (error) {
      return `Cannot reach the Quire server (${String(error)}).`;
    }
  }

  private take(info: FileInfo): void {
    this.publish({
      info,
      text: info.text,
      saved: info.text,
      version: info.version,
      conflict: false,
      problem: null,
      reads: this.view.reads + 1,
    });
  }

  /** Reads the file from disk. Edits that were not saved are dropped. */
  async load(): Promise<void> {
    this.publish({ loading: true });
    const found = await this.fetchInfo();
    this.publish({ loading: false });
    if (typeof found === "string") this.publish({ problem: found });
    else this.take(found);
  }

  /**
   * Looks whether the file changed on disk, as when the window gets the focus again. Without edits of
   * its own the page takes the new file; with edits, the user chooses (`conflict`).
   */
  async check(): Promise<void> {
    if (this.view.info === null || this.view.loading || this.view.saving) return;
    const found = await this.fetchInfo();
    if (typeof found === "string") {
      this.publish({ problem: found });
      return;
    }
    if (found.version === this.view.version) {
      if (this.view.problem !== null) this.publish({ problem: null });
      return;
    }
    if (isUnsaved(this.view)) this.publish({ conflict: true, problem: null });
    else this.take(found);
  }

  edit(text: string): void {
    if (text !== this.view.text) this.publish({ text });
  }

  /**
   * Writes the text to disk. The server refuses (409) when the file changed on disk since it was read:
   * the user then chooses to read it again (`load`) or to write over it (`save(true)`).
   */
  async save(overwrite = false): Promise<void> {
    const { info, text, version, saving } = this.view;
    if (info?.kind !== "text" || text === null || version === null || saving) return;
    if (!overwrite && (this.view.conflict || !isUnsaved(this.view))) return;
    this.publish({ saving: true, problem: null });
    try {
      const response = await fetch("/api/file", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: this.path, text, version, overwrite }),
      });
      if (response.status === 409) {
        this.publish({ saving: false, conflict: true });
        return;
      }
      if (!response.ok) {
        this.publish({ saving: false, problem: `Cannot save ${this.path}: ${await failure(response)}` });
        return;
      }
      const saved = (await response.json()) as FileSaved;
      // The text sent is on disk now; what was typed during the save stays as an edit.
      this.publish({ saving: false, conflict: false, saved: text, version: saved.version, info: { ...info, text, size: saved.size, version: saved.version } });
    } catch (error) {
      this.publish({ saving: false, problem: `Cannot reach the Quire server (${String(error)}): not saved.` });
    }
  }
}
