/**
 * The document of an anywidget's frame: the runtime (runtime.ts) and what connects it to the frame's
 * page. The frame is sandboxed (`allow-scripts`, no `allow-same-origin`): the widget's code cannot read
 * the page, its cookies, or call the API as the user. It reaches the kernel only through its model.
 */

import { inlineScript } from "../../lib/SandboxFrame";
import { type RuntimeEnv, anywidgetRuntime } from "./runtime";

/**
 * Runs in the frame. Like the runtime it gets as `runtime`, it is put there as source text, so it uses
 * nothing from outside its own body.
 */
function connect(runtime: typeof anywidgetRuntime): void {
  const post: RuntimeEnv["post"] = (message) => parent.postMessage(message, "*");
  const isUrl = (text: string) => /^https?:\/\//.test(text);
  const theme = document.getElementById("quire-theme")!;
  const styles = new Map<string, HTMLElement>();
  const runner = runtime({
    post,
    root: document.getElementById("widget")!,
    async load(esm) {
      if (isUrl(esm)) return import(/* @vite-ignore */ esm);
      // Module text is imported from a blob: the frame has no origin, but a blob of its own it can import.
      const url = URL.createObjectURL(new Blob([esm], { type: "text/javascript" }));
      try {
        return await import(/* @vite-ignore */ url);
      } finally {
        URL.revokeObjectURL(url);
      }
    },
    style(key, css) {
      const old = styles.get(key);
      styles.delete(key);
      if (css.trim() === "") {
        old?.remove();
        return;
      }
      const sheet = isUrl(css)
        ? Object.assign(document.createElement("link"), { rel: "stylesheet", href: css })
        : Object.assign(document.createElement("style"), { textContent: css });
      if (old === undefined) document.head.append(sheet);
      else old.replaceWith(sheet); // in its place: the order of the sheets stays the same
      styles.set(key, sheet);
    },
    theme(css, scheme) {
      theme.textContent = css;
      // Widgets made for JupyterLab read this to know a light theme from a dark one.
      document.body.dataset.jpThemeLight = String(scheme === "light");
    },
  });
  addEventListener("message", (event) => {
    if (event.source === parent) runner.receive(event.data);
  });
  const report = () => post({ t: "height", value: Math.ceil(document.body.getBoundingClientRect().height) });
  new ResizeObserver(report).observe(document.body);
  post({ t: "ready" });
}

let made: string | null = null;

/** The frame's document. It is the same for every widget: the page sends the rest as messages. */
export function widgetDocument(): string {
  made ??= `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style id="quire-theme"></style>
</head>
<body>
<div id="widget"></div>
${inlineScript(`(${connect.toString()})(${anywidgetRuntime.toString()});`)}
</body>
</html>`;
  return made;
}
