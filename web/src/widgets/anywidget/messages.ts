/**
 * What the page and the frame of an anywidget say to each other (`postMessage`). The frame runs code
 * from the kernel, so the page reads each of its messages as untrusted: `readFrameMessage`.
 *
 * Binary values (ArrayBuffer, DataView, typed arrays) need no encoding here: `postMessage` copies them
 * as they are, in the state and in the buffers of a custom message.
 */

import { WidgetModel } from "@jupyter-widgets/base";
import type { Scheme } from "../../lib/theme";

/** Some keys of a model's state, with its binary values in their places. */
export type FrameState = Record<string, unknown>;
export type Binary = ArrayBuffer | ArrayBufferView;

/** From the page to the frame. */
export type ToFrame =
  /** The state of a model the frame uses: the one it draws, or one it asked for. */
  | { t: "model"; id: string; state: FrameState }
  /** A model the frame asked for cannot be had. */
  | { t: "missing"; id: string; error: string }
  | { t: "change"; id: string; state: FrameState }
  | { t: "custom"; id: string; content: unknown; buffers: DataView[] }
  /** Draw this model's view into the frame. */
  | { t: "render"; id: string }
  /** The page's theme: its style sheet in the frame's terms, and whether it is dark. */
  | { t: "theme"; css: string; scheme: Scheme };

/** From the frame to the page. */
export type FromFrame =
  /** The frame's runtime is running and waits for its model. */
  | { t: "ready" }
  /** The frame asks for another model of the kernel (`widget_manager.get_model`). */
  | { t: "need"; id: string }
  | { t: "set"; id: string; state: FrameState }
  | { t: "save"; id: string }
  | { t: "send"; id: string; content: unknown; buffers: Binary[] }
  | { t: "height"; value: number }
  /** The widget is drawn (null), or the line that says why it could not be. */
  | { t: "status"; error: string | null };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isBinary(value: unknown): value is Binary {
  return value instanceof ArrayBuffer || ArrayBuffer.isView(value);
}

/** A message from a widget's frame, or null when it is not one. */
export function readFrameMessage(data: unknown): FromFrame | null {
  if (!isRecord(data)) return null;
  const { t, id } = data;
  if (t === "ready") return { t };
  if (t === "height") return typeof data.value === "number" && Number.isFinite(data.value) ? { t, value: data.value } : null;
  if (t === "status") {
    const { error } = data;
    return error === null || typeof error === "string" ? { t, error } : null;
  }
  if (typeof id !== "string") return null;
  switch (t) {
    case "need":
    case "save":
      return { t, id };
    case "set":
      return isRecord(data.state) ? { t, id, state: data.state } : null;
    case "send": {
      const { buffers } = data;
      return Array.isArray(buffers) && buffers.every(isBinary) ? { t, id, content: data.content, buffers } : null;
    }
    default:
      return null;
  }
}

/**
 * A value of a page model as the frame gets it. A model that the value names (a layout, the children
 * of a box) becomes its reference, as in the kernel's state; binary values stay what they are.
 */
export function frameValue(value: unknown): unknown {
  if (value instanceof WidgetModel) return `IPY_MODEL_${value.model_id}`;
  if (isBinary(value) || typeof value !== "object" || value === null) return value;
  if (Array.isArray(value)) return value.map(frameValue);
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, frameValue(item)]));
}

export function frameState(state: Record<string, unknown>): FrameState {
  return Object.fromEntries(Object.entries(state).map(([key, value]) => [key, frameValue(value)]));
}
