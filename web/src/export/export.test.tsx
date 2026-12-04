/** The exported files: the percent script, the HTML page, and their names. */

import { describe, expect, it } from "vitest";
import type { ArmsBlock, Cell, Output } from "../protocol/types";
import { makeCell, makeSnapshot, makeTurn } from "../sync/testing";
import { reduce } from "../sync/reducer";
import tokensCss from "../styles/tokens.css?raw";
import { type ExportDoc, exportDocOf, fileName, notebookName } from "./document";
import { LIBRARY_MARK, PAPER_TOKENS, type Library, htmlPage, renderNotebook, toHtml } from "./html";
import { commentMagics, toPercentScript } from "./python";

const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";

function doc(cells: Cell[], extra: Partial<ExportDoc> = {}): ExportDoc {
  return { name: "analysis", cells, turns: new Map(), armTurns: new Map(), ...extra };
}

function code(id: string, source: string, outputs: Output[] = []): Cell {
  return makeCell(id, { source, outputs });
}

const BLOCK: ArmsBlock = {
  id: "g1",
  goal: "Try two models",
  origin: null,
  arms: [
    { id: "a", title: "Linear", instruction: "Fit a line.", status: "done", verdict: "R² is 0.8.", leaked: [] },
    { id: "b", title: "Tree", instruction: "Fit a tree.", status: "done", verdict: "", leaked: [] },
  ],
};

const ARM_CELLS: Cell[] = [
  makeCell("head", { kind: "markdown", source: "", metadata: { quire: { arms: BLOCK } } }),
  makeCell("a1", { source: "fit_line()", metadata: { quire: { arm: { group: "g1", id: "a" } } } }),
  makeCell("b1", { source: "fit_tree()", metadata: { quire: { arm: { group: "g1", id: "b" } } } }),
];

describe("python script", () => {
  it("writes code, text, raw and agent cells in the percent format", () => {
    const cells = [
      makeCell("t", { kind: "markdown", source: "# Title\n\nSome *text*." }),
      code("c", "x = 1\nprint(x)\n"),
      makeCell("r", { kind: "raw", source: "raw text" }),
      makeCell("q", { kind: "agent", source: "Why is @2 slow?", metadata: { quire: { answer: "It *loops*." } } }),
    ];
    expect(toPercentScript(doc(cells))).toBe(
      [
        "# %% [markdown]",
        "# # Title",
        "#",
        "# Some *text*.",
        "",
        "# %%",
        "x = 1",
        "print(x)",
        "",
        "# %% [raw]",
        "# raw text",
        "",
        "# %% [markdown]",
        "# **Question to Claude**",
        "#",
        "# > Why is @2 slow?",
        "#",
        "# **Claude**",
        "#",
        "# It *loops*.",
        "",
      ].join("\n"),
    );
  });

  it("takes the answer of this session's turn over the stored one", () => {
    const ask = makeCell("q", { kind: "agent", source: "Hi", metadata: { quire: { answer: "old" } } });
    const turns = new Map([["q", makeTurn("t1", { cell: "q", answer: "new", status: "done" })]]);
    const script = toPercentScript(doc([ask], { turns }));
    expect(script).toContain("# new");
    expect(script).not.toContain("old");
  });

  it("writes an empty cell as its marker alone, and an empty notebook as an empty file", () => {
    expect(toPercentScript(doc([code("a", ""), makeCell("b", { kind: "markdown" })]))).toBe("# %%\n\n# %% [markdown]\n");
    expect(toPercentScript(doc([]))).toBe("");
  });

  it("ends with exactly one newline", () => {
    for (const source of ["x = 1", "x = 1\n"]) expect(toPercentScript(doc([code("a", source)]))).toBe("# %%\nx = 1\n");
  });

  it("keeps a `# %%` that is in the text: commented in a text cell, as it is in code (as Jupytext does)", () => {
    const script = toPercentScript(
      doc([makeCell("t", { kind: "markdown", source: "# %% not a cell" }), code("c", "y = 2\n# %% comment")]),
    );
    expect(script).toBe("# %% [markdown]\n# # %% not a cell\n\n# %%\ny = 2\n# %% comment\n");
  });

  it("comments out IPython magics, but not inside a string", () => {
    expect(
      commentMagics([
        "%matplotlib inline",
        "  !pip list",
        "files = !ls",
        "df?",
        "ls",
        "%%time \\",
        "  more",
        'text = """',
        "%not a magic",
        '"""',
        "x = 5 % 2",
      ]),
    ).toEqual([
      "# %matplotlib inline",
      "  # !pip list",
      "# files = !ls",
      "# df?",
      "# ls",
      "# %%time \\",
      "#   more",
      'text = """',
      "%not a magic",
      '"""',
      "x = 5 % 2",
    ]);
  });

  it("writes a block of arms as each arm's label, verdict and cells", () => {
    const script = toPercentScript(doc(ARM_CELLS));
    expect(script).toBe(
      [
        "# %% [markdown]",
        "# **2 arms:** Try two models",
        "",
        "# %% [markdown]",
        "# ### Arm A · Linear",
        "#",
        "# Fit a line.",
        "#",
        "# R² is 0.8.",
        "",
        "# %%",
        "fit_line()",
        "",
        "# %% [markdown]",
        "# ### Arm B · Tree",
        "#",
        "# Fit a tree.",
        "",
        "# %%",
        "fit_tree()",
        "",
      ].join("\n"),
    );
  });
});

