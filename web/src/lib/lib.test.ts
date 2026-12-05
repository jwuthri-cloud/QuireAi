import { parseSize, resizeKeys } from "./Resizer";
import { describe, expect, it } from "vitest";
import { commandKey, globalKey } from "../notebook/keyboard";
import { MIME_ORDER, WIDGET_VIEW, asText, pickMime, planHtml } from "../outputs/mime";
import { diffLines } from "./diff";
import { PLOTLY, pickMime as pick } from "../outputs/mime";
import { isFigure, plotlyBody } from "../outputs/PlotlyOutput";
import { mermaidBody } from "./MermaidDiagram";
import { inlineScript, scriptJson } from "./SandboxFrame";
import { type Draft, readAttachment } from "./attachments";
import { formatBytes, formatDuration, formatExact, formatSeconds, formatTokens, formatWhen } from "./format";
import { findMentions, splitMentions } from "./mentions";

const key = (k: string, extra: Partial<{ shift: boolean; mod: boolean; alt: boolean; selection: boolean }> = {}) => ({
  key: k,
  shift: false,
  mod: false,
  alt: false,
  selection: false,
  ...extra,
});

describe("mentions", () => {
  it("finds cell and variable mentions, not emails or prices", () => {
    const found = findMentions("Why is $df flat in @3? mail a@3.io, cost $5, $$x, see @above not @aboveboard");
    expect(found.map((m) => [m.kind, m.text])).toEqual([
      ["variable", "$df"],
      ["cell", "@3"],
      ["cell", "@above"],
    ]);
  });

  it("splits a prompt into text and mentions", () => {
    const parts = splitMentions("@12 uses $model_v2.");
    expect(parts.map((part) => (typeof part === "string" ? part : part.text))).toEqual(["@12", " uses ", "$model_v2", "."]);
  });
});

describe("diffLines", () => {
  it("marks changed lines only", () => {
    const diff = diffLines("def f():\n    return a(400)\n", "def f():\n    return a(total)\n");
    expect(diff.map((line) => line.kind)).toEqual(["same", "del", "add", "same"]);
  });

  it("handles pure insertions and deletions", () => {
    expect(diffLines("a\nc", "a\nb\nc").map((l) => l.kind)).toEqual(["same", "add", "same"]);
    expect(diffLines("a\nb\nc", "a\nc").map((l) => l.kind)).toEqual(["same", "del", "same"]);
  });
});

describe("format", () => {
  it("shortens token counts and durations", () => {
    expect([formatTokens(950), formatTokens(3400), formatTokens(21_480), formatTokens(180_000)]).toEqual([
      "950",
      "3.4k",
      "21.5k",
      "180k",
    ]);
    expect([formatSeconds(0.42), formatSeconds(11.2), formatSeconds(75)]).toEqual(["0.4 s", "11 s", "1 min 15 s"]);
  });
});

describe("the time of a run", () => {
  it("writes how long it took in the unit that fits", () => {
    const shown = [0.0004, 0.12, 0.9996, 3.21, 9.96, 42.4, 59.6, 185, 3599.7, 3725].map(formatDuration);
    expect(shown).toEqual(["1 ms", "120 ms", "1.0 s", "3.2 s", "10 s", "42 s", "1 min 0 s", "3 min 5 s", "1 h 0 min", "1 h 2 min"]);
  });

  it("says when it was, the nearer the shorter", () => {
    const now = new Date("2026-12-05T14:30:00Z");
    const at = (iso: string, zone = "UTC") => formatWhen(new Date(iso), now, "en-GB", zone);
    expect(at("2026-12-05T14:29:30Z")).toBe("just now");
    expect(at("2026-12-05T14:30:20Z")).toBe("just now"); // a clock a little ahead
    expect(at("2026-12-05T14:18:00Z")).toBe("12 min ago");
    expect(at("2026-12-05T13:30:01Z")).toBe("59 min ago");
    expect(at("2026-12-05T09:05:00Z")).toBe("today 09:05");
    expect(at("2026-12-04T23:59:00Z")).toBe("yesterday 23:59");
    expect(at("2026-12-03T14:05:00Z")).toBe("3 Dec, 14:05");
    expect(at("2025-12-31T08:00:00Z")).toBe("31 Dec 2025, 08:00");
    // The day is the reader's: 00:30 UTC on the 5th is still the 4th in New York, where it is 09:30 now.
    expect(at("2026-12-05T00:30:00Z", "America/New_York")).toBe("yesterday 19:30");
    // The clock and the date follow the reader's language. (The exact spaces and commas are the runtime's.)
    expect(formatWhen(new Date("2026-12-05T09:05:00Z"), now, "en-US", "UTC")).toMatch(/^today 09:05\sAM$/u);
    expect(formatExact(new Date("2026-12-05T14:05:32Z"), "en-GB", "UTC")).toMatch(/^Saturday,? 5 December 2026 at 14:05:32$/);
  });
});

