/** Markdown as the app renders it everywhere: GFM, maths (KaTeX), links in a new tab, no raw HTML. */

import { type ComponentProps, memo } from "react";
import ReactMarkdown, { defaultUrlTransform } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

const REMARK = [remarkGfm, remarkMath];
const REHYPE = [rehypeKatex];

function ExternalLink({ node: _node, ...props }: ComponentProps<"a"> & { node?: unknown }) {
  return <a {...props} target="_blank" rel="noopener noreferrer" />;
}

const COMPONENTS = { a: ExternalLink };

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
}

export const Markdown = memo(function Markdown({ text, attachments }: MarkdownProps) {
  const urlTransform = (url: string) =>
    attachments != null && url.startsWith("attachment:") ? attachmentUrl(url, attachments) : defaultUrlTransform(url);
  return (
    <ReactMarkdown remarkPlugins={REMARK} rehypePlugins={REHYPE} components={COMPONENTS} urlTransform={urlTransform}>
      {text}
    </ReactMarkdown>
  );
});