const FIGURE = { data: [{ type: "bar", x: [1, 2], y: [3, 4] }], layout: { title: { text: "Bars" } } };

const OUTPUTS: Output[] = [
  { output_type: "stream", name: "stdout", text: "\u001b[31mred\u001b[0m plain\n" },
  { output_type: "stream", name: "stderr", text: "careful\n" },
  { output_type: "execute_result", data: { "text/plain": "42" }, execution_count: 1 },
  { output_type: "display_data", data: { "image/png": PNG }, metadata: { "image/png": { width: 320 } } },
  { output_type: "display_data", data: { "image/jpeg": "/9j/AAA=" } },
  { output_type: "display_data", data: { "image/svg+xml": "<svg xmlns='http://www.w3.org/2000/svg'><circle r='4'/></svg>" } },
  { output_type: "display_data", data: { "text/html": "<div id='x'></div><script>document.title = 'owned'</script>" } },
  { output_type: "display_data", data: { "text/markdown": "**bold** and $x^2$" } },
  { output_type: "display_data", data: { "application/json": { a: [1, 2] } } },
  {
    output_type: "display_data",
    data: { "application/vnd.jupyter.widget-view+json": { model_id: "m1" }, "text/plain": "IntSlider(value=3)" },
  },
  {
    output_type: "error",
    ename: "ZeroDivisionError",
    evalue: "division by zero",
    traceback: ["\u001b[0;31mZeroDivisionError\u001b[0m: division by zero"],
  },
];

