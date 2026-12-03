/**
 * HTML produced by the kernel. A notebook from disk is untrusted, so:
 *  - plain markup is sanitised (no scripts, no style sheets, no form controls) and styled by the page;
 *  - markup that needs scripts or its own style sheet runs in a frame with `sandbox="allow-scripts"`
 *    and no `allow-same-origin`: it cannot read the page, its cookies, or call the API as the user.
 */

import DOMPurify from "dompurify";
import { useEffect, useMemo, useRef, useState } from "react";
import { type Theme, useTheme } from "../lib/theme";
import { planHtml } from "./mime";

const FORBIDDEN_TAGS = ["style", "form", "input", "button", "textarea", "select", "dialog"];
const MAX_FRAME_HEIGHT = 1200;

let hooked = false;

function sanitize(html: string): string {
  if (!hooked) {
    // Links in kernel output open in a new tab and get no handle on this page.
    DOMPurify.addHook("afterSanitizeAttributes", (node) => {
      if (node instanceof HTMLAnchorElement) {
        node.target = "_blank";
        node.rel = "noopener noreferrer";
      }
    });
    hooked = true;
  }
  return DOMPurify.sanitize(html, { FORBID_TAGS: FORBIDDEN_TAGS });
}

function InlineHtml({ html }: { html: string }) {
  const clean = useMemo(() => sanitize(html), [html]);
  return <div className="out-html" dangerouslySetInnerHTML={{ __html: clean }} />;
}

function frameDocument(html: string, theme: Theme): string {
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  html { color-scheme: ${theme}; }
  body { margin: 0; font: 13px/1.5 ${token("--font-ui")}; color: ${token("--ink-1")}; background: transparent; }
  table { border-collapse: collapse; font-size: 12.5px; }
  th, td { padding: 5px 14px 5px 0; text-align: right; }
  thead th { border-bottom: 1px solid ${token("--line-2")}; }
</style>
</head>
<body>
${html}
<script>
  const report = () => parent.postMessage({ quireFrameHeight: document.documentElement.scrollHeight }, "*");
  new ResizeObserver(report).observe(document.documentElement);
  report();
</script>
</body>
</html>`;
}

function reportedHeight(data: unknown): number | null {
  if (typeof data !== "object" || data === null || !("quireFrameHeight" in data)) return null;
  return typeof data.quireFrameHeight === "number" ? data.quireFrameHeight : null;
}

function FramedHtml({ html }: { html: string }) {
  const theme = useTheme();
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(120);
  const document_ = useMemo(() => frameDocument(html, theme), [html, theme]);

  useEffect(() => {
    const onMessage = (event: MessageEvent<unknown>) => {
      if (event.source !== frame.current?.contentWindow) return;
      const reported = reportedHeight(event.data);
      if (reported !== null) setHeight(Math.min(reported, MAX_FRAME_HEIGHT));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  return (
    <iframe
      ref={frame}
      className="out-frame"
      title="Notebook output"
      sandbox="allow-scripts"
      srcDoc={document_}
      style={{ height }}
    />
  );
}

export function HtmlOutput({ html }: { html: string }) {
  return planHtml(html) === "frame" ? <FramedHtml html={html} /> : <InlineHtml html={html} />;
}
