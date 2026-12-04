/**
 * The page's end of the kernel's widget models (ipywidgets).
 *
 * The server holds the models and sends their news here. What draws them (the widget manager and the
 * Jupyter widget libraries) is large, so it is fetched the first time a model arrives. Until it is
 * there, the link keeps each model's latest state; after that the manager gets the news as it comes.
 */

import type { ClientMessage, ServerMessage, WidgetData, WidgetNews, WidgetState, WidgetValues } from "../protocol/types";
import type { WidgetManager } from "./manager";

export const SESSION_OVER = "This widget's kernel session is over. Run the cell again.";
/** The size limit of one widget message, as on the server (kernel/widgets.py). */
export const MAX_MESSAGE_BYTES = 5 * 1024 * 1024;

export function isWidgetNews(message: ServerMessage): message is WidgetNews {
  return message.t.startsWith("widget.");
}

/** A model's state with some keys changed. The binary values of a changed key go with its old value. */
export function withChange(model: WidgetState, change: WidgetValues): WidgetState {
  const kept = model.buffer_paths.flatMap((path, index) => (String(path[0]) in change.state ? [] : [index]));
  return {
    id: model.id,
    state: { ...model.state, ...change.state },
    buffer_paths: [...kept.map((index) => model.buffer_paths[index]!), ...change.buffer_paths],
    buffers: [...kept.map((index) => model.buffers[index]!), ...change.buffers],
  };
}

/** What the link needs from the notebook client. */
export interface Page {
  /** Sends a message to the server. False: there is no connection now, and the user was told. */
  post(message: ClientMessage): boolean;
  notify(text: string): void;
}

type Loader = () => Promise<{ WidgetManager: new (link: WidgetLink) => WidgetManager }>;

export class WidgetLink {
  /** The ids of the live models. */
  private readonly live = new Set<string>();
  /** The ids of the models the kernel closed itself, such as a finished progress bar that is not kept. */
  private readonly closed = new Set<string>();
  /** Each model's latest state, while there is no manager. */
  private readonly held = new Map<string, WidgetState>();
  private made: WidgetManager | null = null;
  private loading: Promise<WidgetManager> | null = null;
  /** How many snapshots arrived. Each one makes the models anew: the views of the models before it are gone. */
  private snapshots = 0;
  private readonly listeners = new Set<() => void>();

  constructor(
    private readonly page: Page,
    private readonly load: Loader = () => import("./widgetLibrary"),
  ) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private publish(): void {
    for (const listener of this.listeners) listener();
  }

  /**
   * What an output that shows this model has to draw. A number: the kernel has the model, and the number
   * changes when the model is made anew. "closed": the kernel closed the model, its place stays empty.
   * Null: the kernel knows no such model.
   */
  standing(id: string): number | "closed" | null {
    if (this.live.has(id)) return this.snapshots;
    return this.closed.has(id) ? "closed" : null;
  }

  // ---- from the server ----
  /** A snapshot arrived: these are all the models of the kernel now, and the ids of those it closed. */
  reset(models: WidgetState[], closed: readonly string[] = []): void {
    this.snapshots += 1;
    this.live.clear();
    for (const model of models) this.live.add(model.id);
    this.closed.clear();
    for (const id of closed) this.closed.add(id);
    if (this.made !== null) {
      this.made.reset(models);
    } else {
      this.held.clear();
      for (const model of models) this.held.set(model.id, model);
      if (models.length > 0) this.preload();
    }
    this.publish();
  }

  receive(news: WidgetNews): void {
    if (this.made !== null) this.made.handle(news);
    else this.hold(news);
    if (news.t === "widget.open") {
      this.live.add(news.model.id);
      this.preload();
    } else if (news.t === "widget.close") {
      this.live.delete(news.comm);
      this.closed.add(news.comm);
    } else if (news.t === "widget.clear") {
      this.live.clear();
      this.closed.clear();
    } else {
      return; // the set of live models is as it was
    }
    this.publish();
  }

  private hold(news: WidgetNews): void {
    switch (news.t) {
      case "widget.open":
        this.held.set(news.model.id, news.model);
        break;
      case "widget.update": {
        const model = this.held.get(news.comm);
        if (model !== undefined) this.held.set(news.comm, withChange(model, news));
        break;
      }
      case "widget.close":
        this.held.delete(news.comm);
        break;
      case "widget.clear":
        this.held.clear();
        break;
      case "widget.custom":
      case "widget.idle":
        break; // for a view, or for a message a widget sent: there is neither before the manager
    }
  }

  // ---- the manager ----
  /** The widget manager, fetched on first use. It starts from the models held here. */
  manager(): Promise<WidgetManager> {
    if (this.loading === null) {
      const loading = this.load().then((library) => {
        const manager = new library.WidgetManager(this);
        manager.reset([...this.held.values()]);
        this.held.clear();
        this.made = manager;
        return manager;
      });
      loading.catch(() => {
        if (this.loading === loading) this.loading = null; // the next widget tries again
      });
      this.loading = loading;
    }
    return this.loading;
  }

  /** Fetches the manager ahead of the first widget on the page: the kernel has models now. */
  private preload(): void {
    // A failure is shown by the widget that asks for the manager itself (WidgetOutput).
    this.manager().catch(() => {});
  }

  // ---- to the kernel ----
  /**
   * Sends a widget's message to its model in the kernel and returns the message's id. `buffers` are in
   * base64. Throws when the message cannot be sent; the user is told why.
   */
  send(comm: string, data: WidgetData, buffers: string[]): string {
    const size = JSON.stringify(data).length + buffers.reduce((sum, buffer) => sum + buffer.length * 0.75, 0);
    if (size > MAX_MESSAGE_BYTES) {
      const megabytes = (size / (1024 * 1024)).toFixed(1);
      const limit = MAX_MESSAGE_BYTES / (1024 * 1024);
      const text = `What the widget sent is ${megabytes} MB, over the limit of ${limit} MB: it was dropped.`;
      this.page.notify(text);
      throw new Error(text);
    }
    const id = crypto.randomUUID();
    if (!this.page.post({ t: "widget.msg", id, comm, data, buffers })) throw new Error("not connected to the server");
    return id;
  }
}
