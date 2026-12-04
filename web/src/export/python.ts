/**
 * The notebook as a Python script in Jupytext's "percent" format: `# %%` starts a code cell, and
 * `# %% [markdown]` / `# %% [raw]` a cell of commented lines. Questions to Claude and the arms become
 * markdown cells. Outputs are not kept. The rules follow Jupytext's own writer (`DoublePercentCellExporter`
 * and `magics.comment_magic`): text lines get `# `, an empty one a lone `#`, and IPython magics in code
 * are commented out, so the script is plain Python.
 */

import { rows, isBlock, type BlockRow } from "../notebook/arms";
import type { Cell } from "../protocol/types";
import { type ExportDoc, answerOf, verdictOf } from "./document";

/** Lines as Jupytext splits them: a last newline does not start one more line. */
function linesOf(text: string): string[] {
  if (text === "") return [];
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  return lines;
}

function commented(lines: string[]): string[] {
  return lines.map((line) => (line === "" ? "#" : `# ${line}`));
}

// ---- IPython magics, as Jupytext finds them in a Python cell ----

const MAGIC = /^\s*(# |#)*(%|%%|%%%)[a-zA-Z]/;
const HELP_OR_SHELL = /^\s*(?:(?:# |#)+\s*)?(\?|!)\s*[A-Za-z.~$\\/{}]/;
const MAGIC_ASSIGN = /^(# |#)*\s*([a-zA-Z_][a-zA-Z_$0-9]*)\s*=\s*(%|%%|%%%|!)[a-zA-Z](.*)/;
const HELP = /^\s*(# )*[^\s]*\?\s*$/;
const SHELL_WORD = /^(# |#)*(cat|cd|cp|mv|rm|rmdir|mkdir|copy|ddir|echo|ls|ldir|ren)($|\s$|\s[^=,])/;
const CONTINUED = /.*\\\s*$/;

function isMagic(line: string): boolean {
  return [MAGIC, HELP_OR_SHELL, MAGIC_ASSIGN, HELP, SHELL_WORD].some((pattern) => pattern.test(line));
}

/** Follows the strings of Python code line by line: a line that starts inside a triple-quoted string is text. */
class Strings {
  private open: string | null = null;

  get quoted(): boolean {
    return this.open !== null;
  }

  read(line: string): void {
    let quote: string | null = null; // a one-line string
    for (let at = 0; at < line.length; at++) {
      const char = line[at]!;
      if (char === "\\" && (this.open !== null || quote !== null)) {
        at++;
        continue;
      }
      if (this.open !== null) {
        if (line.startsWith(this.open, at)) {
          at += 2;
          this.open = null;
        }
      } else if (quote !== null) {
        if (char === quote) quote = null;
      } else if (char === "#") {
        return;
      } else if (line.startsWith('"""', at) || line.startsWith("'''", at)) {
        this.open = line.slice(at, at + 3);
        at += 2;
      } else if (char === '"' || char === "'") {
        quote = char;
      }
    }
  }
}

/** Comments out the magics of a code cell with `# `, keeping their indent; a magic's continued lines too. */
export function commentMagics(lines: string[]): string[] {
  const strings = new Strings();
  let continued = false;
  return lines.map((line) => {
    let result = line;
    if (!strings.quoted && (continued || isMagic(line))) {
      const body = continued ? line : line.trimStart();
      result = `${line.slice(0, line.length - body.length)}# ${body}`;
      continued = CONTINUED.test(line);
    }
    strings.read(line);
    return result;
  });
}

// ---- cells ----

function markdownCell(text: string): string[] {
  return ["# %% [markdown]", ...commented(linesOf(text))];
}

function cellText(doc: ExportDoc, cell: Cell): string[] {
  switch (cell.kind) {
    case "code":
      return ["# %%", ...commentMagics(linesOf(cell.source))];
    case "markdown":
      return markdownCell(cell.source);
    case "raw":
      return ["# %% [raw]", ...commented(linesOf(cell.source))];
    case "agent": {
      const question = linesOf(cell.source).map((line) => (line === "" ? ">" : `> ${line}`));
      const answer = answerOf(doc, cell);
      const parts = ["**Question to Claude**", "", ...question];
      return markdownCell([...parts, "", answer === "" ? "*No answer yet.*" : `**Claude**\n\n${answer}`].join("\n"));
    }
  }
}

/** A block of arms: what it is for, then each arm under its label, with what it found and its own cells. */
function blockText(doc: ExportDoc, row: BlockRow): string[][] {
  const { block } = row;
  const head = markdownCell(`**${block.arms.length} arms:** ${block.goal}`);
  const arms = block.arms.flatMap((arm) => {
    const verdict = verdictOf(doc, block, arm);
    const text = [`### Arm ${arm.id.toUpperCase()} · ${arm.title}`, "", arm.instruction];
    if (verdict !== "") text.push("", verdict);
    return [markdownCell(text.join("\n")), ...(row.cells[arm.id] ?? []).map((cell) => cellText(doc, cell))];
  });
  return [head, ...arms];
}

export function toPercentScript(doc: ExportDoc): string {
  const cells = rows(doc.cells).flatMap((row) => (isBlock(row) ? blockText(doc, row) : [cellText(doc, row.cell)]));
  if (cells.length === 0) return "";
  // One blank line between two cells, and the file ends with a newline.
  return `${cells.map((lines) => lines.join("\n")).join("\n\n")}\n`;
}
