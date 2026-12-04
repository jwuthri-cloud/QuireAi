/**
 * The outline of a notebook: the headings of its text cells, and the sections that fold.
 *
 * A text cell that starts with a heading (`#`, `##`, `###`) starts a section: the cells after it, up to
 * the next cell that holds a heading of the same or a higher level. A folded section is off the page and
 * nothing more: its cells stay in the document, in Claude's context and in "run all".
 *
 * A block of arms is one thing here, as it is on the page: its cells hold no heading of the outline, and
 * it folds as a whole.
 */

import { type Tabs, armOf, blockOf, visibleCells } from "../notebook/arms";
import type { Cell } from "../protocol/types";
import { flagsOf } from "../sync/ops";

export interface Heading {
  /** 1 for `#`, 2 for `##`, 3 for `###`. */
  level: number;
  text: string;
}

export interface TextHeadings {
  headings: Heading[];
  /** The level of the heading the text starts with; null when it starts with anything else. */
  lead: number | null;
}

// A backtick fence has no backtick after its mark: "``` a ```" is code in a line, not a fence.
const FENCE = /^ {0,3}(`{3,}(?!.*`)|~{3,})/;
const HEADING = /^ {0,3}(#{1,3})[ \t]+(\S.*)$/;

/** A heading as plain words: without the closing #s, and without the marks of emphasis, code and links. */
function plain(text: string): string {
  return text
    .replace(/[ \t]+#+[ \t]*$/, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/(\*{1,3}|~~|`+)(.+?)\1/g, "$2")
    .trim();
}

/** The headings of a markdown text: the lines that start with one to three `#`, outside fenced code. */
export function headingsOf(source: string): TextHeadings {
  const headings: Heading[] = [];
  let lead: number | null = null;
  let fence: string | null = null; // the mark of the fence that is open
  let started = false; // a line with text came before this one
  for (const line of source.split(/\r?\n/)) {
    const first: boolean = !started && line.trim() !== "";
    if (first) started = true;
    const mark = FENCE.exec(line)?.[1];
    if (fence !== null) {
      // A fence ends at a line that holds the same mark, at least as long, and nothing else.
      if (mark !== undefined && mark[0] === fence[0] && mark.length >= fence.length && line.trim() === mark) fence = null;
      continue;
    }
    if (mark !== undefined) {
      fence = mark;
      continue;
    }
    const match = HEADING.exec(line);
    if (match === null) continue;
    const level = match[1]!.length;
    if (first) lead = level;
    headings.push({ level, text: plain(match[2]!) });
  }
  return { headings, lead };
}

const NONE: TextHeadings = { headings: [], lead: null };

// An op makes a new cell and never changes one in place, so the text of a cell is read once. Kernel
// output arrives many times a second: without this, each piece would read every text cell again.
const READ = new WeakMap<Cell, TextHeadings>();

/** The headings of a cell. Only a text cell outside the blocks of arms has some. */
function read(cell: Cell): TextHeadings {
  if (cell.kind !== "markdown" || armOf(cell) !== null || blockOf(cell) !== null) return NONE;
  let found = READ.get(cell);
  if (found === undefined) {
    found = headingsOf(cell.source);
    READ.set(cell, found);
  }
  return found;
}

export interface Folds {
  /** The cells that start a section, each with the number of cells under it. A block of arms counts as one. */
  sections: ReadonlyMap<string, number>;
  /** The cells of the folded sections, each with the folded headings it is under, the outermost first. */
  under: ReadonlyMap<string, readonly string[]>;
}

/** The sections of the notebook, and what the folded ones hide. One pass over the flat list of cells. */
export function folds(cells: readonly Cell[]): Folds {
  const sections = new Map<string, number>();
  const under = new Map<string, readonly string[]>();
  // The sections this point of the list is in, the outermost first: each one is inside the one before.
  let open: { id: string; level: number; folded: boolean }[] = [];
  for (const cell of cells) {
    const { headings, lead } = read(cell);
    if (headings.length > 0) {
      const highest = Math.min(...headings.map((heading) => heading.level));
      open = open.filter((section) => section.level < highest);
    }
    const folded = open.filter((section) => section.folded).map((section) => section.id);
    if (folded.length > 0) under.set(cell.id, folded);
    if (armOf(cell) === null) for (const section of open) sections.set(section.id, sections.get(section.id)! + 1);
    if (lead !== null) {
      sections.set(cell.id, 0);
      open.push({ id: cell.id, level: lead, folded: flagsOf(cell).folded === true });
    }
  }
  return { sections, under };
}

/** One line of the outline. */
export interface Entry {
  /** Unique in the outline: one cell may hold several headings. */
  key: string;
  /** The cell that holds the heading. */
  cell: string;
  text: string;
  /** The place in the tree: the number of headings of a higher level that this one is under. */
  depth: number;
  /** The section under this heading is folded. */
  folded: boolean;
  /** A fold above takes the heading's cell off the page. */
  away: boolean;
  /** The section that holds the selected cell. */
  current: boolean;
}

/**
 * The headings of the notebook, top to bottom. The entry of the selected cell's section is the cell's own
 * first heading, or else the last heading above the cell.
 */
export function outline(cells: readonly Cell[], selected: string | null): Entry[] {
  const { under } = folds(cells);
  const entries: Entry[] = [];
  let above: number[] = []; // the levels of the headings the next one may be under
  let current = -1;
  for (const cell of cells) {
    const { headings, lead } = read(cell);
    if (cell.id === selected) current = headings.length > 0 ? entries.length : entries.length - 1;
    headings.forEach((heading, index) => {
      above = above.filter((level) => level < heading.level);
      entries.push({
        key: `${cell.id}/${index}`,
        cell: cell.id,
        text: heading.text,
        depth: above.length,
        folded: index === 0 && lead !== null && flagsOf(cell).folded === true,
        away: under.has(cell.id),
        current: false,
      });
      above.push(heading.level);
    });
  }
  const entry = entries[current];
  if (entry !== undefined) entry.current = true;
  return entries;
}

/** The cells on the page, top to bottom: those of the open tabs, without the cells under a fold. */
export function cellsOnPage(cells: readonly Cell[], tabs: Tabs): Cell[] {
  const { under } = folds(cells);
  return visibleCells(cells, tabs).filter((cell) => !under.has(cell.id));
}

/** What brings the selection back on the page: another cell to select, or folds to open. */
export type Rescue = { select: string } | { unfold: string[] };

/**
 * Keeps the selection off the cells under a fold: it must never rest on a cell that is off the page.
 * One keeper per open notebook. Call it each time the notebook or the selection changes: it remembers
 * what it saw, and says what to do, if anything.
 *
 * - A fold that closed over the selected cell gives the selection to its heading.
 * - A fold that was there already opens: the selection arrived under it (a new cell, a link to a cell),
 *   or the cell moved under it.
 * - `typing`: the text of the selected cell is being typed, or is on its way to the server. A cell
 *   that was on the page stays there meanwhile (see `Notebook`), and the answer waits for the text: a
 *   heading that is being typed is not one at every keystroke.
 */
export function selectionKeeper(): (cells: readonly Cell[], selected: string, typing: boolean) => Rescue | null {
  let before: readonly Cell[] = []; // the notebook at the last look that found the selection in order
  let rested: string | null = null; // the selected cell, when it was last seen on the page
  const asked = new Set<string>(); // the folds this page asked to open: the server's answer is on its way
  return (cells, selected, typing) => {
    const over = folds(cells).under.get(selected);
    const cell = cells.find((candidate) => candidate.id === selected);
    if (over === undefined) {
      before = cells;
      // A cell this page just added is selected at once, and in the notebook a moment later: not seen yet.
      if (cell !== undefined) rested = selected;
      asked.clear();
      return null;
    }
    // A cell of an arm goes off the page with its block, typed in or not.
    if (typing && rested === selected && armOf(cell) === null) return null;
    const folded = new Set(before.filter((old) => flagsOf(old).folded === true).map((old) => old.id));
    if (!over.every((id) => folded.has(id))) return { select: over[0]! };
    before = cells;
    const unfold = over.filter((id) => !asked.has(id));
    for (const id of unfold) asked.add(id);
    return unfold.length === 0 ? null : { unfold };
  };
}
