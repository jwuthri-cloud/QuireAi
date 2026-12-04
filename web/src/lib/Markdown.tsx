/** Markdown as the app renders it everywhere: GFM, maths (KaTeX), mermaid diagrams, links in a new tab,
 * no raw HTML. */

import { type ComponentProps, type ComponentType, type ReactNode, isValidElement, memo, useMemo } from "react";
import ReactMarkdown, { type Options, defaultUrlTransform } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { MermaidDiagram } from "./MermaidDiagram";

const REMARK = [remarkGfm, remarkMath];
const REHYPE = [rehypeKatex];
/** MathML: the browser draws it without KaTeX's fonts and style sheet. */
const REHYPE_MATHML: Options["rehypePlugins"] = [[rehypeKatex, { output: "mathml" }]];

function ExternalLink({ node: _node, ...props }: ComponentProps<"a"> & { node?: unknown }) {
  return <a {...props} target="_blank" rel="noopener noreferrer" />;
}

type Diagram = ComponentType<{ code: string }>;

/** A fenced block: ```mermaid becomes a diagram, every other block stays code. */
function codeBlock(Diagram: Diagram) {
  return function CodeBlock({ node: _node, children, ...props }: ComponentProps<"pre"> & { node?: unknown }) {
    if (isValidElement<{ className?: string; children?: ReactNode }>(children)) {
      const { className, children: code } = children.props;
      if (className?.split(" ").includes("language-mermaid") && typeof code === "string") {
        return <Diagram code={code.trimEnd()} />;
      }
    }
    return <pre {...props}>{children}</pre>;
  };
}

const COMPONENTS = { a: ExternalLink, pre: codeBlock(MermaidDiagram) };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** `attachment:name.png` -> a data URI built from the cell's nbformat attachments. */
function attachmentUrl(url: string, attachments: Record<string, unknown>): string {
  const bundle = attachments[url.slice("attachment:".length)];
  if (!isRecord(bundle)) return "";
  const [mime, data] = Object.entries(bundle)[0] ?? [];
  return mime !== undefined && typeof data === "string" ? `data:${mime};base64,${data}` : "";
}

interface MarkdownProps {
  text: string;
  /** nbformat cell attachments, for images written as `attachment:name`. */
  attachments?: Record<string, unknown> | null;
  /** Set by the exported file (export/html.tsx): it draws the mermaid blocks, and maths is MathML. */
  exportDiagram?: Diagram;
}

export const Markdown = memo(function Markdown({ text, attachments, exportDiagram }: MarkdownProps) {
  const components = useMemo(
    () => (exportDiagram === undefined ? COMPONENTS : { a: ExternalLink, pre: codeBlock(exportDiagram) }),
    [exportDiagram],
  );
  const urlTransform = (url: string) =>
    attachments != null && url.startsWith("attachment:") ? attachmentUrl(url, attachments) : defaultUrlTransform(url);
  return (
    <ReactMarkdown
      remarkPlugins={REMARK}
      rehypePlugins={exportDiagram === undefined ? REHYPE : REHYPE_MATHML}
      components={components}
      urlTransform={urlTransform}
    >
      {text}
    </ReactMarkdown>
  );
});
