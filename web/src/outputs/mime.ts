/** Picks what to show from a Jupyter mime bundle. */

import type { MimeBundle } from "../protocol/types";

export const PLOTLY = "application/vnd.plotly.v1+json";
/** A widget of the kernel (ipywidgets): the bundle names the widget's model. */
export const WIDGET_VIEW = "application/vnd.jupyter.widget-view+json";

/** Richest first, as in JupyterLab. Types that need raw JavaScript are not shown. */
export const MIME_ORDER = [
  WIDGET_VIEW, // before the text that ipywidgets also sends: that one only names the widget's class
  PLOTLY, // before the HTML that plotly also sends: that one needs a notebook's own script loader
  "text/html",
  "text/markdown",
  "image/svg+xml",
  "text/latex",
  "image/png",
  "image/jpeg",
  "application/json",
  "text/plain",
] as const;
export type Mime = (typeof MIME_ORDER)[number];

export function pickMime(data: MimeBundle): Mime | null {
  return MIME_ORDER.find((mime) => data[mime] !== undefined) ?? null;
}

/** nbformat allows a text value to be one string or a list of lines. Anything else is malformed: null. */
export function asText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.every((line) => typeof line === "string")) return value.join("");
  return null;
}

export type HtmlPlan = "inline" | "frame";

/**
 * Inline HTML is sanitised and styled by the page. HTML that carries scripts, or its own style sheet,
 * goes into a sandboxed frame instead. Plain pandas tables ship a small `<style scoped>` block that
 * the page's table style replaces, so they stay inline.
 */
export function planHtml(html: string): HtmlPlan {
  if (/<script|<iframe|<object|<embed|<link/i.test(html)) return "frame";
  if (/<style/i.test(html) && !/class="dataframe"/.test(html)) return "frame";
  return "inline";
}
