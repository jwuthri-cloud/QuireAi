/** Completion and docs from the kernel: positions, the kernel's answer as CodeMirror options, the call
 * the cursor is in, and the requests of the page. No DOM. */

import { CompletionContext, type CompletionResult } from "@codemirror/autocomplete";
import { python } from "@codemirror/lang-python";
import { ensureSyntaxTree } from "@codemirror/language";
import { EditorState } from "@codemirror/state";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, CompleteReply, KernelState } from "../protocol/types";
import { COMPLETE_WAIT_MS, CodeHelp } from "../sync/codeHelp";
import { callAt, signatureOf } from "./calls";
import { kernelCompletion, kernelResult, mergeResults, tabCompletesAt } from "./kernelCompletion";
import type { KernelHelp } from "./kernelHelp";
import { toCodePoints, toUtf16 } from "./positions";

function pythonState(doc: string): EditorState {
  const state = EditorState.create({ doc, extensions: [python()] });
  ensureSyntaxTree(state, state.doc.length);
  return state;
}

describe("Tab", () => {
  const at = (doc: string, anchor: number, head = anchor) => EditorState.create({ doc, selection: { anchor, head } });

  it("asks for completions right after code", () => {
    expect(tabCompletesAt(at("df.", 3))).toBe(true);
    expect(tabCompletesAt(at("pri", 3))).toBe(true);
    expect(tabCompletesAt(at("clip(", 5))).toBe(true);
    expect(tabCompletesAt(at("x = 1\nx.", 8))).toBe(true);
  });

  it("indents at the start of a line, after a space and with a selection", () => {
    expect(tabCompletesAt(at("", 0))).toBe(false);
    expect(tabCompletesAt(at("if x:\n", 6))).toBe(false);
    expect(tabCompletesAt(at("if x:\n    ", 10))).toBe(false);
    expect(tabCompletesAt(at("x = ", 4))).toBe(false);
    expect(tabCompletesAt(at("value", 0, 5))).toBe(false);
  });
});

describe("cursor positions", () => {
  const text = 'a = "🙂"\nb';
  it("count an emoji as one code point for Jupyter and two units for CodeMirror", () => {
    expect(text.length).toBe(10);
    expect(toCodePoints(text, text.length)).toBe(9);
    expect(toUtf16(text, 9)).toBe(10);
    expect(toCodePoints(text, 5)).toBe(5); // before the emoji, nothing changes
    expect(toUtf16(text, 6)).toBe(7); // right after it
    expect(toCodePoints(text, 7)).toBe(6);
  });
  it("never go past the end of the text", () => {
    expect(toUtf16("ab", 9)).toBe(2);
  });
});

describe("the kernel's answer as options", () => {
  const reply = (start: number, end: number): CompleteReply => ({
    t: "complete",
    id: 1,
    start,
    end,
    matches: [
      { text: "fit", type: "function", signature: "(data, epochs=3)" },
      { text: "frame", type: "instance", signature: null },
      { text: "%%time", type: null, signature: null },
    ],
  });

  it("shows IPython's kind and maps the range to the editor's positions, past an emoji", () => {
    const text = 's = "🙂"; model.f';
    const points = toCodePoints(text, text.length);
    const result = kernelResult(reply(points - 1, points), text)!;
    expect(result.from).toBe(text.length - 1);
    expect(result.to).toBe(text.length);
    expect(text.slice(result.from, result.to)).toBe("f");
    expect(result.options).toEqual([
      { label: "fit", detail: "function", type: "function", info: "fit(data, epochs=3)" },
      { label: "frame", detail: "instance", type: "variable" },
      { label: "%%time" },
    ]);
  });

  it("is nothing when the kernel offers nothing", () => {
    expect(kernelResult({ t: "complete", id: 2, start: 3, end: 3, matches: [] }, "abc")).toBeNull();
  });

  it("merges with the editor's own options: same range only, the kernel's option first", () => {
    const kernel: CompletionResult = { from: 4, options: [{ label: "frame", detail: "instance" }] };
    const local: CompletionResult = { from: 4, options: [{ label: "frame" }, { label: "format" }] };
    const elsewhere: CompletionResult = { from: 0, options: [{ label: "other" }] };
    expect(mergeResults(kernel, [local, elsewhere, null])!.options).toEqual([
      { label: "frame", detail: "instance" },
      { label: "format" },
    ]);
    expect(mergeResults(null, [null, local])).toEqual(local);
    expect(mergeResults(null, [null])).toBeNull();
  });
});