describe("mime", () => {
  it("picks the richest type the page can show", () => {
    expect(pickMime({ "text/plain": "<Figure>", "image/png": "AAAA" })).toBe("image/png");
    expect(pickMime({ "text/plain": "df", "text/html": "<table></table>" })).toBe("text/html");
    expect(pickMime({ "application/x-unknown": {} })).toBeNull();
  });

  it("shows a widget, not the text that ipywidgets sends with it", () => {
    const shown = { "text/plain": "IntSlider(value=3)", "application/vnd.jupyter.widget-view+json": { model_id: "m" } };
    expect(pickMime(shown)).toBe(WIDGET_VIEW);
    expect(MIME_ORDER[0]).toBe(WIDGET_VIEW);
    expect(MIME_ORDER.at(-1)).toBe("text/plain");
  });

  it("joins nbformat line lists and refuses non-text", () => {
    expect(asText(["a\n", "b"])).toBe("a\nb");
    expect(asText({ a: 1 })).toBeNull();
  });

  it("frames HTML with scripts or its own style sheet, keeps pandas tables inline", () => {
    expect(planHtml('<div><style scoped>.dataframe th{}</style><table class="dataframe"></table></div>')).toBe("inline");
    expect(planHtml("<b>bold</b>")).toBe("inline");
    expect(planHtml("<div><script>alert(1)</script></div>")).toBe("frame");
    expect(planHtml("<style>#T_1 td{color:red}</style><table id='T_1'></table>")).toBe("frame");
  });
});

describe("keyboard", () => {
  it("maps single keys in command mode", () => {
    expect(commandKey(key("j"), null).command).toBe("select.next");
    expect(commandKey(key("Enter"), null).command).toBe("cell.edit");
    expect(commandKey(key("Enter", { shift: true }), null).command).toBe("cell.run-advance");
    expect(commandKey(key("Enter", { mod: true }), null).command).toBe("cell.run");
    expect(commandKey(key("q"), null)).toEqual({ command: null, pending: null });
  });

  it("needs the chord key twice", () => {
    expect(commandKey(key("d"), null)).toEqual({ command: null, pending: "d" });
    expect(commandKey(key("d"), "d")).toEqual({ command: "cell.delete", pending: null });
    expect(commandKey(key("i"), "d")).toEqual({ command: null, pending: "i" });
    expect(commandKey(key("0"), "0").command).toBe("kernel.restart");
  });

  it("cuts, copies and pastes the cell, but leaves Cmd+C to selected text", () => {
    expect(["x", "v", "z"].map((k) => commandKey(key(k), null).command)).toEqual([
      "cell.cut",
      "cell.paste",
      "cell.undo-delete",
    ]);
    expect(["x", "c", "v"].map((k) => commandKey(key(k, { mod: true }), null).command)).toEqual([
      "cell.cut",
      "cell.copy",
      "cell.paste",
    ]);
    expect(commandKey(key("c", { mod: true, selection: true }), null).command).toBeNull();
    expect(commandKey(key("c", { mod: true, shift: true }), null).command).toBeNull();
    expect(commandKey(key("a", { mod: true }), null).command).toBeNull();
  });

  it("keeps global shortcuts apart", () => {
    expect(globalKey(key("s", { mod: true }))).toBe("notebook.save");
    expect(globalKey(key("K", { mod: true }))).toBe("claude.focus");
    expect(globalKey(key("j", { mod: true }))).toBe("view.terminal");
    expect(globalKey(key("P", { mod: true, shift: true }))).toBe("view.palette");
    expect(globalKey(key("s"))).toBeNull();
  });
});

