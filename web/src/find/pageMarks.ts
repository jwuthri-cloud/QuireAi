/**
 * Marks the matches in the cells that have no editor open, where the page shows the source letter for
 * letter: static code, raw text, the question of an agent cell. The marks are ranges in the browser's
 * highlight registry, which paints text without changing the page's elements, so the cells do not
 * know about them. A rendered text cell gets no marks: what it shows is not its source.
 */

import type { Match, Source, Span } from "./search";

/** The name in `::highlight(quire-find)` of the style sheet. */
const NAME = "quire-find";
const VERBATIM = ":scope > .cell-body > pre.code, :scope > .cell-body > .ask";

/** A point in a text that is cut in pieces: the index of the piece, and the offset in it. */
type Point = [piece: number, offset: number];

/**
 * Where spans of a text fall in its pieces (the text nodes of an element), given the pieces' lengths.
 * The spans are in order, are not empty and lie in the text. A span starts in the piece that holds its
 * first character and ends in the piece that holds its last one.
 */
export function locate(lengths: readonly number[], spans: readonly Span[]): { start: Point; end: Point }[] {
  let piece = 0;
  let before = 0; // the length of the text before `piece`
  const reach = (offset: number, inclusive: boolean): Point => {
    while (before + lengths[piece]! < offset || (!inclusive && before + lengths[piece]! === offset)) {
      before += lengths[piece]!;
      piece++;
    }
    return [piece, offset - before];
  };
  return spans.map((span) => ({ start: reach(span.from, false), end: reach(span.to, true) }));
}

function rangesIn(host: Element, spans: readonly Span[]): Range[] {
  const walker = document.createTreeWalker(host, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  while (walker.nextNode() !== null) nodes.push(walker.currentNode as Text);
  return locate(nodes.map((node) => node.length), spans).map(({ start, end }) => {
    const range = document.createRange();
    range.setStart(nodes[start[0]]!, start[1]);
    range.setEnd(nodes[end[0]]!, end[1]);
    return range;
  });
}

/** Marks `matches` in the cells under `page`. `sources` hold the text that the matches were found in. */
export function paintMatches(page: ParentNode, sources: readonly Source[], matches: readonly Match[]): void {
  // Firefox before 140 has no highlight registry: there the matches show in the editors only.
  if (!("highlights" in CSS)) return;
  const spans = new Map<string, Span[]>();
  for (const match of matches) {
    const inCell = spans.get(match.cell);
    if (inCell === undefined) spans.set(match.cell, [match]);
    else inCell.push(match);
  }
  const highlight = new Highlight();
  for (const { id, text } of sources) {
    const found = spans.get(id);
    if (found === undefined) continue;
    const host = page.querySelector(`section.cell[data-cell="${CSS.escape(id)}"]`)?.querySelector(VERBATIM);
    // An open editor, rendered text or a diff of Claude's edit stands there instead: nothing to mark.
    if (host == null || host.textContent !== text) continue;
    for (const range of rangesIn(host, found)) highlight.add(range);
  }
  CSS.highlights.set(NAME, highlight);
}

export function clearMatches(): void {
  if ("highlights" in CSS) CSS.highlights.delete(NAME);
}
