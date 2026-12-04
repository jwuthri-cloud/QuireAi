/**
 * HTML produced by the kernel. A notebook from disk is untrusted, so:
 *  - plain markup is sanitised (no scripts, no style sheets, no form controls) and styled by the page;
 *  - markup that needs scripts or its own style sheet runs in a sandboxed frame (lib/SandboxFrame).
 */

import DOMPurify from "dompurify";
import { useMemo } from "react";
import { SandboxFrame } from "../lib/SandboxFrame";
import { planHtml } from "./mime";

const FORBIDDEN_TAGS = ["style", "form", "input", "button", "textarea", "select", "dialog"];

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

export function HtmlOutput({ html }: { html: string }) {
  return planHtml(html) === "frame" ? <SandboxFrame html={html} title="Notebook output" /> : <InlineHtml html={html} />;
}
