/**
 * The notebook as one HTML file that opens from disk, with no network and without Quire: the page's own
 * renderers drawn to static markup, in the light "paper" theme, with print rules for a PDF.
 *
 * A notebook is untrusted, as in the app: markup with scripts, Plotly figures and mermaid diagrams run in
 * frames with `sandbox="allow-scripts"` and no `allow-same-origin`; other HTML output is sanitised; HTML in
 * markdown is shown as text. A frame cannot load a library, so plotly.js and mermaid are in the file once,
 * when a figure or a diagram needs them, and the file's own script hands the code to each frame.
 */

import { createContext, useContext } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { PromptText } from "../agent/TurnBody";
import { highlightPython } from "../editor/highlight";
import { Markdown } from "../lib/Markdown";
import { mermaidBody } from "../lib/MermaidDiagram";
import { frameDocument } from "../lib/SandboxFrame";
import { type BlockRow, isBlock, rows } from "../notebook/arms";
import { sanitizeHtml } from "../outputs/HtmlOutput";
import { latexAsMarkdown, sizeOf } from "../outputs/Outputs";
import { Ansi } from "../outputs/AnsiText";
import { isFigure, plotlyBody } from "../outputs/PlotlyOutput";
import { PLOTLY, WIDGET_VIEW, asText, pickMime, planHtml } from "../outputs/mime";
import type { Cell, DisplayOutput, Output } from "../protocol/types";
import tokensCss from "../styles/tokens.css?raw";
import { type ExportDoc, answerOf, verdictOf } from "./document";
import exportCss from "./export.css?raw";

export type Library = "plotly" | "mermaid";

/** Where a frame's document gets the code of its library; the file's script puts it there. */
export const LIBRARY_MARK = "<!--quire:library-->";

/** The paper theme's values (styles/tokens.css) of the tokens that a frame's document uses. */
export const PAPER_TOKENS: Readonly<Record<string, string>> = {
  "--font-ui": "-apple-system, BlinkMacSystemFont, system-ui, sans-serif",
  "--ink-1": "#1d1b18",
  "--line-2": "rgba(60, 45, 20, 0.17)",
};

function paperToken(name: string): string {
  const value = PAPER_TOKENS[name];
  if (value === undefined) throw new Error(`no paper value for the token ${name}`);
  return value;
}

/** The libraries the rendered markup needs: the renderers add to it while they draw. */
const Needs = createContext<Set<Library>>(new Set());

function Frame({ body, title, library }: { body: string; title: string; library?: Library }) {
  const needs = useContext(Needs);
  if (library !== undefined) needs.add(library);
  // The file's script sets `srcdoc` once it listens for the frame's height, which the frame reports at once.
  return (
    <iframe
      className="out-frame"
      title={title}
      sandbox="allow-scripts"
      data-library={library}
      data-srcdoc={frameDocument(body, "light", paperToken)}
    />
  );
}

function Diagram({ code }: { code: string }) {
  return (
    <div className="mermaid-block">
      <Frame body={mermaidBody(code, LIBRARY_MARK, "light")} title="Mermaid diagram" library="mermaid" />
    </div>
  );
}

function Prose({ text, attachments }: { text: string; attachments?: Record<string, unknown> | null }) {
  return (
    <div className="prose">
      <Markdown text={text} attachments={attachments} exportDiagram={Diagram} />
    </div>
  );
}

function Note({ children }: { children: string }) {
  return <pre className="out-stream out-note">{children}</pre>;
}

/** Text with ANSI colours, all of it: a page to read or print has no "Show all lines". */
function Text({ text, className = "out-stream" }: { text: string; className?: string }) {
  return (
    <pre className={className}>
      <Ansi text={text} />
    </pre>
  );
}

