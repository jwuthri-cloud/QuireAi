/**
 * Widgets made with anywidget (`anywidget.AnyWidget`). Their front-end code comes from the kernel, in
 * the model's `_esm`. It never runs in the page: each view is a sandboxed frame (frame.ts) where a
 * runtime gives the code anywidget's front-end contract, and this view passes the messages between the
 * frame and the page's model, which talks to the kernel as every model does.
 */

import { DOMWidgetModel, DOMWidgetView, type WidgetModel } from "@jupyter-widgets/base";
import { MAX_FRAME_HEIGHT, frameBaseStyle } from "../../lib/SandboxFrame";
import { currentTheme, onThemeChange } from "../../lib/theme";
import { widgetDocument } from "./frame";
import { type ToFrame, frameState, readFrameMessage } from "./messages";

export const ANYWIDGET_MODULE = "anywidget";
/** The release of anywidget whose front-end contract the runtime follows. Kernels send `~0.11.*`. */
export const ANYWIDGET_VERSION = "0.11.0";

/** Never 0: the browser stops drawing a frame of another origin that has no area, and the frame would
 * never report a new height. */
const MIN_HEIGHT = 1;

/** JupyterLab's theme variables, which widgets made for it read. Widgets.css sets them from Quire's tokens
 * where a widget is shown; the frame gets their values from there. */
const JUPYTER_VARIABLES = [
  "--jp-border-width",
  "--jp-border-color1",
  "--jp-border-color2",
  "--jp-ui-font-size1",
  "--jp-ui-font-color0",
  "--jp-ui-font-color1",
  "--jp-ui-font-color2",
  "--jp-content-font-color1",
  "--jp-layout-color0",
  "--jp-layout-color1",
  "--jp-layout-color2",
  "--jp-layout-color3",
  "--jp-brand-color0",
  "--jp-brand-color1",
  "--jp-brand-color2",
  "--jp-success-color1",
  "--jp-info-color1",
  "--jp-warn-color1",
  "--jp-error-color1",
  "--jp-ui-inverse-font-color1",
];

export class AnyModel extends DOMWidgetModel {
  /**
   * Copies the values to send to the kernel. The library copies through JSON, which turns a binary value
   * into an empty object; anywidget's own model copies with `structuredClone`, and so does this one.
   */
  override serialize(state: Parameters<DOMWidgetModel["serialize"]>[0]): ReturnType<DOMWidgetModel["serialize"]> {
    const serializers = (this.constructor as typeof DOMWidgetModel).serializers ?? {};
    for (const key of Object.keys(state)) {
      const serialize = serializers[key]?.serialize;
      let value: unknown;
      if (serialize !== undefined) value = serialize(state[key], this);
      else if (key === "layout" || key === "style") value = JSON.parse(JSON.stringify(state[key])); // models: their references
      else value = structuredClone(state[key]);
      const json = (value as { toJSON?: unknown } | null)?.toJSON;
      state[key] = typeof json === "function" ? json.call(value) : value;
    }
    // Not all JSON, as the library's type says: its binary values are taken out after this.
    return state as ReturnType<DOMWidgetModel["serialize"]>;
  }
}

export class AnyView extends DOMWidgetView {
  private readonly frame = document.createElement("iframe");
  private readonly line = document.createElement("pre");
  /** The models the frame has, by id: the view's own and those its code asked for. */
  private readonly followed = new Map<string, WidgetModel>();
  /** The model the frame is changing now: that change came from the frame, it does not go back there. */
  private applying: WidgetModel | null = null;
  private stopTheme: (() => void) | null = null;

  override render(): void {
    this.el.classList.add("widget-anywidget");
    this.line.className = "out-stream out-note";
    this.line.hidden = true;
    this.frame.className = "out-frame";
    this.frame.title = "Widget";
    this.frame.sandbox.add("allow-scripts");
    this.frame.style.height = `${MIN_HEIGHT}px`;
    this.frame.srcdoc = widgetDocument();
    window.addEventListener("message", this.onMessage);
    this.stopTheme = onThemeChange(() => this.post(this.theme()));
    this.el.append(this.line, this.frame);
  }

  override remove(): this {
    window.removeEventListener("message", this.onMessage);
    this.stopTheme?.();
    return super.remove();
  }

  private post(message: ToFrame): void {
    this.frame.contentWindow?.postMessage(message, "*");
  }

  /** The theme as the frame takes it, read where the view is: there the JupyterLab variables are set. */
  private theme(): ToFrame {
    const scheme = currentTheme().scheme;
    const here = getComputedStyle(this.el);
    const variables = JUPYTER_VARIABLES.map((name) => [name, here.getPropertyValue(name).trim()] as const)
      .filter(([, value]) => value !== "")
      .map(([name, value]) => `${name}: ${value};`);
    const page = getComputedStyle(document.documentElement);
    const base = frameBaseStyle(scheme, (name) => page.getPropertyValue(name).trim());
    const css = `${base}\n  body { display: flow-root; }\n  :root { ${variables.join(" ")} }`;
    return { t: "theme", css, scheme };
  }

  /** Gives the frame a model, and from now on its changes and its custom messages. */
  private follow(model: WidgetModel): void {
    if (this.followed.has(model.model_id)) return;
    this.followed.set(model.model_id, model);
    this.post({ t: "model", id: model.model_id, state: frameState(model.attributes) });
    this.listenTo(model, "change", () => {
      const changed = model.changedAttributes();
      if (this.applying === model || changed === false) return;
      this.post({ t: "change", id: model.model_id, state: frameState(changed) });
    });
    this.listenTo(model, "msg:custom", (content: unknown, buffers: DataView[] = []) => {
      this.post({ t: "custom", id: model.model_id, content, buffers });
    });
  }

  private show(error: string | null): void {
    this.line.hidden = error === null;
    this.line.textContent = error === null ? "" : `This widget could not be drawn: ${error}`;
    this.frame.hidden = error !== null;
  }

  private readonly onMessage = (event: MessageEvent<unknown>): void => {
    if (event.source !== this.frame.contentWindow) return;
    const message = readFrameMessage(event.data);
    if (message === null) {
      console.warn("A widget's frame sent a message Quire does not know:", event.data);
      return;
    }
    switch (message.t) {
      case "ready":
        this.post(this.theme());
        this.follow(this.model);
        this.post({ t: "render", id: this.model.model_id });
        return;
      case "height":
        this.frame.style.height = `${Math.max(MIN_HEIGHT, Math.min(message.value, MAX_FRAME_HEIGHT))}px`;
        return;
      case "status":
        this.show(message.error);
        return;
      case "need":
        this.model.widget_manager.get_model(message.id).then(
          (model) => this.follow(model),
          (error: unknown) => this.post({ t: "missing", id: message.id, error: error instanceof Error ? error.message : String(error) }),
        );
        return;
    }
    // The frame acts only on models it was given.
    const model = this.followed.get(message.id);
    if (model === undefined) {
      console.warn(`A widget's frame named a model it was not given: ${message.id}`);
      return;
    }
    switch (message.t) {
      case "set":
        this.applying = model;
        try {
          model.set(message.state);
        } finally {
          this.applying = null;
        }
        return;
      case "save":
        model.save_changes();
        return;
      case "send":
        try {
          model.send(message.content as Parameters<WidgetModel["send"]>[0], {}, message.buffers as ArrayBuffer[]);
        } catch {
          // The widget link has told the user why it could not be sent (widgets/link.ts).
        }
        return;
    }
  };
}
