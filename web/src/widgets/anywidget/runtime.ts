/**
 * The anywidget runtime: it runs inside a widget's sandboxed frame and gives the widget's module what the
 * anywidget front-end contract (AFM) promises it. The models it hands out are stand-ins for the page's
 * models: they keep a copy of the state, and every change goes to the page as a message.
 *
 * The frame gets this function as source text (frame.ts). So it uses nothing from outside its own body
 * but the browser's globals and `env`: no import, no constant of this file.
 */

import type { Binary, FrameState, FromFrame, ToFrame } from "./messages";

export interface RuntimeEnv {
  post(message: FromFrame): void;
  /** Imports a widget's module: `_esm`, its text or a URL. */
  load(esm: string): Promise<Record<string, unknown>>;
  /** Puts a widget's style sheet in the frame (text, or a URL), or replaces the one with the same key. */
  style(key: string, css: string): void;
  /** Takes the page's theme. */
  theme(css: string, scheme: "dark" | "light"): void;
  /** Where the view of the frame's widget is drawn. */
  root: HTMLElement;
}

export interface Runtime {
  receive(message: ToFrame): void;
}

type Callback = (...args: unknown[]) => void;
type Cleanup = () => unknown;

/** The model a widget's code gets (AFM `AnyModel`, with the parts of a Jupyter model that widgets use). */
export interface FrameModel {
  get(key: string): unknown;
  set(key: string | FrameState, value?: unknown): void;
  save_changes(): void;
  send(content: unknown, callbacks?: unknown, buffers?: Binary[]): void;
  on(names: string, callback: Callback): void;
  off(names?: string | null, callback?: Callback | null): void;
  widget_manager: { get_model(id: string): Promise<FrameModel> };
}

interface WidgetDefinition {
  initialize?: (props: Record<string, unknown>) => unknown;
  render?: (props: Record<string, unknown>) => unknown;
}

