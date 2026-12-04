/**
 * Markup that needs scripts runs here: a frame with `sandbox="allow-scripts"` and no `allow-same-origin`.
 * A notebook from disk is untrusted, and so is what it makes a library draw. In this frame it cannot read
 * the page, its cookies, or call the API as the user. The frame reports its height; the page follows it.
 */

import { type RefObject, useEffect, useMemo, useRef, useState } from "react";
import { type Scheme, useTheme } from "./theme";

export const MAX_FRAME_HEIGHT = 1200;

/** The base style of a frame's document: the scheme, and the page's font and text colour. */
export function frameBaseStyle(scheme: Scheme): string {
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  return `html { color-scheme: ${scheme}; }
  body { margin: 0; font: 13px/1.5 ${token("--font-ui")}; color: ${token("--ink-1")}; background: transparent; }`;
}

/** The whole document of a frame. `token` gives the value of a design token (`--ink-1`) in the theme. */
export function frameDocument(html: string, scheme: Scheme, token: (name: string) => string): string {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
  ${frameBaseStyle(scheme)}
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

interface SandboxFrameProps {
  /** The body of the frame's document. */
  html: string;
  title: string;
}

export function SandboxFrame({ html, title }: SandboxFrameProps) {
  const theme = useTheme();
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(120);
  // The frame takes its text colour from the page's tokens, so it is rebuilt for every theme, not only
  // when dark turns to light.
  const document_ = useMemo(() => {
    const css = getComputedStyle(document.documentElement);
    return frameDocument(html, theme.scheme, (name) => css.getPropertyValue(name).trim());
  }, [html, theme]);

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
    <iframe ref={frame} className="out-frame" title={title} sandbox="allow-scripts" srcDoc={document_} style={{ height }} />
  );
}

const libraries = new Map<string, Promise<string>>();

/** A library as an inline script tag. The code must not hold a script tag itself: it would end this one. */
export function inlineScript(code: string): string {
  if (/<\/?script/i.test(code)) throw new Error("this library cannot be put in an inline script");
  return `<script>${code}</script>`;
}

/** The code of a library file this app serves, fetched once. A failed fetch is tried again next time. */
export function loadLibrary(assetUrl: string): Promise<string> {
  let text = libraries.get(assetUrl);
  if (text === undefined) {
    text = fetch(assetUrl).then((response) => {
      if (!response.ok) throw new Error(`the server answered ${response.status}`);
      return response.text();
    });
    text.catch(() => libraries.delete(assetUrl));
    libraries.set(assetUrl, text);
  }
  return text;
}

/**
 * A library file this app serves, as an inline script tag for a frame. Null while it loads.
 * The frame cannot load the file itself: it has no origin, and browsers refuse such a frame's requests to
 * a server on this computer. So the page fetches the file, once, and every frame gets the code inline.
 */
export function useInlineLibrary(assetUrl: string): { script: string | null; error: string | null } {
  const [state, setState] = useState<{ script: string | null; error: string | null }>({ script: null, error: null });
  useEffect(() => {
    let live = true;
    loadLibrary(assetUrl).then(
      (code) => live && setState({ script: inlineScript(code), error: null }),
      (error: unknown) => {
        if (live) setState({ script: null, error: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      live = false;
    };
  }, [assetUrl]);
  return state;
}

/** True once the element has come near the visible part of the page: a frame is only made for what is read. */
export function useSeen(element: RefObject<Element | null>): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const target = element.current;
    if (seen || target === null) return;
    const observer = new IntersectionObserver((entries) => entries.some((entry) => entry.isIntersecting) && setSeen(true), {
      rootMargin: "600px",
    });
    observer.observe(target);
    return () => observer.disconnect();
  }, [element, seen]);
  return seen;
}

/** JSON that can sit inside a script tag: no `<`, so nothing in it can close the tag. */
export function scriptJson(value: unknown): string {
  return JSON.stringify(value).replace(/</g, "\\u003c");
}