function Display({ output }: { output: DisplayOutput }) {
  const mime = pickMime(output.data);
  if (mime === null) return <Note>{`No viewer for this output (${Object.keys(output.data).join(", ") || "empty"}).`}</Note>;
  const value = output.data[mime];
  if (mime === "application/json") return <Text text={JSON.stringify(value, null, 2)} />;
  if (mime === WIDGET_VIEW) {
    // A widget lives in the kernel: the file keeps the text the kernel sent in its place.
    const text = asText(output.data["text/plain"]);
    return text === null ? <Note>A widget: it is shown only while its kernel runs.</Note> : <Text text={text} />;
  }
  if (mime === PLOTLY) {
    if (!isFigure(value)) return <Note>This output is malformed: not a Plotly figure.</Note>;
    return <Frame body={plotlyBody(value, LIBRARY_MARK)} title="Plotly figure" library="plotly" />;
  }
  const text = asText(value);
  if (text === null) return <Note>{`This output is malformed: ${mime} must be text.`}</Note>;
  switch (mime) {
    case "text/html":
      return planHtml(text) === "frame" ? (
        <Frame body={text} title="Notebook output" />
      ) : (
        <div className="out-html" dangerouslySetInnerHTML={{ __html: sanitizeHtml(text) }} />
      );
    case "text/markdown":
    case "text/latex":
      return <Prose text={mime === "text/latex" ? latexAsMarkdown(text) : text} />;
    case "image/svg+xml":
      return <img className="out-image" alt="SVG output" src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`} />;
    case "image/png":
    case "image/jpeg":
      return (
        <img
          className="out-image"
          alt="Image output"
          src={`data:${mime};base64,${text.replace(/\s/g, "")}`}
          {...sizeOf(output, mime)}
        />
      );
    case "text/plain":
      return <Text text={text} />;
  }
}

function OutputView({ output }: { output: Output }) {
  switch (output.output_type) {
    case "stream":
      return <Text text={output.text} className={output.name === "stderr" ? "out-stream out-stderr" : "out-stream"} />;
    case "error":
      if (output.traceback.length > 0) return <Text text={output.traceback.join("\n")} className="out-error" />;
      return (
        <pre className="out-error">
          <span className="ename">{output.ename}</span>: {output.evalue}
        </pre>
      );
    case "display_data":
    case "execute_result":
      return <Display output={output} />;
  }
}

function CellView({ doc, cell }: { doc: ExportDoc; cell: Cell }) {
  switch (cell.kind) {
    case "code":
      return (
        <section className="cell cell--code">
          <div className="cell-count">[{cell.execution_count ?? " "}]</div>
          <pre className="code">{highlightPython(cell.source)}</pre>
          {cell.outputs.map((output, index) => (
            <div className="out" key={index}>
              <OutputView output={output} />
            </div>
          ))}
        </section>
      );
    case "markdown":
      return cell.source.trim() === "" ? null : (
        <section className="cell cell--text">
          <Prose text={cell.source} attachments={cell.attachments} />
        </section>
      );
    case "raw":
      return (
        <section className="cell cell--raw">
          <pre className="code code--raw">{cell.source}</pre>
        </section>
      );
    case "agent": {
      const answer = answerOf(doc, cell);
      const error = doc.turns.get(cell.id)?.error ?? null;
      return (
        <section className="cell cell--agent">
          <div className="kicker">Question to Claude</div>
          <div className="ask">
            <PromptText text={cell.source} />
          </div>
          {answer === "" ? <p className="out-note">No answer yet.</p> : <Prose text={answer} />}
          {error !== null && <pre className="out-error">{error}</pre>}
        </section>
      );
    }
  }
}

/** A block of arms: every arm, one after the other, each under its label. */
function ArmsView({ doc, row }: { doc: ExportDoc; row: BlockRow }) {
  const { block } = row;
  return (
    <section className="arms">
      <div className="kicker">{block.arms.length} arms</div>
      <div className="arms-goal">{block.goal}</div>
      {block.arms.map((arm) => {
        const verdict = verdictOf(doc, block, arm);
        return (
          <section className="arm" key={arm.id}>
            <h2 className="arm-label">
              <span className="arm-letter">{arm.id.toUpperCase()}</span> {arm.title}
            </h2>
            <p className="arm-task">{arm.instruction}</p>
            {verdict !== "" && <Prose text={verdict} />}
            {(row.cells[arm.id] ?? []).map((cell) => (
              <CellView key={cell.id} doc={doc} cell={cell} />
            ))}
          </section>
        );
      })}
    </section>
  );
}

function NotebookView({ doc }: { doc: ExportDoc }) {
  return (
    <main className="page">
      <header className="page-head">{doc.name}</header>
      {rows(doc.cells).map((row) =>
        isBlock(row) ? (
          <ArmsView key={row.header.id} doc={doc} row={row} />
        ) : (
          <CellView key={row.cell.id} doc={doc} cell={row.cell} />
        ),
      )}
    </main>
  );
}

/** The notebook's markup, and the libraries its frames need. */
export function renderNotebook(doc: ExportDoc): { body: string; needs: Library[] } {
  const needs = new Set<Library>();
  const body = renderToStaticMarkup(
    <Needs value={needs}>
      <NotebookView doc={doc} />
    </Needs>,
  );
  return { body, needs: [...needs].sort() };
}

/**
 * The file's own script. It gives each frame its document, with its library, sizes every frame to the
 * height the frame reports, and, opened as `#print`, prints once the frames have stopped changing.
 */
const PAGE_SCRIPT = `(() => {
  const MARK = ${JSON.stringify(LIBRARY_MARK).replace(/</g, "\\u003c")};
  const SETTLE_MS = 600;
  const PRINT_WAIT_MS = 15000;
  const frames = [...document.querySelectorAll("iframe.out-frame")];
  const printing = location.hash === "#print";
  const waiting = new Set(frames);
  let timer = null;
  let printed = false;
  const print = () => {
    if (printed) return;
    printed = true;
    window.print();
  };
  const settle = () => {
    if (!printing || waiting.size > 0 || document.readyState !== "complete") return;
    clearTimeout(timer);
    timer = setTimeout(print, SETTLE_MS);
  };
  addEventListener("message", (event) => {
    const frame = frames.find((candidate) => candidate.contentWindow === event.source);
    const height = event.data && event.data.quireFrameHeight;
    if (frame === undefined || typeof height !== "number") return;
    frame.style.height = height + "px";
    waiting.delete(frame);
    settle();
  });
  for (const frame of frames) {
    const doc = frame.dataset.srcdoc;
    const name = frame.dataset.library;
    if (name === undefined) {
      frame.srcdoc = doc;
      continue;
    }
    const code = document.getElementById("quire-library-" + name).textContent;
    const at = doc.indexOf(MARK);
    frame.srcdoc = doc.slice(0, at) + "<scr" + "ipt>" + code + "</scr" + "ipt>" + doc.slice(at + MARK.length);
  }
  addEventListener("load", () => {
    settle();
    // A frame that never reports does not hold the print back for ever.
    if (printing) setTimeout(print, PRINT_WAIT_MS);
  });
})();`;

function escapeText(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** The whole file. `libraries` holds the code of each library the markup needs. */
export function htmlPage(name: string, body: string, libraries: ReadonlyMap<Library, string>): string {
  const code = [...libraries].map(([library, text]) => {
    // Code that holds a script tag would end this tag early, and the frame's tag later.
    if (/<\/?script/i.test(text)) throw new Error(`${library} cannot be put in an inline script`);
    return `<script type="text/plain" id="quire-library-${library}">${text}</script>`;
  });
  return `<!doctype html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Quire">
<title>${escapeText(name)}</title>
<style>
${tokensCss}
${exportCss}
</style>
</head>
<body>
${body}
${code.join("\n")}
<script>${PAGE_SCRIPT}</script>
</body>
</html>
`;
}

/** The notebook as one HTML file. `load` gives the code of a library; it is asked only for those needed. */
export async function toHtml(doc: ExportDoc, load: (library: Library) => Promise<string>): Promise<string> {
  const { body, needs } = renderNotebook(doc);
  const libraries = new Map(await Promise.all(needs.map(async (library) => [library, await load(library)] as const)));
  return htmlPage(doc.name, body, libraries);
}
