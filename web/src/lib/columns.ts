/** How many monospace characters fit on a line of a box: for text that the server lays out to a width. */

import { type RefObject, useEffect, useState } from "react";

/** The limits of a width in the protocol. */
const MIN_COLUMNS = 20;
const MAX_COLUMNS = 400;

/** Text to measure, to learn how wide one character is. */
export const PROBE = "0".repeat(20);
const RESIZE_PAUSE_MS = 150;

/** How many monospace characters fit a box. Null: the box or the character has no size yet. */
export function fitColumns(boxWidth: number, characterWidth: number): number | null {
  if (!(boxWidth > 0) || !(characterWidth > 0)) return null;
  return Math.min(MAX_COLUMNS, Math.max(MIN_COLUMNS, Math.floor(boxWidth / characterWidth)));
}

/** How many characters of `probe` (an element that shows PROBE in the text's font) fit the inside of
 * `box`. Follows the size of the box. */
export function useFittingColumns(box: RefObject<HTMLElement | null>, probe: RefObject<HTMLElement | null>): number | null {
  const [columns, setColumns] = useState<number | null>(null);
  useEffect(() => {
    const host = box.current;
    const ruler = probe.current;
    if (host === null || ruler === null) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let gone = false;
    const measure = () => {
      if (gone) return;
      const style = getComputedStyle(host);
      const inner = host.clientWidth - Number.parseFloat(style.paddingLeft) - Number.parseFloat(style.paddingRight);
      const fit = fitColumns(inner, ruler.getBoundingClientRect().width / PROBE.length);
      if (fit !== null) setColumns(fit);
    };
    measure();
    // Dragging an edge resizes the box many times: measure when it rests.
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(measure, RESIZE_PAUSE_MS);
    });
    observer.observe(host);
    void document.fonts.ready.then(measure); // the width of a character depends on the font
    return () => {
      gone = true;
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [box, probe]);
  return columns;
}
