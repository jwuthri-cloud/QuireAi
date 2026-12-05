/** The files that are not notebooks: what the server says about one, and how the window shows it. Pure. */

import type { EditorFlavor } from "../editor/CodeEditor";

/** GET /api/file (quire.file_api.FileInfo). */
export interface FileInfo {
  path: string;
  kind: "text" | "image" | "other";
  /** Bytes. */
  size: number;
  /** Changes whenever the file changes on disk. */
  version: string;
  /** Kind "text" only. */
  text: string | null;
  /** Kind "image" only. */
  media_type: string | null;
  /** Kind "other" only: larger than the server shows as text. */
  too_large: boolean;
}

/** PUT /api/file (quire.file_api.FileSaved). */
export interface FileSaved {
  path: string;
  version: string;
  size: number;
}

/** A tab shows a notebook (a `.ipynb`, as the server names notebooks) or another file. */
export function isNotebookPath(path: string): boolean {
  return path.endsWith(".ipynb");
}

/** How a file is shown: in the editor, as a picture, or as one line that says it cannot be. */
export type Viewer = "text" | "image" | "none";

export function viewerOf(info: FileInfo): Viewer {
  if (info.kind === "text") return "text";
  return info.kind === "image" ? "image" : "none";
}

function extensionOf(path: string): string {
  const name = path.slice(path.lastIndexOf("/") + 1);
  const dot = name.lastIndexOf(".");
  return dot <= 0 ? "" : name.slice(dot + 1).toLowerCase();
}

/** The editor of a text file: Python for `.py`, Markdown for `.md`, plain for the rest. */
export function flavorOf(path: string): EditorFlavor {
  const extension = extensionOf(path);
  if (extension === "py" || extension === "pyi") return "python";
  if (extension === "md" || extension === "markdown") return "markdown";
  return "plain";
}

/** The icon of a file in the tree, from its name only: the tree does not read the files. */
export type FileIconKind = "text" | "code" | "image" | "other";

const IMAGES = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico"]);
const CODE = new Set([
  "py", "pyi", "js", "mjs", "cjs", "ts", "tsx", "jsx", "json", "toml", "yaml", "yml", "sh", "bash", "zsh",
  "css", "html", "xml", "c", "h", "cc", "cpp", "hpp", "rs", "go", "java", "kt", "rb", "sql", "r", "jl", "lua",
]);
const TEXT = new Set(["txt", "md", "markdown", "rst", "csv", "tsv", "log", "cfg", "ini", "conf", "tex"]);

export function iconKindOf(path: string): FileIconKind {
  const extension = extensionOf(path);
  if (IMAGES.has(extension)) return "image";
  if (CODE.has(extension)) return "code";
  return TEXT.has(extension) ? "text" : "other";
}

/** A size in bytes for people: "512 B", "3.4 KB", "12 MB". */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

/**
 * The line break the editor must write back: "\r\n" when every line of the file ends so, else null
 * (the editor's own "\n"). A file that mixes both gets "\n" everywhere when it is saved.
 */
export function lineSeparatorOf(text: string): "\r\n" | null {
  const crlf = text.split("\r\n").length - 1;
  if (crlf === 0) return null;
  return text.split("\n").length - 1 === crlf ? "\r\n" : null;
}
