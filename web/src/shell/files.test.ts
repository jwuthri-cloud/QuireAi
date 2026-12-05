import { afterEach, describe, expect, it, vi } from "vitest";
import { FileDocument, type FileView, fileStatus, isUnsaved, rawUrl } from "./fileDocument";
import { type FileInfo, flavorOf, formatBytes, iconKindOf, isNotebookPath, lineSeparatorOf, viewerOf } from "./fileKinds";
import { keepExisting, tabLabels } from "./tabs";

const info = (change: Partial<FileInfo> = {}): FileInfo => ({
  path: "notes.md",
  kind: "text",
  size: 5,
  version: "1-5",
  text: "hello",
  media_type: null,
  too_large: false,
  ...change,
});

describe("the kinds of files", () => {
  it("open a .ipynb as a notebook, every other path as a file", () => {
    expect(isNotebookPath("a/b.ipynb")).toBe(true);
    for (const path of ["a.py", "notes.ipynb.bak", "ipynb", "data.json"]) expect(isNotebookPath(path)).toBe(false);
  });

  it("give each kind its viewer: the editor, a picture, or none", () => {
    expect(viewerOf(info())).toBe("text");
    expect(viewerOf(info({ kind: "image", text: null, media_type: "image/png" }))).toBe("image");
    expect(viewerOf(info({ kind: "other", text: null }))).toBe("none");
    expect(viewerOf(info({ kind: "other", text: null, too_large: true }))).toBe("none");
  });

  it("highlight Python and Markdown, and nothing else", () => {
    expect(flavorOf("src/train.py")).toBe("python");
    expect(flavorOf("README.MD")).toBe("markdown");
    for (const path of ["notes.txt", "config.yaml", "Makefile", ".env", "a.md.txt"]) expect(flavorOf(path)).toBe("plain");
  });

  it("pick an icon from the name", () => {
    expect(iconKindOf("a/plot.PNG")).toBe("image");
    expect(iconKindOf("run.py")).toBe("code");
    expect(iconKindOf("notes.md")).toBe("text");
    expect(iconKindOf("Makefile")).toBe("other");
    expect(iconKindOf("model.bin")).toBe("other");
  });

  it("write sizes for people", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1023)).toBe("1023 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(2 * 1024 * 1024)).toBe("2.0 MB");
    expect(formatBytes(300 * 1024 * 1024)).toBe("300 MB");
  });

  it("keep \\r\\n line breaks only when every line has one", () => {
    expect(lineSeparatorOf("a\nb\n")).toBeNull();
    expect(lineSeparatorOf("a\r\nb\r\n")).toBe("\r\n");
    expect(lineSeparatorOf("a\r\nb\n")).toBeNull();
    expect(lineSeparatorOf("")).toBeNull();
  });

  it("escape the path of an image's address", () => {
    expect(rawUrl("a b/c&d.png", "1-2")).toBe("/api/file/raw?path=a%20b%2Fc%26d.png&v=1-2");
  });
});

describe("tabs of files", () => {
  it("are labelled like notebooks, a file and a notebook of one name told apart by their folder", () => {
    const labels = tabLabels(["a/run.py", "b/run.py", "notes.md", "x.ipynb"]);
    expect(labels.get("a/run.py")).toEqual({ name: "run.py", folder: "a" });
    expect(labels.get("b/run.py")).toEqual({ name: "run.py", folder: "b" });
    expect(labels.get("notes.md")).toEqual({ name: "notes.md", folder: null });
  });

  it("of files that are gone are left out after a reload, as notebooks are", () => {
    const { tabs, missing } = keepExisting({ open: ["a.ipynb", "gone.txt", "b.py"], active: "gone.txt" }, (path) => path !== "gone.txt");
    expect(tabs).toEqual({ open: ["a.ipynb", "b.py"], active: "b.py" });
    expect(missing).toEqual(["gone.txt"]);
  });
});

describe("the state of an open file", () => {
  const view = (change: Partial<FileView>): FileView => ({
    info: info(),
    text: "hello",
    saved: "hello",
    version: "1-5",
    loading: false,
    saving: false,
    conflict: false,
    problem: null,
    reads: 1,
    ...change,
  });

  it("is unsaved while the editor's text is not the text on disk", () => {
    expect(isUnsaved(view({}))).toBe(false);
    expect(isUnsaved(view({ text: "hello!" }))).toBe(true);
    expect(isUnsaved(view({ info: info({ kind: "image", text: null }), text: null, saved: null }))).toBe(false);
  });

  it("says loading, failed, saved, unsaved, saving or changed on disk", () => {
    expect(fileStatus(view({ info: null, text: null, saved: null }))).toBe("loading");
    expect(fileStatus(view({ info: null, problem: "gone" }))).toBe("failed");
    expect(fileStatus(view({}))).toBe("saved");
    expect(fileStatus(view({ text: "x" }))).toBe("unsaved");
    expect(fileStatus(view({ text: "x", saving: true }))).toBe("saving");
    expect(fileStatus(view({ text: "x", conflict: true }))).toBe("changed on disk");
  });
});

describe("a file document", () => {
  afterEach(() => vi.unstubAllGlobals());

  /** Answers the requests in turn, and keeps what was sent. */
  function serve(...answers: Response[]) {
    const sent: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        sent.push({ url, body: init?.body === undefined ? null : JSON.parse(String(init.body)) });
        const answer = answers.shift();
        if (answer === undefined) throw new Error(`no answer for ${url}`);
        return answer;
      }),
    );
    return sent;
  }
  const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });

  it("saves at the version it read, and on a 409 waits for the user to reload or overwrite", async () => {
    const sent = serve(
      json(info()),
      new Response("changed on disk", { status: 409 }),
      json({ path: "notes.md", version: "2-6", size: 6 }),
    );
    const file = new FileDocument("notes.md");
    await file.load();
    file.edit("hello!");
    await file.save();
    expect(sent[1]!.body).toEqual({ path: "notes.md", text: "hello!", version: "1-5", overwrite: false });
    expect(fileStatus(file.getView())).toBe("changed on disk");
    await file.save(); // a plain save does not go over the conflict
    expect(sent).toHaveLength(2);
    await file.save(true);
    expect(sent[2]!.body).toEqual({ path: "notes.md", text: "hello!", version: "1-5", overwrite: true });
    expect(fileStatus(file.getView())).toBe("saved");
    expect(file.getView().version).toBe("2-6");
  });

  it("takes a change on disk when it has no edits, and asks when it has", async () => {
    serve(json(info()), json(info({ version: "2-7", text: "outside", size: 7 })), json(info({ version: "3-8", text: "outside2" })));
    const file = new FileDocument("notes.md");
    await file.load();
    await file.check();
    expect(file.getView()).toMatchObject({ text: "outside", saved: "outside", reads: 2, conflict: false });
    file.edit("mine");
    await file.check();
    expect(file.getView()).toMatchObject({ text: "mine", conflict: true });
  });

  it("shows why a save failed", async () => {
    serve(json(info()), new Response("the text is larger than 2 MB: not saved", { status: 413 }));
    const file = new FileDocument("notes.md");
    await file.load();
    file.edit("long");
    await file.save();
    expect(file.getView().problem).toBe("Cannot save notes.md: 413 the text is larger than 2 MB: not saved");
    expect(fileStatus(file.getView())).toBe("unsaved");
  });
});
