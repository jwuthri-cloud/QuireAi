import { describe, expect, it } from "vitest";
import type { FolderEntry } from "../protocol/types";
import {
  NO_TABS,
  type Tabs,
  closeTab,
  keepExisting,
  openTab,
  parseStored,
  pathOfUrl,
  restoreTabs,
  storageKey,
  tabLabels,
  urlOf,
} from "./tabs";
import { folderOf, foldersAbove, newNotebookPath, treeRows } from "./tree";

const tabs = (open: string[], active: string | null = open[0] ?? null): Tabs => ({ open, active });

describe("the tabs", () => {
  it("open a notebook in a new tab at the end, on show; a notebook that has a tab goes to it", () => {
    const one = openTab(NO_TABS, "a.ipynb");
    expect(one).toEqual(tabs(["a.ipynb"]));
    const two = openTab(one, "sub/c.ipynb");
    expect(two).toEqual(tabs(["a.ipynb", "sub/c.ipynb"], "sub/c.ipynb"));
    expect(openTab(two, "a.ipynb")).toEqual(tabs(["a.ipynb", "sub/c.ipynb"], "a.ipynb"));
    expect(openTab(two, "sub/c.ipynb")).toBe(two); // nothing changes
  });

  it("close a tab: the one on its right shows, else the one on its left, else none", () => {
    const three = tabs(["a", "b", "c"], "b");
    expect(closeTab(three, "b")).toEqual(tabs(["a", "c"], "c"));
    expect(closeTab(tabs(["a", "b", "c"], "c"), "c")).toEqual(tabs(["a", "b"], "b"));
    expect(closeTab(three, "a")).toEqual(tabs(["b", "c"], "b")); // another tab: the one on show stays
    expect(closeTab(tabs(["a"]), "a")).toEqual(NO_TABS);
    expect(closeTab(three, "missing")).toBe(three);
  });

  it("follow the page address: /?path=<notebook>, and / with none", () => {
    for (const path of ["a.ipynb", "sub/c d.ipynb", "x&y=z/é.ipynb"]) {
      const url = urlOf(path);
      expect(url.startsWith("/?path=")).toBe(true);
      expect(pathOfUrl(url.slice(1))).toBe(path);
    }
    expect(urlOf("sub/c.ipynb")).toBe("/?path=sub%2Fc.ipynb");
    expect(urlOf(null)).toBe("/");
    expect(pathOfUrl("")).toBeNull();
    expect(pathOfUrl("?path=")).toBeNull();
    expect(pathOfUrl("?other=1")).toBeNull();
  });

  it("are kept in the browser for each served folder, and read back", () => {
    expect(storageKey("/data/one")).not.toBe(storageKey("/data/two"));
    const kept = tabs(["a.ipynb", "sub/c.ipynb"], "sub/c.ipynb");
    expect(parseStored(JSON.stringify(kept))).toEqual(kept);
    // What is not tabs is no tabs; a tab on show that is not open falls back to the first.
    for (const bad of [null, "", "{", "null", "7", '{"open": "a"}', "[]"]) expect(parseStored(bad)).toEqual(NO_TABS);
    expect(parseStored('{"open": ["a", 3, "a", "", "b"], "active": "z"}')).toEqual(tabs(["a", "b"], "a"));
    expect(parseStored('{"open": []}')).toEqual(NO_TABS);
  });

  it("come back after a reload with the notebook of the address on show", () => {
    const kept = tabs(["a", "b"], "a");
    expect(restoreTabs(kept, null)).toEqual(kept);
    expect(restoreTabs(kept, "b")).toEqual(tabs(["a", "b"], "b"));
    expect(restoreTabs(kept, "c")).toEqual(tabs(["a", "b", "c"], "c")); // a link to another notebook
    expect(restoreTabs(NO_TABS, "c")).toEqual(tabs(["c"]));
  });

  it("leave out the notebooks that are gone", () => {
    const { tabs: left, missing } = keepExisting(tabs(["a", "b", "c"], "b"), (path) => path !== "b");
    expect(left).toEqual(tabs(["a", "c"], "c"));
    expect(missing).toEqual(["b"]);
    expect(keepExisting(tabs(["a"]), () => false)).toEqual({ tabs: NO_TABS, missing: ["a"] });
  });

  it("are named after the file, with as much of the folder as tells two of one name apart", () => {
    const labels = tabLabels(["a.ipynb", "sub/c.ipynb", "c.ipynb", "x/deep/b.ipynb", "y/deep/b.ipynb", "z/b.ipynb"]);
    expect(Object.fromEntries(labels)).toEqual({
      "a.ipynb": { name: "a.ipynb", folder: null },
      "sub/c.ipynb": { name: "c.ipynb", folder: "sub" },
      "c.ipynb": { name: "c.ipynb", folder: "./" },
      "x/deep/b.ipynb": { name: "b.ipynb", folder: "x/deep" },
      "y/deep/b.ipynb": { name: "b.ipynb", folder: "y/deep" },
      "z/b.ipynb": { name: "b.ipynb", folder: "z" },
    });
    expect(tabLabels(["p/q/n.ipynb", "r/q/n.ipynb"]).get("p/q/n.ipynb")).toEqual({ name: "n.ipynb", folder: "p/q" });
    expect(tabLabels([]).size).toBe(0);
  });
});

