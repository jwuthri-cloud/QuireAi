/** A Plotly figure (`application/vnd.plotly.v1+json`, what `fig.show()` emits), drawn by plotly.js in a
 * sandboxed frame. The library is loaded only when a notebook shows such a figure. */

import plotlyUrl from "plotly.js-dist-min/plotly.min.js?url";
import { useMemo, useRef } from "react";
import { SandboxFrame, scriptJson, useInlineLibrary, useSeen } from "../lib/SandboxFrame";

const DEFAULT_HEIGHT = 450; // plotly's own default

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A figure is an object with a list of traces in `data`; `layout` and `config` are optional. */
export function isFigure(value: unknown): value is { data: unknown[]; layout?: unknown; config?: unknown } {
  return isRecord(value) && Array.isArray(value.data);
}

/** The frame body that draws a figure. `script` is the tag that holds plotly.js. */
export function plotlyBody(figure: { data: unknown[]; layout?: unknown; config?: unknown }, script: string): string {
  const layout = isRecord(figure.layout) ? figure.layout : {};
  const height = typeof layout.height === "number" ? layout.height : DEFAULT_HEIGHT;
  return `<div id="plot" style="height: ${height}px"></div>
${script}
<script>
  const figure = ${scriptJson({ data: figure.data, layout, config: isRecord(figure.config) ? figure.config : {} })};
  Plotly.newPlot("plot", figure.data, figure.layout, { responsive: true, displaylogo: false, ...figure.config });
</script>`;
}

export function PlotlyOutput({ figure }: { figure: { data: unknown[]; layout?: unknown; config?: unknown } }) {
  const place = useRef<HTMLDivElement>(null);
  const seen = useSeen(place);
  const { script, error } = useInlineLibrary(plotlyUrl);
  const html = useMemo(() => (script === null ? null : plotlyBody(figure, script)), [figure, script]);
  if (error !== null) return <pre className="out-stream out-note">Plotly could not be loaded: {error}</pre>;
  if (html === null || !seen) {
    return (
      <div ref={place} className="out-stream out-note">
        Plotly figure…
      </div>
    );
  }
  return <SandboxFrame html={html} title="Plotly figure" />;
}
