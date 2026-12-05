/**
 * The window: the open notebooks (tabs), the live link to each, the sidebar and the files it shows.
 *
 * Each open notebook keeps its own NotebookClient, so a notebook that is not on show stays connected:
 * its runs go on and their outputs arrive. Closing a tab drops the link only; the server keeps the
 * notebook's kernel and Claude session, as when the browser tab closes.
 */

import { createContext, useContext, useSyncExternalStore } from "react";
import { GitStore } from "../git/store";
import { rememberSize, storedSize } from "../lib/Resizer";
import type { FolderListing } from "../protocol/types";
import { NotebookClient } from "../sync/client";
import { FileDocument, isUnsaved } from "./fileDocument";
import { FilesStore } from "./files";
import { type Tabs, closeTab, keepExisting, openTab, parseStored, pathOfUrl, restoreTabs, storageKey, urlOf } from "./tabs";
import { folderOf } from "./tree";

/** The views of the sidebar on the left of the notebook. */
export type SidebarView = "files" | "outline" | "git";

export interface WorkspaceView {
  tabs: Tabs;
  /** The sidebar's view, or null when it is hidden. */
  sidebar: SidebarView | null;
  /** A message for the user about the tabs, such as notebooks that could not be opened again. */
  notice: string | null;
}

const SIDEBAR_KEY = "quire.sidebar";
const SIDEBAR_WIDTH_KEY = "quire.sidebar.width";

/**
 * The sidebar has one width for the whole window, so it is set on the document and not through the view:
 * a drag then lays every open page out again without rendering each of them. The limits are in the
 * style, so they also hold when the window gets smaller. Null: the width of the style sheet.
 */
function applySidebarWidth(width: number | null): void {
  const style = document.documentElement.style;
  if (width === null) style.removeProperty("--sidebar-w");
  else style.setProperty("--sidebar-w", `clamp(180px, ${width}px, 40vw)`);
}