const folder = (path: string): FolderEntry => ({ name: path.slice(path.lastIndexOf("/") + 1), path, kind: "folder", kernel: null });
const notebook = (path: string, kernel: FolderEntry["kernel"] = null): FolderEntry => ({
  ...folder(path),
  kind: "notebook",
  kernel,
});

describe("the tree of files", () => {
  const folders = new Map<string, FolderEntry[]>([
    ["", [folder("sub"), folder("other"), notebook("a.ipynb"), notebook("b.ipynb", "busy")]],
    ["sub", [folder("sub/deep"), notebook("sub/c.ipynb")]],
    ["sub/deep", [notebook("sub/deep/d.ipynb")]],
  ]);
  const shown = (expanded: string[]) =>
    treeRows(folders, new Set(expanded)).map((row) => `${"  ".repeat(row.depth)}${row.entry.name}${row.open ? " -" : ""}${row.loading ? " …" : ""}`);

  it("shows the root's entries, in the server's order: folders first", () => {
    expect(shown([])).toEqual(["sub", "other", "a.ipynb", "b.ipynb"]);
  });

  it("shows the entries of an open folder under it, one step in", () => {
    expect(shown(["sub"])).toEqual(["sub -", "  deep", "  c.ipynb", "other", "a.ipynb", "b.ipynb"]);
    expect(shown(["sub", "sub/deep"])).toEqual(["sub -", "  deep -", "    d.ipynb", "  c.ipynb", "other", "a.ipynb", "b.ipynb"]);
  });

  it("shows nothing under an open folder inside a closed one, and marks an open folder still loading", () => {
    expect(shown(["sub/deep"])).toEqual(["sub", "other", "a.ipynb", "b.ipynb"]);
    expect(shown(["other"])).toEqual(["sub", "other - …", "a.ipynb", "b.ipynb"]);
  });

  it("keeps the kernel state of each notebook", () => {
    expect(treeRows(folders, new Set()).map((row) => row.entry.kernel)).toEqual([null, null, null, "busy"]);
  });

  it("knows the folders above a notebook, and where a new notebook goes", () => {
    expect(foldersAbove("a.ipynb")).toEqual([""]);
    expect(foldersAbove("sub/deep/d.ipynb")).toEqual(["", "sub", "sub/deep"]);
    expect(folderOf("sub/deep/d.ipynb")).toBe("sub/deep");
    expect(folderOf("a.ipynb")).toBe("");
    expect(newNotebookPath("", " lr-sweep ")).toBe("lr-sweep.ipynb");
    expect(newNotebookPath("sub/deep", "x.ipynb")).toBe("sub/deep/x.ipynb");
  });
});
