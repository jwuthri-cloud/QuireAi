/** A ```mermaid block in markdown, drawn by mermaid in a sandboxed frame. The library is loaded only when
 * a text shows such a block. While the text still changes (Claude is writing it) the source is shown, and
 * a button switches between the diagram and its source. */

import mermaidUrl from "mermaid/dist/mermaid.min.js?url";
import { useEffect, useMemo, useState } from "react";
import { SandboxFrame, scriptJson, useInlineLibrary } from "./SandboxFrame";
import { type Scheme, useTheme } from "./theme";

const SETTLE_MS = 400; // draw once the source has stopped changing for this long

function escapeHtml(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** The frame body that draws a diagram, or shows the source and the reason when mermaid cannot read it. */
export function mermaidBody(code: string, script: string, scheme: Scheme): string {
  const options = { startOnLoad: false, securityLevel: "strict", theme: scheme === "dark" ? "dark" : "default" };
  return `<style>
  .mermaid { margin: 0; font: inherit; white-space: pre-wrap; }
  .mermaid svg { max-width: 100%; height: auto; }
  #why { margin: 6px 0 0; opacity: 0.7; white-space: pre-wrap; font: 12px/1.45 ui-monospace, monospace; }
</style>
<pre class="mermaid">${escapeHtml(code)}</pre>
<p id="why" hidden></p>
${script}
<script>
  const block = document.querySelector(".mermaid");
  const source = block.textContent;
  mermaid.initialize(${scriptJson(options)});
  mermaid.run({ nodes: [block] }).catch((error) => {
    block.textContent = source;
    const why = document.getElementById("why");
    why.textContent = "Mermaid could not draw this: " + (error && error.message ? error.message : String(error));
    why.hidden = false;
  });
</script>`;
}

function Source({ code, note }: { code: string; note?: string }) {
  return (
    <pre className="mermaid-src">
      <code>{code}</code>
      {note !== undefined && <span className="out-note">{`\n${note}`}</span>}
    </pre>
  );
}

function DrawnDiagram({ code }: { code: string }) {
  const { scheme } = useTheme();
  const { script, error } = useInlineLibrary(mermaidUrl);
  const html = useMemo(() => (script === null ? null : mermaidBody(code, script, scheme)), [code, script, scheme]);
  if (error !== null) return <Source code={code} note={`Mermaid could not be loaded: ${error}`} />;
  if (html === null) return <Source code={code} />;
  return <SandboxFrame html={html} title="Mermaid diagram" />;
}

export function MermaidDiagram({ code }: { code: string }) {
  const [settled, setSettled] = useState<string | null>(null);
  const [asSource, setAsSource] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(code), SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [code]);
  return (
    <div className="mermaid-block">
      {/* The frame takes every click on the diagram, so the way to its source is a button of the page. */}
      <button
        className="mermaid-toggle"
        onClick={() => setAsSource(!asSource)}
        onDoubleClick={(event) => event.stopPropagation()}
      >
        {asSource ? "Diagram" : "Source"}
      </button>
      {settled === code && !asSource ? <DrawnDiagram code={code} /> : <Source code={code} />}
    </div>
  );
}
