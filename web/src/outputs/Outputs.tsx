/** The outputs of a code cell, flush under the code. */

import { Component, type ReactNode, memo } from "react";
import { Markdown } from "../lib/Markdown";
import type { DisplayOutput, ErrorOutput, Output } from "../protocol/types";
import { WidgetOutput } from "../widgets/WidgetOutput";
import { TextBlock } from "./AnsiText";
import { HtmlOutput } from "./HtmlOutput";
import { PlotlyOutput, isFigure } from "./PlotlyOutput";
import { PLOTLY, WIDGET_VIEW, asText, pickMime } from "./mime";

/** A notebook from disk can hold anything: an output whose viewer fails shows a notice, the page lives on. */
class OutputBoundary extends Component<{ children: ReactNode }, { error: string | null }> {
  override state = { error: null as string | null };

  static getDerivedStateFromError(error: unknown): { error: string } {
    return { error: error instanceof Error ? error.message : String(error) };
  }

  override render(): ReactNode {
    if (this.state.error === null) return this.props.children;
    return <pre className="out-stream out-note">This output could not be shown: {this.state.error}</pre>;
  }
}

export function sizeOf(output: DisplayOutput, mime: string): { width?: number; height?: number } {
  const meta = output.metadata?.[mime];
  if (typeof meta !== "object" || meta === null) return {};
  const { width, height } = meta as { width?: unknown; height?: unknown };
  return {
    ...(typeof width === "number" ? { width } : {}),
    ...(typeof height === "number" ? { height } : {}),
  };
}

/** KaTeX renders maths inside `$…$`; a bare LaTeX environment gets display delimiters. */
export function latexAsMarkdown(latex: string): string {
  return latex.trimStart().startsWith("$") ? latex : `$$\n${latex}\n$$`;
}

function Note({ children }: { children: ReactNode }) {
  return <pre className="out-stream out-note">{children}</pre>;
}

function Display({ output }: { output: DisplayOutput }) {
  const mime = pickMime(output.data);
  if (mime === null) return <Note>No viewer for this output ({Object.keys(output.data).join(", ") || "empty"}).</Note>;
  const value = output.data[mime];
  if (mime === "application/json") return <TextBlock className="out-stream" text={JSON.stringify(value, null, 2)} />;
  if (mime === WIDGET_VIEW) return <WidgetOutput view={value} />;
  if (mime === PLOTLY) {
    return isFigure(value) ? <PlotlyOutput figure={value} /> : <Note>This output is malformed: not a Plotly figure.</Note>;
  }
  const text = asText(value);
  if (text === null) return <Note>This output is malformed: {mime} must be text.</Note>;
  switch (mime) {
    case "text/html":
      return <HtmlOutput html={text} />;
    case "text/markdown":
    case "text/latex":
      return (
        <div className="prose out-prose">
          <Markdown text={mime === "text/latex" ? latexAsMarkdown(text) : text} />
        </div>
      );
    case "image/svg+xml":
      return (
        <img className="out-image" alt="SVG output" src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`} />
      );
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
      return <TextBlock className="out-stream" text={text} />;
  }
}

function ErrorView({ output }: { output: ErrorOutput }) {
  if (output.traceback.length > 0) return <TextBlock className="out-error" text={output.traceback.join("\n")} />;
  return (
    <pre className="out-error">
      <span className="ename">{output.ename}</span>: {output.evalue}
    </pre>
  );
}

function OutputView({ output }: { output: Output }) {
  switch (output.output_type) {
    case "stream":
      return (
        <TextBlock className={output.name === "stderr" ? "out-stream out-stderr" : "out-stream"} text={output.text} />
      );
    case "error":
      return <ErrorView output={output} />;
    case "display_data":
    case "execute_result":
      return <Display output={output} />;
  }
}

export const Outputs = memo(function Outputs({ outputs }: { outputs: Output[] }) {
  return outputs.map((output, index) => (
    <div className="out" key={index}>
      <OutputBoundary>
        <OutputView output={output} />
      </OutputBoundary>
    </div>
  ));
});
