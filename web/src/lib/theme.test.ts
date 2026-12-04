import { describe, expect, it } from "vitest";
import { highlightPython } from "../editor/highlight";
import themesCss from "../styles/themes.css?raw";
import tokensCss from "../styles/tokens.css?raw";
import { THEMES } from "./theme";

/** The colours one theme sets as plain hex values, by token name. */
function palette(css: string, id: string): Record<string, string> {
  const block = new RegExp(`\\[data-theme="${id}"\\]\\s*\\{([^}]*)\\}`).exec(css)?.[1];
  if (block === undefined) throw new Error(`no colours for theme '${id}'`);
  return Object.fromEntries([...block.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{6})\b/g)].map((match) => [match[1]!, match[2]!]));
}

function luminance(hex: string): number {
  const channel = (at: number) => {
    const value = Number.parseInt(hex.slice(at, at + 2), 16) / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

/** WCAG contrast ratio of two colours, 1 to 21. */
function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (light + 0.05) / (dark + 0.05);
}

const EDITOR_THEMES = THEMES.filter((theme) => theme.origin !== "Quire");

describe("themes", () => {
  it("lists each theme once, and the style sheet has colours for every one", () => {
    expect(new Set(THEMES.map((theme) => theme.id)).size).toBe(THEMES.length);
    expect(THEMES.slice(0, 2).map((theme) => theme.id)).toEqual(["dark", "light"]); // what index.html picks by default
    for (const theme of EDITOR_THEMES) {
      const colours = palette(themesCss, theme.id);
      expect(themesCss).toMatch(new RegExp(`\\[data-theme="${theme.id}"\\] \\{\\s*color-scheme: ${theme.scheme};`));
      for (const token of ["bg", "bg-2", "raise", "ink-1", "ink-4", "accent", "syn-keyword", "syn-comment", "ansi-cyan"]) {
        expect(colours[token], `${theme.id} --${token}`).toBeDefined();
      }
    }
    expect(tokensCss).toContain('[data-theme="light"]');
  });

  it("keeps interface text readable in every editor theme", () => {
    const weak: string[] = [];
    const check = (theme: string, what: string, ratio: number, least: number) => {
      if (ratio < least) weak.push(`${theme}: ${what} is ${ratio.toFixed(2)}:1, under ${least}:1`);
    };
    for (const { id } of EDITOR_THEMES) {
      const c = palette(themesCss, id);
      for (const ground of ["bg", "bg-2"]) {
        // Text: WCAG AA.
        for (const ink of ["ink-1", "ink-2", "ink-3", "accent-ink"]) check(id, `${ink} on ${ground}`, contrast(c[ink]!, c[ground]!), 4.5);
        // Marks and state colours: the 3:1 of graphics and large text.
        for (const mark of ["accent", "live", "warn", "bad"]) check(id, `${mark} on ${ground}`, contrast(c[mark]!, c[ground]!), 3);
      }
      // Button text sits on the accent, and on its hover colour.
      check(id, "on-accent on accent", contrast(c["on-accent"]!, c.accent!), 4.5);
      check(id, "on-accent on accent-ink", contrast(c["on-accent"]!, c["accent-ink"]!), 4.5);
      // Syntax and terminal colours are the editor theme's own, and some are soft by design (Solarized).
      // This only catches a colour that would be close to invisible.
      for (const [token, colour] of Object.entries(c)) {
        if (token.startsWith("syn-") || token.startsWith("ansi-")) check(id, `${token} on bg`, contrast(colour, c.bg!), 2.4);
      }
    }
    expect(weak).toEqual([]);
  });

  it("tells the kinds of token apart that editor themes colour differently", () => {
    const classes = (code: string) =>
      Object.fromEntries(
        highlightPython(code).flatMap((node) =>
          typeof node === "object" && node !== null && "props" in node
            ? [[String((node.props as { children: string }).children), (node.props as { className: string }).className]]
            : [],
        ),
      );
    const found = classes("class Net(Base):\n    def fit(self, x):\n        return x.mean() + 1 if x is not None else True");
    expect(found).toMatchObject({
      class: "tok-d",
      def: "tok-d",
      Net: "tok-t",
      fit: "tok-f",
      return: "tok-k",
      mean: "tok-f",
      "+": "tok-o",
      "1": "tok-n",
      None: "tok-a",
      True: "tok-a",
      x: "tok-v",
    });
  });
});
