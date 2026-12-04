/** Find and replace over the sources of the cells. Pure: text goes in, matches and edits come out. */

import { plural } from "../lib/format";

export interface FindOptions {
  matchCase: boolean;
  wholeWord: boolean;
  /** The query is a regular expression, and `$1` in a replacement is its first group. */
  regex: boolean;
}

/** The text of one cell as the user sees it: the local draft when there is one. */
export interface Source {
  id: string;
  text: string;
}

/**
 * A cell's text as its editor holds it: CodeMirror keeps every line break as one "\n". A match found
 * in this text has the same offsets in the editor, and a replace writes what typing would write.
 */
export function editorText(source: string): string {
  return source.replace(/\r\n?/g, "\n");
}

/** A stretch of a text, in UTF-16 units: the offsets that strings and the editors count in. */
export interface Span {
  from: number;
  to: number;
}

export interface Match extends Span {
  cell: string;
}

export interface Edit extends Span {
  insert: string;
}

/** A query that is ready to run. */
export interface Search {
  pattern: RegExp;
  /** `$1`, `$<name>` and `$&` in a replacement stand for parts of the match. */
  groups: boolean;
}

export interface Compiled {
  /** Null for an empty query, and for a regular expression that does not compile. */
  search: Search | null;
  /** Why the query cannot run, in a few words. */
  error: string | null;
}

const WORD = "[\\p{L}\\p{N}_]";

export function compile(query: string, options: FindOptions): Compiled {
  if (query === "") return { search: null, error: null };
  const body = options.regex ? query : query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // A whole word: no letter, digit or underscore right before it or right after it.
  const source = options.wholeWord ? `(?<!${WORD})(?:${body})(?!${WORD})` : body;
  try {
    // m: `^` and `$` are the ends of a line, as in an editor. u: offsets never split a character.
    const pattern = new RegExp(source, options.matchCase ? "gmu" : "gimu");
    return { search: { pattern, groups: options.regex }, error: null };
  } catch (error) {
    // The engine's message names the whole pattern first; its reason comes last.
    const message = error instanceof Error ? error.message : String(error);
    const reason = message.slice(message.lastIndexOf(": ") + 1).trim();
    return { search: null, error: `Invalid regular expression: ${reason}` };
  }
}

/** Every match in one text, in order. An empty match (`x*` between two letters) is not one: it has
 * nothing to show and nothing to replace. */
function scan(text: string, search: Search): RegExpExecArray[] {
  return [...text.matchAll(search.pattern)].filter((found) => found[0] !== "");
}

function spanOf(found: RegExpExecArray): Span {
  return { from: found.index, to: found.index + found[0].length };
}

export function findSpans(text: string, search: Search): Span[] {
  return scan(text, search).map(spanOf);
}

/** The matches in every cell, in the order of the cells. */
export function findMatches(cells: readonly Source[], search: Search): Match[] {
  return cells.flatMap((cell) => findSpans(cell.text, search).map((span) => ({ cell: cell.id, ...span })));
}

const REFERENCE = /\$(?:([$&`'])|(\d\d?))/g;
const REFERENCE_OR_NAME = /\$(?:([$&`'])|(\d\d?)|<([^>]*)>)/g;

/**
 * What a replacement stands for at one match, by the rules of JavaScript's own `replace`: `$1` to `$99`
 * and `$<name>` are groups, `$&` is the whole match, `` $` `` and `$'` are the text before and after
 * it, `$$` is a dollar sign. A `$` that names no group of the query stays as it is.
 */
function expand(template: string, found: RegExpExecArray): string {
  const groups = found.length - 1;
  // `$<` means something only when the query names a group.
  const reference = found.groups === undefined ? REFERENCE : REFERENCE_OR_NAME;
  return template.replace(reference, (whole: string, sign?: string, digits?: string, name?: string) => {
    if (sign === "$") return "$";
    if (sign === "&") return found[0];
    if (sign === "`") return found.input.slice(0, found.index);
    if (sign === "'") return found.input.slice(found.index + found[0].length);
    if (digits !== undefined) {
      // `$12` is group 12 when the query has that many, else group 1 and then a "2".
      const both = Number(digits);
      if (both >= 1 && both <= groups) return found[both] ?? "";
      const first = Number(digits[0]);
      if (first >= 1 && first <= groups) return (found[first] ?? "") + digits.slice(1);
      return whole;
    }
    return name === undefined ? whole : (found.groups?.[name] ?? "");
  });
}

function editOf(found: RegExpExecArray, search: Search, replacement: string): Edit {
  return { ...spanOf(found), insert: search.groups ? expand(replacement, found) : replacement };
}

/** The edit that replaces the match at `at`, or null when the text has no match there (any more). */
export function replaceOne(text: string, search: Search, at: Span, replacement: string): Edit | null {
  const found = scan(text, search).find((candidate) => candidate.index === at.from && candidate.index + candidate[0].length === at.to);
  return found === undefined ? null : editOf(found, search, replacement);
}

/** The edits of one cell, and its text once they are made. */
export interface CellEdits {
  cell: string;
  edits: Edit[];
  text: string;
}

/** Replaces every match. Returns the cells that change, in the order of the cells. */
export function replaceAll(cells: readonly Source[], search: Search, replacement: string): CellEdits[] {
  return cells.flatMap((cell) => {
    const edits = scan(cell.text, search).map((found) => editOf(found, search, replacement));
    return edits.length === 0 ? [] : [{ cell: cell.id, edits, text: applyEdits(cell.text, edits) }];
  });
}

/** `edits` are in order, do not overlap, and count from the text as it was before any of them. */
export function applyEdits(text: string, edits: readonly Edit[]): string {
  let result = "";
  let done = 0;
  for (const edit of edits) {
    result += text.slice(done, edit.from) + edit.insert;
    done = edit.to;
  }
  return result + text.slice(done);
}

/**
 * The match to go to from `from`: the first that starts at or after its end (`step` 1), or the last
 * that ends at or before its start (-1), in the order of the cells. Past the last match comes the
 * first, and the other way round. `from` is a match, or an empty span that marks a place; without it,
 * the first or the last match. Null when there is no match at all.
 */
export function neighbour(matches: readonly Match[], order: readonly string[], from: Match | null, step: 1 | -1): Match | null {
  const ranks = new Map(order.map((id, index) => [id, index]));
  const rank = (cell: string) => ranks.get(cell) ?? -1;
  const start = from === null ? -1 : rank(from.cell);
  const found =
    from === null
      ? undefined
      : step === 1
        ? matches.find((match) => rank(match.cell) > start || (match.cell === from.cell && match.from >= from.to))
        : matches.findLast((match) => rank(match.cell) < start || (match.cell === from.cell && match.to <= from.from));
  return found ?? (step === 1 ? matches[0] : matches.at(-1)) ?? null;
}

function countOf(matches: number): string {
  return matches === 1 ? "1 match" : `${matches} matches`;
}

/** What the bar shows next to the query. `index` is the place of the match the bar is at, or -1. */
export function countLabel(total: number, index: number): string {
  if (total === 0) return "No matches";
  return index === -1 ? countOf(total) : `${index + 1} of ${total}`;
}

export function replacedLabel(matches: number, cells: number): string {
  return `Replaced ${countOf(matches)} in ${plural(cells, "cell")}`;
}