describe("the completion source", () => {
  function fakeHelp(reply: CompleteReply | null, available = true) {
    const asked: [string, number][] = [];
    const help: KernelHelp = {
      available: () => available,
      complete: async (code, cursor) => {
        asked.push([code, cursor]);
        return reply;
      },
      inspect: async () => null,
    };
    return { help, asked };
  }
  const labels = (result: CompletionResult | null) => result?.options.map((option) => option.label) ?? [];

  it("asks the kernel in code points and merges its options with the names of the cell", async () => {
    const doc = 'fruit = "🍎"\nfr';
    const points = toCodePoints(doc, doc.length);
    const { help, asked } = fakeHelp({
      t: "complete",
      id: 1,
      start: points - 2,
      end: points,
      matches: [{ text: "frozenset", type: "class", signature: null }],
    });
    const result = await kernelCompletion(() => help)(new CompletionContext(pythonState(doc), doc.length, false));
    expect(asked).toEqual([[doc, doc.length - 1]]);
    expect(result!.from).toBe(doc.length - 2);
    expect(labels(result)).toContain("frozenset");
    expect(labels(result)).toContain("fruit"); // the editor's own: a name bound in the cell
  });

  it("offers the editor's own options alone when the kernel is off or does not answer", async () => {
    const doc = "fruit = 1\nfr";
    const off = fakeHelp(null, false);
    const silent = fakeHelp(null);
    for (const { help, asked } of [off, silent]) {
      const result = await kernelCompletion(() => help)(new CompletionContext(pythonState(doc), doc.length, false));
      expect(labels(result)).toContain("fruit");
      expect(asked.length).toBe(help === off.help ? 0 : 1);
    }
    const none = await kernelCompletion(() => null)(new CompletionContext(pythonState(doc), doc.length, false));
    expect(labels(none)).toContain("fruit");
  });

  it("asks the kernel while typing only after a name, a dot, a magic or a key", async () => {
    const { help, asked } = fakeHelp(null);
    const source = kernelCompletion(() => help);
    for (const doc of ["x = (", "x = 1 + ", "frame.", "%ti", 'd["']) {
      await source(new CompletionContext(pythonState(doc), doc.length, false));
    }
    expect(asked.map(([code]) => code)).toEqual(["frame.", "%ti", 'd["']);
    await source(new CompletionContext(pythonState("open('./"), 8, true)); // the shortcut asks anywhere
    expect(asked.length).toBe(4);
  });
});

describe("the call under the cursor", () => {
  it("is the innermost call whose brackets hold the cursor", () => {
    const doc = "model.fit(load(path), epochs=3)";
    const state = pythonState(doc);
    const fit = { callee: doc.indexOf("("), open: doc.indexOf("(") };
    expect(callAt(state, doc.indexOf("(") + 1)).toEqual(fit);
    expect(callAt(state, doc.indexOf("path"))).toEqual({ callee: doc.indexOf("(path"), open: doc.indexOf("(path") });
    expect(callAt(state, doc.indexOf("epochs"))).toEqual(fit);
    expect(callAt(state, doc.length)).toBeNull(); // after the closing bracket
    expect(callAt(state, 3)).toBeNull();
  });

  it("is found in a call that is not closed yet, and not inside other brackets", () => {
    const doc = "print(1, ";
    expect(callAt(pythonState(doc), doc.length)).toEqual({ callee: 5, open: 5 });
    expect(callAt(pythonState("x = (1, "), 8)).toBeNull();
    expect(callAt(pythonState("x = [1, "), 8)).toBeNull();
  });
});

describe("the signature in IPython's docs", () => {
  it("is the text after the signature header, without colour codes", () => {
    const docs =
      "\u001b[31mSignature:\u001b[39m f(a, *, b=\u001b[32m1\u001b[39m)\n\u001b[31mDocstring:\u001b[39m Doc f.\n\u001b[31mType:\u001b[39m      function";
    expect(signatureOf(docs)).toBe("f(a, *, b=1)");
  });
  it("can be an init signature over several lines", () => {
    const docs = "Init signature:\nModel(\n    data,\n    epochs=3,\n)\nDocstring:      A model.";
    expect(signatureOf(docs)).toBe("Model(\n    data,\n    epochs=3,\n)");
  });
  it("is null when the docs have none", () => {
    expect(signatureOf("Type:        int\nString form: 3\nDocstring: int([x]) -> integer")).toBeNull();
  });
});

describe("the page's requests", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  function link(state: KernelState | null) {
    const sent: ClientMessage[] = [];
    const help = new CodeHelp({
      send: (message) => {
        sent.push(message);
        return true;
      },
      kernel: () => state,
    });
    return { help, sent };
  }

  it("ask nothing while no kernel runs", async () => {
    for (const state of [null, "off", "starting", "dead"] as const) {
      const { help, sent } = link(state);
      expect(help.available()).toBe(false);
      expect(await help.complete("pri", 3)).toBeNull();
      expect(await help.inspect("print", 5)).toBeNull();
      expect(sent).toEqual([]);
    }
  });

  it("ask a kernel that runs a cell or is paused in the debugger", () => {
    for (const state of ["idle", "busy", "paused"] as const) expect(link(state).help.available()).toBe(true);
  });

  it("number each request and drop an answer nobody waits for", async () => {
    const { help, sent } = link("busy");
    const first = help.complete("fr", 2);
    const second = help.inspect("print", 5);
    expect(sent).toEqual([
      { t: "complete", id: 1, code: "fr", cursor: 2 },
      { t: "inspect", id: 2, code: "print", cursor: 5 },
    ]);
    help.receive({ t: "complete", id: 99, start: 0, end: 0, matches: [] }); // not asked: dropped
    help.receive({ t: "inspect", id: 2, found: true, text: "Docstring: Prints." });
    help.receive({ t: "complete", id: 1, start: 0, end: 2, matches: [] });
    expect(await second).toEqual({ t: "inspect", id: 2, found: true, text: "Docstring: Prints." });
    expect(await first).toEqual({ t: "complete", id: 1, start: 0, end: 2, matches: [] });
  });

  it("give up on a slow kernel, and drop its late answer", async () => {
    vi.useFakeTimers();
    const { help } = link("idle");
    const asked = help.complete("fr", 2);
    vi.advanceTimersByTime(COMPLETE_WAIT_MS);
    expect(await asked).toBeNull();
    help.receive({ t: "complete", id: 1, start: 0, end: 2, matches: [] }); // too late: nothing happens
  });
});