function socketUrl(path: string): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}/ws?path=${encodeURIComponent(path)}`;
}

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // storage blocked: nothing was kept
  }
}

function write(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage blocked: the choice lasts for this visit only.
  }
}

/** The sidebar as the user left it; the files until they choose. */
function storedSidebar(): SidebarView | null {
  const value = read(SIDEBAR_KEY);
  if (value === "hidden") return null;
  return value === "outline" || value === "git" ? value : "files";
}

export class Workspace {
  private view: WorkspaceView;
  private readonly clients = new Map<string, NotebookClient>();
  /** The open files that are not notebooks, with their unsaved edits. */
  private readonly documents = new Map<string, FileDocument>();
  private readonly listeners = new Set<() => void>();
  /** The Git state: the served folder's branch and changed files, the diff on show, the Git tab's repository. */
  readonly git = new GitStore();

  private constructor(
    /** The served folder, as the server names it. */
    readonly root: string,
    readonly files: FilesStore,
    tabs: Tabs,
    notice: string | null,
  ) {
    this.view = { tabs, sidebar: storedSidebar(), notice };
    applySidebarWidth(storedSize(SIDEBAR_WIDTH_KEY));
  }

  /**
   * The window after a load of the page: the tabs kept for this folder, and the notebook the address
   * names, on show. Notebooks that are no longer there are left out, and the user is told.
   */
  static async restore(root: FolderListing): Promise<Workspace> {
    const files = new FilesStore(root);
    const wanted = restoreTabs(parseStored(read(storageKey(root.root))), pathOfUrl(location.search));
    await files.loadAbove(wanted.open);
    const { tabs, missing } = keepExisting(wanted, (path) => files.has(path));
    if (tabs.active !== null) files.reveal(tabs.active);
    const notice = missing.length === 0 ? null : `Not found, so not opened: ${missing.join(", ")}.`;
    const workspace = new Workspace(root.root, files, tabs, notice);
    workspace.keep();
    history.replaceState(null, "", urlOf(tabs.active));
    return workspace;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getView = (): WorkspaceView => this.view;

  private publish(change: Partial<WorkspaceView>): void {
    this.view = { ...this.view, ...change };
    for (const listener of this.listeners) listener();
  }

  private keep(): void {
    write(storageKey(this.root), JSON.stringify(this.view.tabs));
  }

  /** `address`: how the page address follows the notebook on show; "none" when it already does. */
  private setTabs(tabs: Tabs, address: "push" | "replace" | "none"): void {
    const moved = tabs.active !== this.view.tabs.active;
    this.publish({ tabs });
    this.keep();
    if (!moved || address === "none") return;
    if (address === "push") history.pushState(null, "", urlOf(tabs.active));
    else history.replaceState(null, "", urlOf(tabs.active));
  }

  /** The live link to an open notebook. Made on the first call; the notebook's page starts and stops it. */
  client(path: string): NotebookClient {
    if (!this.view.tabs.open.includes(path)) throw new Error(`no tab is open for ${path}`);
    let client = this.clients.get(path);
    if (client === undefined) {
      client = new NotebookClient(socketUrl(path));
      this.clients.set(path, client);
    }
    return client;
  }

  /** An open file that is not a notebook. Made on the first call; the file's page reads it. */
  file(path: string): FileDocument {
    if (!this.view.tabs.open.includes(path)) throw new Error(`no tab is open for ${path}`);
    let file = this.documents.get(path);
    if (file === undefined) {
      file = new FileDocument(path);
      this.documents.set(path, file);
    }
    return file;
  }

  /** Opens a notebook or a file in a tab, or goes to its tab. */
  open(path: string): void {
    this.setTabs(openTab(this.view.tabs, path), "push");
  }

  /** Closes a tab, after asking when its file has unsaved edits. A notebook's kernel keeps running on the server. */
  close(path: string): void {
    const file = this.documents.get(path);
    if (file !== undefined && isUnsaved(file.getView()) && !confirm(`${path} has unsaved edits. Close the tab and lose them?`)) return;
    this.setTabs(closeTab(this.view.tabs, path), "replace");
    this.clients.delete(path);
    this.documents.delete(path);
    void this.files.refresh(); // its kernel mark now comes from the server
  }

  /** The browser went back or forward to an address: show the notebook it names. */
  follow(search: string): void {
    const path = pathOfUrl(search);
    if (path !== null) this.setTabs(openTab(this.view.tabs, path), "none");
  }

  setSidebar(sidebar: SidebarView | null): void {
    write(SIDEBAR_KEY, sidebar ?? "hidden");
    this.publish({ sidebar });
  }

  /** The width the user dragged the sidebar to, in px; null gives it the width of the style sheet again. */
  setSidebarWidth(width: number | null): void {
    rememberSize(SIDEBAR_WIDTH_KEY, width);
    applySidebarWidth(width);
  }

  dismissNotice(): void {
    this.publish({ notice: null });
  }

  /**
   * Makes a new notebook with one empty code cell and opens it in a new tab. Returns why it could
   * not, or null when it did.
   */
  async create(path: string): Promise<string | null> {
    const response = await fetch("/api/notebooks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    if (response.status === 409) return `${path} already exists.`;
    if (response.status !== 201) return `Could not make ${path}: ${response.status} ${await response.text()}`;
    const made = ((await response.json()) as { path: string }).path;
    await this.files.loadAbove([made]);
    await this.files.load(folderOf(made)); // listed before the notebook was made: list it again
    this.files.reveal(made);
    this.open(made);
    return null;
  }
}

export const WorkspaceContext = createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const workspace = useContext(WorkspaceContext);
  if (workspace === null) throw new Error("useWorkspace needs a WorkspaceContext provider above it");
  return workspace;
}

export function useWorkspaceView(): WorkspaceView {
  const workspace = useWorkspace();
  return useSyncExternalStore(workspace.subscribe, workspace.getView);
}
