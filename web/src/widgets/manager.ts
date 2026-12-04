/**
 * Quire's widget manager: makes the kernel's widget models on the page and draws their views.
 *
 * The Jupyter widget library (`@jupyter-widgets/base`) leaves this part to each front end. Here the
 * models are made from the states the server holds, each with a comm that talks through the notebook's
 * socket, and a view is attached where an output shows a widget. Fetched with the widget libraries, the
 * first time the kernel has a widget (widgets/link.ts).
 */

import {
  type BufferJSON,
  DOMWidgetView,
  type Dict,
  type ICallbacks,
  type IModelOptions,
  type IWidgetManager,
  JupyterLuminoWidget,
  type WidgetModel,
  type WidgetView,
  put_buffers,
  uuid,
} from "@jupyter-widgets/base";
import { sanitizeHtml } from "../outputs/HtmlOutput";
import type { WidgetData, WidgetNews, WidgetState, WidgetValues } from "../protocol/types";
import { decodeBase64 } from "./base64";
import { Comm, type CommRoute } from "./comm";
import type { WidgetLink } from "./link";
import { PlaceholderModel, PlaceholderView } from "./placeholder";
import { WidgetProblem, widgetClass } from "./registry";

const MATH_DELIMITERS = [
  { left: "$$", right: "$$", display: true },
  { left: "\\[", right: "\\]", display: true },
  { left: "$", right: "$", display: false },
  { left: "\\(", right: "\\)", display: false },
];

type Status = NonNullable<NonNullable<ICallbacks["iopub"]>[string]>;
/** The kernel's "idle" status message, as far as the library reads it: it releases a model's next change. */
const IDLE = { content: { execution_state: "idle" } } as unknown as Parameters<Status>[0];

function buffersOf(message: { buffers: string[] }): DataView[] {
  return message.buffers.map((buffer) => new DataView(decodeBase64(buffer)));
}

/** The state of a model as the library takes it: the binary values back in their places. */
function withBuffers(values: WidgetValues): Dict<BufferJSON> {
  const state = values.state as Dict<BufferJSON>;
  put_buffers(state, values.buffer_paths, buffersOf(values));
  return state;
}

function lineFor(error: unknown): string {
  if (error instanceof WidgetProblem) return error.message;
  return `This widget could not be made: ${error instanceof Error ? error.message : String(error)}`;
}