describe("html page", () => {
  it("shows every kind of output", () => {
    const { body, needs } = renderNotebook(doc([code("c", "import math", OUTPUTS)]));
    expect(needs).toEqual([]);
    expect(body).toContain("color:var(--ansi-red)");
    expect(body).toContain('class="out-stream out-stderr"');
    expect(body).toContain(">42<");
    expect(body).toContain(`src="data:image/png;base64,${PNG}" width="320"`);
    expect(body).toContain('src="data:image/jpeg;base64,/9j/AAA="');
    expect(body).toContain('src="data:image/svg+xml;charset=utf-8,');
    expect(body).toContain("<strong>bold</strong>");
    expect(body).toContain("<math");
    expect(body).toContain("&quot;a&quot;");
    expect(body).toContain("IntSlider(value=3)");
    expect(body).toContain('class="out-error"');
    expect(body).toContain('<span class="tok-k">import</span>');
  });

  it("puts HTML with a script in a sandboxed frame, and every frame is sandboxed without same-origin", () => {
    const plot: Output = { output_type: "display_data", data: { "application/vnd.plotly.v1+json": FIGURE } };
    const { body } = renderNotebook(doc([code("c", "", [...OUTPUTS, plot])]));
    const frames = body.match(/<iframe[^>]*>/g) ?? [];
    expect(frames).toHaveLength(2);
    for (const frame of frames) expect(frame).toContain('sandbox="allow-scripts"');
    expect(body).not.toContain("allow-same-origin");
    // The script is only in the frame's document, never markup of the page.
    expect(body).not.toContain("<script");
    expect(body).toContain("&lt;script&gt;document.title");
  });

  it("shows a script in markdown as text", () => {
    const { body } = renderNotebook(doc([makeCell("t", { kind: "markdown", source: "Hi <script>alert(1)</script>" })]));
    expect(body).not.toContain("<script");
    expect(body).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
  });

  it("renders text cells: tables, maths, code blocks", () => {
    const source = "| a | b |\n|---|---|\n| 1 | 2 |\n\n$$\ne^{i\\pi}\n$$\n\n```python\nx = 1\n```";
    const { body } = renderNotebook(doc([makeCell("t", { kind: "markdown", source })]));
    expect(body).toContain("<table>");
    expect(body).toContain('<math xmlns="http://www.w3.org/1998/Math/MathML" display="block">');
    expect(body).toContain('<code class="language-python">x = 1');
  });

  it("asks for plotly.js only when the notebook has a figure, and for mermaid only with a diagram", async () => {
    const plain = doc([code("c", "1", OUTPUTS)]);
    const plot = doc([code("c", "", [{ output_type: "display_data", data: { "application/vnd.plotly.v1+json": FIGURE } }])]);
    const diagram = doc([makeCell("t", { kind: "markdown", source: "```mermaid\ngraph TD; A-->B\n```" })]);
    const asked: Library[] = [];
    const load = (library: Library) => {
      asked.push(library);
      return Promise.resolve(`/* ${library} code */`);
    };
    const page = await toHtml(plain, load);
    expect(asked).toEqual([]);
    expect(page).not.toContain(`id="quire-library-`);

    const withPlot = await toHtml(plot, load);
    expect(asked).toEqual(["plotly"]);
    expect(withPlot.match(/\/\* plotly code \*\//g)).toHaveLength(1);
    expect(withPlot).toContain('data-library="plotly"');
    expect(withPlot).toContain(LIBRARY_MARK.replace(/</g, "&lt;").replace(/>/g, "&gt;"));

    asked.length = 0;
    const withDiagram = await toHtml(diagram, load);
    expect(asked).toEqual(["mermaid"]);
    expect(withDiagram).toContain('data-library="mermaid"');
    expect(withDiagram).toContain("graph TD; A--&amp;gt;B");
  });

  it("refuses library code that would end its script tag", () => {
    expect(() => htmlPage("n", "", new Map([["plotly", "a</script>b"]]))).toThrow(/inline script/);
  });

  it("shows a question to Claude with its answer, and each arm under its label", () => {
    const ask = makeCell("q", { kind: "agent", source: "Why $df?", metadata: { quire: { answer: "Because **x**." } } });
    const { body } = renderNotebook(doc([ask, ...ARM_CELLS]));
    expect(body).toContain("Question to Claude");
    expect(body).toContain('<span class="mention">$df</span>');
    expect(body).toContain("<strong>x</strong>");
    expect(body).toContain('<span class="arm-letter">A</span> Linear');
    expect(body).toContain('<span class="arm-letter">B</span> Tree');
    expect(body).toContain("R² is 0.8.");
    expect(body).toContain("fit_line");
    expect(body).toContain("fit_tree");
  });

  it("is a whole light page named after the notebook, with print rules", () => {
    const page = htmlPage("a <b>", "<main></main>", new Map());
    expect(page.startsWith("<!doctype html>")).toBe(true);
    expect(page).toContain('<html lang="en" data-theme="light">');
    expect(page).toContain("<title>a &lt;b&gt;</title>");
    expect(page).toContain("@media print");
    expect(page).not.toMatch(/<link|https?:\/\/(?!www\.w3\.org)/);
  });

  it("gives frames the paper theme's own token values", () => {
    const light = tokensCss.slice(tokensCss.indexOf('[data-theme="light"]'));
    for (const [name, value] of Object.entries(PAPER_TOKENS)) {
      const source = name === "--font-ui" ? tokensCss : light;
      expect(source).toContain(name === "--font-ui" ? value : `${name}: ${value};`);
    }
  });
});

describe("what is exported", () => {
  it("takes the drafts, every cell (hidden, folded, collapsed) and the notebook's name", () => {
    const cells = [
      makeCell("h", { kind: "markdown", source: "# Part", metadata: { quire: { folded: true } } }),
      code("c", "saved", []),
      makeCell("q", { kind: "agent", source: "?", metadata: { quire: { collapsed: true, hidden: true } } }),
    ];
    const state = reduce(null, makeSnapshot(cells, { path: "work/analysis.ipynb" }));
    const exported = exportDocOf(state, (cell) => (cell.id === "c" ? "draft" : cell.source));
    expect(exported.name).toBe("analysis");
    expect(exported.cells.map((cell) => cell.source)).toEqual(["# Part", "draft", "?"]);
    expect(toPercentScript(exported)).toContain("# %%\ndraft\n");
  });

  it("names the files after the notebook", () => {
    expect(notebookName("a/b/My notebook.ipynb")).toBe("My notebook");
    expect(notebookName("plain.IPYNB")).toBe("plain");
    expect(fileName("analysis", "py")).toBe("analysis.py");
    expect(fileName("analysis", "html")).toBe("analysis.html");
  });
});
