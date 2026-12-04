/**
 * A widget model's line to the kernel, in the shape the Jupyter widget library expects of a comm.
 * The messages do not travel on a kernel connection of the page's own: they go through the notebook's
 * socket and the server, which holds the models (server: kernel/widgets.py).
 */

import type { ICallbacks, IClassicComm } from "@jupyter-widgets/base";
import type { WidgetData } from "../protocol/types";
import { encodeBase64 } from "./base64";

export const WIDGET_TARGET = "jupyter.widget";

/** Where the messages of the comms go. */
export interface CommRoute {
  /** Sends a message and returns its id. `callbacks` hear when the kernel has handled it. */
  send(comm: string, data: WidgetData, buffers: string[], callbacks: ICallbacks | undefined): string;
}

function isWidgetData(data: unknown): data is WidgetData {
  if (typeof data !== "object" || data === null || !("method" in data)) return false;
  return data.method === "update" || data.method === "custom";
}

export class Comm implements IClassicComm {
  readonly target_name = WIDGET_TARGET;
  private onMessage: ((message: unknown) => void) | null = null;
  private onClose: ((message: unknown) => void) | null = null;

  constructor(
    readonly comm_id: string,
    private readonly route: CommRoute,
  ) {}

  // ---- what the model calls ----
  send(data: unknown, callbacks?: ICallbacks, _metadata?: unknown, buffers?: ArrayBuffer[] | ArrayBufferView[]): string {
    if (!isWidgetData(data)) throw new Error("Quire sends a widget's new values and its events, and nothing else.");
    return this.route.send(this.comm_id, data, (buffers ?? []).map(encodeBase64), callbacks);
  }

  open(): string {
    throw new Error("A widget model is made by the kernel, not by the page.");
  }

  close(): string {
    throw new Error("A widget model is closed by the kernel, not by the page.");
  }

  on_msg(callback: (message: unknown) => void): void {
    this.onMessage = callback;
  }

  on_close(callback: (message: unknown) => void): void {
    this.onClose = callback;
  }

  // ---- what the server says ----
  /** A message for the model. `echoes`: the id of the page's message that this one answers. */
  receive(data: unknown, buffers: DataView[], echoes: string | null = null): void {
    this.onMessage?.({
      content: { comm_id: this.comm_id, data },
      buffers,
      parent_header: echoes === null ? {} : { msg_id: echoes },
    });
  }

  /** The kernel closed the model. */
  closed(): void {
    this.onClose?.({ content: { comm_id: this.comm_id, data: {} } });
  }
}