/** Draws the maths in the text of an element (`$x^2$`). KaTeX is fetched when a text first has some. */
function typesetMath(element: HTMLElement): void {
  if (!/\$|\\\(|\\\[/.test(element.textContent)) return;
  void import("katex/contrib/auto-render").then((katex) =>
    katex.default(element, { delimiters: MATH_DELIMITERS, throwOnError: false }),
  );
}

export class WidgetManager implements IWidgetManager, CommRoute {
  /** The library looks here for what typesets the maths in a label or a description. It writes the
   * text of a label only when it finds one. */
  readonly _rendermime = { latexTypesetter: { typeset: typesetMath } };
  private readonly models = new Map<string, Promise<WidgetModel>>();
  private readonly comms = new Map<string, Comm>();
  /** By the id of a message a widget sent: who hears that the kernel has handled it. */
  private readonly waiting = new Map<string, Status>();

  /** `link`: the way to the kernel, and what the Output widget hands to the outputs it draws. */
  constructor(readonly link: WidgetLink) {}

  // ---- news from the server ----
  /** These are all the models of the kernel now: the ones made before are gone, with their views. */
  reset(models: WidgetState[]): void {
    this.clear();
    for (const model of models) this.open(model);
  }

  handle(news: WidgetNews): void {
    switch (news.t) {
      case "widget.open":
        this.open(news.model);
        break;
      case "widget.update": {
        // A change that a page made is an echo to the library: the model that sent it knows its own.
        const method = news.echo === null ? "update" : "echo_update";
        const data = { method, state: news.state, buffer_paths: news.buffer_paths };
        this.tell(news.comm, (comm) => comm.receive(data, buffersOf(news), news.echo));
        break;
      }
      case "widget.custom":
        this.tell(news.comm, (comm) => comm.receive({ method: "custom", content: news.content }, buffersOf(news)));
        break;
      case "widget.close":
        this.tell(news.comm, (comm) => comm.closed());
        this.models.delete(news.comm);
        this.comms.delete(news.comm);
        break;
      case "widget.clear":
        this.clear();
        break;
      case "widget.idle": {
        const heard = this.waiting.get(news.id);
        this.waiting.delete(news.id);
        heard?.(IDLE);
        break;
      }
    }
  }

  /** Passes news to a model's comm once the model is made. News for one model keeps its order. */
  private tell(id: string, news: (comm: Comm) => void): void {
    const comm = this.comms.get(id);
    if (comm !== undefined) void this.models.get(id)?.then(() => news(comm));
  }

  private open(wire: WidgetState): void {
    const comm = new Comm(wire.id, this);
    this.comms.set(wire.id, comm);
    const options = {
      model_name: String(wire.state._model_name),
      model_module: String(wire.state._model_module),
      model_module_version: String(wire.state._model_module_version),
      comm,
    };
    void this.model(options, () => withBuffers(wire));
  }

  private clear(): void {
    for (const model of this.models.values()) void model.then((made) => made.close(true));
    this.models.clear();
    this.comms.clear();
    this.waiting.clear();
  }

  // ---- to the kernel ----
  send(comm: string, data: WidgetData, buffers: string[], callbacks: ICallbacks | undefined): string {
    const id = this.link.send(comm, data, buffers);
    const status = callbacks?.iopub?.status;
    if (status !== undefined) this.waiting.set(id, status);
    return id;
  }

  // ---- what the library asks of a manager ----
  async get_model(id: string): Promise<WidgetModel> {
    const model = this.models.get(id);
    if (model === undefined) throw new Error(`the kernel has no widget model ${id}`);
    return model;
  }

  has_model(id: string): boolean {
    return this.models.has(id);
  }

  register_model(id: string, model: Promise<WidgetModel>): void {
    this.models.set(id, model);
  }

  /** The library's own way in: a state with its binary values in place. */
  new_model(options: IModelOptions, state: Dict<BufferJSON> = {}): Promise<WidgetModel> {
    return this.model(options, () => state);
  }

  /** `state` is read when the model is made: if that fails, the model is a placeholder, like any other
   * model that cannot be made. */
  private model(options: IModelOptions, state: () => Dict<BufferJSON>): Promise<WidgetModel> {
    const comm: Comm | undefined = options.comm;
    const id = options.model_id ?? comm?.comm_id;
    if (id === undefined) return Promise.reject(new Error("a widget model needs a comm or an id"));
    const model = this.make({ ...options, model_id: id }, state);
    this.register_model(id, model);
    return model;
  }

  new_widget(): Promise<WidgetModel> {
    return Promise.reject(new Error("A widget model is made by the kernel, not by the page."));
  }

  /** Never fails: a model that cannot be made is a placeholder with the reason. */
  private async make(options: IModelOptions & { model_id: string }, state: () => Dict<BufferJSON>): Promise<WidgetModel> {
    const settings = { widget_manager: this, model_id: options.model_id, comm: options.comm };
    // The models of a snapshot are registered one after the other, and a state names other models
    // (layout, style, children). Reading it waits until all of them are registered.
    await Promise.resolve();
    let model: WidgetModel;
    try {
      const Model = widgetClass("model", options.model_module, options.model_name, options.model_module_version);
      model = new Model(await Model._deserialize_state(state(), this), settings);
    } catch (error) {
      model = new PlaceholderModel({ problem: lineFor(error) }, settings);
    }
    model.name = options.model_name;
    model.module = options.model_module;
    return model;
  }

  create_view<View extends WidgetView = WidgetView>(model: WidgetModel, options: unknown = {}): Promise<View> {
    const id = uuid();
    // After the model's pending changes, as the library's own managers do: the view starts from them.
    const made = model.state_change.then(async () => {
      const view = await this.view(model, options);
      view.listenTo(model, "destroy", view.remove);
      view.once("remove", () => {
        if (model.views !== undefined) delete model.views[id];
      });
      return view;
    });
    model.state_change = made;
    if (model.views !== undefined) model.views[id] = made;
    return made as Promise<View>;
  }

  /** Never fails: a view that cannot be made is a placeholder with the reason. */
  private async view(model: WidgetModel, options: unknown): Promise<WidgetView> {
    if (model instanceof PlaceholderModel) return this.placeholder(model, options);
    let view: WidgetView | null = null;
    try {
      const library = String(model.get("_view_module"));
      const name: string | null = model.get("_view_name");
      const View = widgetClass("view", library, name, String(model.get("_view_module_version")));
      view = new View({ model, options });
      await view.render();
      return view;
    } catch (error) {
      view?.remove();
      const settings = { widget_manager: this, model_id: model.model_id };
      return this.placeholder(new PlaceholderModel({ problem: lineFor(error) }, settings), options);
    }
  }

  private placeholder(model: PlaceholderModel, options: unknown): WidgetView {
    const view = new PlaceholderView({ model, options });
    view.render();
    return view;
  }

  callbacks(): ICallbacks {
    return {};
  }

  resolveUrl(url: string): Promise<string> {
    return Promise.resolve(url);
  }

  /** For a description that asks for HTML (`description_allow_html`): inline markup only. */
  inline_sanitize(html: string): string {
    return sanitizeHtml(html, "inline");
  }

  // ---- on the page ----
  /** Draws a view of a model inside `host`. `dispose` takes it away again. */
  async display(modelId: string, host: HTMLElement): Promise<{ dispose(): void }> {
    const view = await this.create_view(await this.get_model(modelId));
    if (!(view instanceof DOMWidgetView)) {
      view.remove();
      throw new WidgetProblem("a widget of this kind has nothing to show");
    }
    if (host.isConnected) JupyterLuminoWidget.attach(view.luminoWidget, host);
    return { dispose: () => takeAway(view) }; // also when `host` left the page while the view was made
  }
}

/** Removes a view that `display` made. */
function takeAway(view: DOMWidgetView): void {
  const widget = view.luminoWidget;
  // Lumino detaches a widget only while its node is on the page, and fails otherwise. When the place of
  // a view left the page first and took the node with it, the widget is told here that it is detached.
  if (!widget.isDisposed && widget.isAttached && !widget.node.isConnected) {
    widget.processMessage(JupyterLuminoWidget.Msg.BeforeDetach);
    widget.processMessage(JupyterLuminoWidget.Msg.AfterDetach);
  }
  view.remove();
}