export function anywidgetRuntime(env: RuntimeEnv): Runtime {
  interface Listener {
    name: string;
    callback: Callback;
    context: object;
  }
  interface Entry {
    id: string;
    state: FrameState;
    listeners: Listener[];
  }
  /** One view of a widget: where it is drawn, and until when. */
  interface View {
    el: HTMLElement;
    signal: AbortSignal;
  }
  /** A widget's module, loaded and initialised, with the views drawn from it. */
  interface Binding {
    entry: Entry;
    /** Aborted when the module is replaced: the cleanups of `initialize` and of every view run. */
    controller: AbortController;
    ready: Promise<{ widget: WidgetDefinition; exports: unknown }>;
    views: Set<View>;
  }

  const entries = new Map<string, Entry>();
  /** The models asked of the page, by id: who waits for each. */
  const asked = new Map<string, { resolve(entry: Entry): void; reject(error: Error): void }[]>();
  const bindings = new Map<string, Binding>();
  const REFERENCE = "anywidget:";

  function describe(error: unknown): string {
    if (error instanceof Error) return error.name === "Error" ? error.message : `${error.name}: ${error.message}`;
    return String(error);
  }

  function bytes(value: ArrayBuffer | ArrayBufferView): Uint8Array {
    return value instanceof ArrayBuffer ? new Uint8Array(value) : new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  }

  /** Deep equality, as a Jupyter model compares a new value with the old one: no change, no event. */
  function same(a: unknown, b: unknown): boolean {
    if (Object.is(a, b)) return true;
    if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
    const binaryA = a instanceof ArrayBuffer || ArrayBuffer.isView(a);
    const binaryB = b instanceof ArrayBuffer || ArrayBuffer.isView(b);
    if (binaryA || binaryB) {
      if (!binaryA || !binaryB || Object.getPrototypeOf(a) !== Object.getPrototypeOf(b)) return false;
      const left = bytes(a);
      const right = bytes(b);
      return left.length === right.length && left.every((byte, index) => byte === right[index]);
    }
    if (Array.isArray(a) !== Array.isArray(b)) return false;
    const keysA = Object.keys(a);
    const keysB = Object.keys(b);
    if (keysA.length !== keysB.length) return false;
    return keysA.every((key) => Object.hasOwn(b, key) && same((a as FrameState)[key], (b as FrameState)[key]));
  }

  function emit(entry: Entry, name: string, args: unknown[]): void {
    for (const listener of [...entry.listeners]) if (listener.name === name) listener.callback(...args);
  }

  /** Takes the values that differ, then tells the listeners: each key, then `change` once. */
  function apply(entry: Entry, state: FrameState): string[] {
    const changed = Object.keys(state).filter((key) => !same(entry.state[key], state[key]));
    for (const key of changed) entry.state[key] = state[key];
    const model = proxy(entry, {});
    for (const key of changed) emit(entry, `change:${key}`, [model, entry.state[key]]);
    if (changed.length > 0) emit(entry, "change", [model]);
    return changed;
  }

  function drop(entry: Entry, context: object): void {
    entry.listeners = entry.listeners.filter((listener) => listener.context !== context);
  }

  /** The model as one piece of a widget's code sees it. The listeners it adds carry `context`, so they
   * go when that piece ends (an `initialize`, a view). */
  function proxy(entry: Entry, context: object): FrameModel {
    return {
      get: (key) => entry.state[key],
      set(key, value) {
        const state = typeof key === "string" ? { [key]: value } : key;
        const changed: FrameState = {};
        for (const name of Object.keys(state)) if (!same(entry.state[name], state[name])) changed[name] = state[name];
        if (Object.keys(changed).length === 0) return;
        env.post({ t: "set", id: entry.id, state: changed });
        apply(entry, changed);
      },
      save_changes: () => env.post({ t: "save", id: entry.id }),
      send(content, callbacks, buffers = []) {
        if (callbacks !== undefined && callbacks !== null && Object.keys(callbacks).length > 0) {
          console.warn("Quire does not call the callbacks of a widget's message: they are left out.");
        }
        env.post({ t: "send", id: entry.id, content, buffers });
      },
      on(names, callback) {
        for (const name of names.split(/\s+/).filter(Boolean)) entry.listeners.push({ name, callback, context });
      },
      off(names, callback) {
        const list = names === undefined || names === null ? null : names.split(/\s+/).filter(Boolean);
        entry.listeners = entry.listeners.filter(
          (listener) =>
            listener.context !== context ||
            (list !== null && !list.includes(listener.name)) ||
            (callback !== undefined && callback !== null && listener.callback !== callback),
        );
      },
      widget_manager: { get_model: async (id) => proxy(await modelOf(id), context) },
    };
  }

  /** A model of the kernel. One the frame does not have yet is asked of the page. */
  function modelOf(id: string): Promise<Entry> {
    const entry = entries.get(id);
    if (entry !== undefined) return Promise.resolve(entry);
    return new Promise((resolve, reject) => {
      const waiting = asked.get(id);
      if (waiting !== undefined) {
        waiting.push({ resolve, reject });
        return;
      }
      asked.set(id, [{ resolve, reject }]);
      env.post({ t: "need", id });
    });
  }

  /** AFM's `experimental.invoke`: a request to the model's command in the kernel, and its answer. */
  function invoker(entry: Entry) {
    return (name: string, msg?: unknown, options: { buffers?: Binary[]; signal?: AbortSignal } = {}) => {
      const id = crypto.randomUUID();
      const signal = options.signal ?? AbortSignal.timeout(3000);
      const context = {};
      return new Promise<[unknown, DataView[]]>((resolve, reject) => {
        if (signal.aborted) {
          reject(signal.reason);
          return;
        }
        signal.addEventListener("abort", () => {
          drop(entry, context);
          reject(signal.reason);
        });
        entry.listeners.push({
          name: "msg:custom",
          context,
          callback: (message, buffers) => {
            const answer = message as { id?: unknown; kind?: unknown; response?: unknown };
            if (answer.id !== id || answer.kind !== "anywidget-command-response") return;
            drop(entry, context);
            resolve([answer.response, buffers as DataView[]]);
          },
        });
        env.post({ t: "send", id: entry.id, content: { id, kind: "anywidget-command", name, msg }, buffers: options.buffers ?? [] });
      });
    };
  }

  /** Runs a cleanup function that a widget returned. Its failure is not the widget's view's: it is logged. */
  function cleanUp(cleanup: unknown): void {
    if (typeof cleanup !== "function") return;
    Promise.resolve()
      .then(() => (cleanup as Cleanup)())
      .catch((error: unknown) => console.warn("A widget's cleanup failed:", error));
  }

  /** Runs `cleanup` (and drops the listeners of `context`) when `signal` aborts, or now if it has. */
  function onAbort(signal: AbortSignal, entry: Entry, context: object, cleanup: unknown): void {
    const end = () => {
      drop(entry, context);
      cleanUp(cleanup);
    };
    if (signal.aborted) end();
    else signal.addEventListener("abort", end, { once: true });
  }

  async function definition(esm: unknown): Promise<WidgetDefinition> {
    if (typeof esm !== "string" || esm.trim() === "") throw new Error("this widget has no front-end code (`_esm`)");
    const module = await env.load(esm);
    // Before anywidget 0.9 a module exported `render` itself.
    if (typeof module.render === "function") return { render: module.render as WidgetDefinition["render"] };
    const exported = module.default;
    const widget = typeof exported === "function" ? await (exported as () => unknown)() : exported;
    if (typeof widget !== "object" || widget === null) throw new Error("the widget's module has no default export");
    return widget as WidgetDefinition;
  }

  function host(signal: AbortSignal, context: object) {
    function reference(ref: unknown): string {
      if (typeof ref === "string" && ref.startsWith(REFERENCE)) return ref.slice(REFERENCE.length);
      throw new Error(`not a widget reference: ${JSON.stringify(ref)}`);
    }
    return {
      getModel: async (ref: unknown) => proxy(await modelOf(reference(ref)), context),
      async getWidget(ref: unknown) {
        const id = reference(ref);
        const bound = binding(await modelOf(id));
        let timer: ReturnType<typeof setTimeout> | undefined;
        const late = new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new Error(`the widget ${id} took over 10 s to initialize`)), 10_000);
        });
        const { exports } = await Promise.race([bound.ready, late]).finally(() => clearTimeout(timer));
        return {
          exports,
          render: (props: { el: HTMLElement; signal?: AbortSignal }) => draw(bound, { el: props.el, signal: props.signal ?? signal }),
        };
      },
    };
  }

  /** Loads the module of a model and runs its `initialize`. Called again when `_esm` changes. */
  function bind(entry: Entry, views: Set<View>): Binding {
    const controller = new AbortController();
    const { signal } = controller;
    const context = {};
    const ready = definition(entry.state._esm).then(async (widget) => {
      const result = await widget.initialize?.({ model: proxy(entry, context), signal, experimental: { invoke: invoker(entry) } });
      onAbort(signal, entry, context, result);
      signal.throwIfAborted();
      const exports = typeof result === "object" && result !== null ? result : undefined;
      return { widget, exports };
    });
    ready.catch(() => controller.abort()); // its views show the error: they wait for `ready` too
    return { entry, controller, ready, views };
  }

  function binding(entry: Entry): Binding {
    let bound = bindings.get(entry.id);
    if (bound === undefined) {
      env.style(`widget-${entry.id}`, String(entry.state._css ?? ""));
      bound = bind(entry, new Set());
      bindings.set(entry.id, bound);
    }
    return bound;
  }

  /** Draws one view. It is drawn again from the new module when `_esm` changes, until `view.signal` aborts. */
  async function draw(bound: Binding, view: View): Promise<void> {
    if (view.signal.aborted) return;
    bound.views.add(view);
    view.signal.addEventListener("abort", () => bound.views.delete(view), { once: true });
    const { widget } = await bound.ready;
    const failed = new AbortController();
    const signal = AbortSignal.any([view.signal, bound.controller.signal, failed.signal]);
    if (signal.aborted) return;
    view.el.replaceChildren();
    const context = {};
    let result: unknown;
    try {
      result = await widget.render?.({
        model: proxy(bound.entry, context),
        el: view.el,
        signal,
        host: host(signal, context),
        experimental: { invoke: invoker(bound.entry) },
      });
    } catch (error) {
      failed.abort(error); // what the view set up before it failed ends with it
      throw error;
    } finally {
      onAbort(signal, bound.entry, context, result);
    }
  }

  const ROOT: View = { el: env.root, signal: new AbortController().signal };

  /** Draws the frame's widget and tells the page how it went. */
  function drawRoot(bound: Binding): void {
    const shown = bound.controller.signal;
    draw(bound, ROOT).then(
      () => {
        if (!shown.aborted) env.post({ t: "status", error: null });
      },
      (error: unknown) => {
        if (shown.aborted && bound !== bindings.get(bound.entry.id)) return; // a newer module took its place
        console.error(error);
        env.post({ t: "status", error: describe(error) });
      },
    );
  }

  /** anywidget's hot reload: a new `_esm` ends the old module's views and its `initialize`, then the new
   * module is initialised and draws the same views again. */
  function reload(entry: Entry): void {
    const old = bindings.get(entry.id);
    if (old === undefined) return;
    old.controller.abort();
    const views = new Set([...old.views].filter((view) => !view.signal.aborted));
    const bound = bind(entry, new Set());
    bindings.set(entry.id, bound);
    for (const view of views) {
      if (view === ROOT) drawRoot(bound);
      else void draw(bound, view).catch((error: unknown) => console.error(error));
    }
  }

  function receive(message: ToFrame): void {
    switch (message.t) {
      case "model": {
        let entry = entries.get(message.id);
        if (entry === undefined) {
          entry = { id: message.id, state: { ...message.state }, listeners: [] };
          entries.set(entry.id, entry);
        }
        for (const waiting of asked.get(entry.id) ?? []) waiting.resolve(entry);
        asked.delete(entry.id);
        break;
      }
      case "missing":
        for (const waiting of asked.get(message.id) ?? []) waiting.reject(new Error(message.error));
        asked.delete(message.id);
        break;
      case "change": {
        const entry = entries.get(message.id);
        if (entry === undefined) break;
        const changed = apply(entry, message.state);
        if (!bindings.has(entry.id)) break;
        if (changed.includes("_css")) env.style(`widget-${entry.id}`, String(entry.state._css ?? ""));
        if (changed.includes("_esm")) reload(entry);
        break;
      }
      case "custom": {
        const entry = entries.get(message.id);
        if (entry !== undefined) emit(entry, "msg:custom", [message.content, message.buffers]);
        break;
      }
      case "render": {
        const entry = entries.get(message.id);
        if (entry === undefined) env.post({ t: "status", error: `the page sent no model ${message.id}` });
        else drawRoot(binding(entry));
        break;
      }
      case "theme":
        env.theme(message.css, message.scheme);
        break;
    }
  }

  return { receive };
}
