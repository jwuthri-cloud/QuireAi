/**
 * Jupyter counts a cursor position in Unicode code points; CodeMirror and JavaScript strings count
 * UTF-16 units. A character outside the basic plane (most emoji) is one code point but two units.
 */

function isPair(text: string, at: number): boolean {
  const high = text.charCodeAt(at);
  const low = text.charCodeAt(at + 1);
  return high >= 0xd800 && high <= 0xdbff && low >= 0xdc00 && low <= 0xdfff;
}

/** The code points before `units` UTF-16 units of `text`. */
export function toCodePoints(text: string, units: number): number {
  let points = 0;
  for (let at = 0; at < units; at += at + 1 < units && isPair(text, at) ? 2 : 1) points += 1;
  return points;
}

/** The UTF-16 units before `points` code points of `text`; the end of the text at most. */
export function toUtf16(text: string, points: number): number {
  let at = 0;
  for (let count = 0; count < points && at < text.length; count += 1) at += isPair(text, at) ? 2 : 1;
  return at;
}