describe("attachments", () => {
  it("reads an image and a text file for sending", async () => {
    const image = await readAttachment(new File([new Uint8Array([137, 80, 78, 71, 0, 255])], "plot.png", { type: "image/png" }), []);
    expect(image).toMatchObject({ name: "plot.png", media_type: "image/png", size: 6, data: "iVBORwD/" });
    const text = await readAttachment(new File(["région,3\n"], "orders.csv", { type: "text/csv" }), []);
    expect(text).toMatchObject({ name: "orders.csv", size: 10 });
    expect(atob((text as Draft).data)).toBe("r\u00c3\u00a9gion,3\n"); // the UTF-8 bytes
  });

  it("says why a file cannot be attached", async () => {
    const held = (count: number, size: number): Draft[] =>
      Array.from({ length: count }, (_, id) => ({ id, name: "a", media_type: "image/png", data: "", size }));
    const small = new File(["x"], "notes.txt");
    expect(await readAttachment(new File([new Uint8Array([255, 254, 0])], "model.bin"), [])).toContain("model.bin is not an image");
    expect(await readAttachment(new File([new Uint8Array(5 * 1024 * 1024 + 1)], "big.csv"), [])).toBe("big.csv is larger than 5 MB.");
    expect(await readAttachment(small, held(5, 1))).toBe("At most 5 files go with one message.");
    expect(await readAttachment(small, held(2, 5 * 1024 * 1024))).toContain("larger than 10 MB together");
  });

  it("formats sizes", () => {
    expect([formatBytes(900), formatBytes(20_480), formatBytes(3 * 1024 * 1024), formatBytes(1_600_000)]).toEqual([
      "900 B",
      "20 KB",
      "3 MB",
      "1.5 MB",
    ]);
  });
});

describe("library frames", () => {
  const LIB = inlineScript("window.lib = 1;");

  it("picks the Plotly figure over the HTML that plotly also sends", () => {
    expect(pick({ "text/html": "<div>", [PLOTLY]: { data: [] }, "text/plain": "Figure()" })).toBe(PLOTLY);
    expect([isFigure({ data: [] }), isFigure({ layout: {} }), isFigure([]), isFigure("x")]).toEqual([true, false, false, false]);
  });

  it("draws a figure at its own height, and nothing in it can close the script tag", () => {
    const body = plotlyBody({ data: [{ type: "bar", name: "</script><script>alert(1)" }], layout: { height: 300 } }, LIB);
    expect(body).toContain('<div id="plot" style="height: 300px">');
    expect(body).toContain(LIB);
    expect(body).toContain("\\u003c/script>\\u003cscript>alert(1)");
    expect(body.split("</script>")).toHaveLength(3); // the library tag and the drawing script, no third one
    expect(plotlyBody({ data: [] }, LIB)).toContain("height: 450px");
    expect(scriptJson({ a: "<b>" })).toBe('{"a":"\\u003cb>"}');
    expect(() => inlineScript('document.write("</script>")')).toThrow("cannot be put in an inline script");
  });

  it("hands mermaid the source as text, in strict mode, with the page's theme", () => {
    const body = mermaidBody("graph TD\n  A[<img src=x>] --> B", LIB, "dark");
    expect(body).toContain('<pre class="mermaid">graph TD\n  A[&lt;img src=x&gt;] --&gt; B</pre>');
    expect(body).toContain('"securityLevel":"strict"');
    expect(body).toContain('"theme":"dark"');
    expect(mermaidBody("graph TD", LIB, "light")).toContain('"theme":"default"');
  });
});

describe("sizes kept in the browser", () => {
  it("reads a stored size, and nothing from what is not a size", () => {
    expect([parseSize("412.6"), parseSize("300")]).toEqual([413, 300]);
    expect([parseSize(null), parseSize(""), parseSize("wide"), parseSize("0"), parseSize("-40")]).toEqual([
      null,
      null,
      null,
      null,
      null,
    ]);
  });

  it("grow a part with the arrow that moves its strip away from it", () => {
    expect(resizeKeys("x", false)).toEqual({ grow: "ArrowLeft", shrink: "ArrowRight" }); // the panel on the right
    expect(resizeKeys("y", false)).toEqual({ grow: "ArrowUp", shrink: "ArrowDown" }); // the drawer at the bottom
    expect(resizeKeys("x", true)).toEqual({ grow: "ArrowRight", shrink: "ArrowLeft" }); // the sidebar on the left
  });
});
