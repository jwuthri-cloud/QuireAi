/**
 * The anywidget bridge without a browser: the runtime of the frame against a stand-in page, the page's
 * reading of the frame's messages, and the values a page model gives the frame. The frame itself, its
 * sandbox and `postMessage` are checked in a browser.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

// The widget library makes a few elements when it loads; see widgets.test.tsx.
vi.hoisted(() => {
  const inert: unknown = new Proxy(function () {}, {
    get: (_target, key) => (key === Symbol.toPrimitive ? () => "" : inert),
    apply: () => inert,
  });
  vi.stubGlobal("document", { createElement: () => inert, compatMode: "CSS1Compat" });
  vi.stubGlobal("Element", class {});
  vi.stubGlobal("DragEvent", class {});
});

import { WidgetModel } from "@jupyter-widgets/base";
import { widgetDocument } from "./frame";
import { type FromFrame, type ToFrame, frameState, readFrameMessage } from "./messages";
import { type FrameModel, type RuntimeEnv, anywidgetRuntime } from "./runtime";

type Props = { model: FrameModel; el: HTMLElement; signal: AbortSignal; experimental: { invoke: Invoke }; host: Host };
type Invoke = (name: string, msg?: unknown, options?: { signal?: AbortSignal }) => Promise<[unknown, DataView[]]>;
type Host = { getModel(ref: string): Promise<FrameModel> };

/** A frame's runtime with a stand-in page: what it posts, and modules by their `_esm` text. */
function frame(modules: Record<string, unknown>, runtime: typeof anywidgetRuntime = anywidgetRuntime) {
  const posted: FromFrame[] = [];
  const styles = new Map<string, string>();
  const root = { cleared: 0, replaceChildren() { this.cleared += 1; } };
  const env: RuntimeEnv = {
    post: (message) => posted.push(message),
    load: async (esm) => {
      if (!(esm in modules)) throw new SyntaxError(`Unexpected token in ${esm}`);
      return modules[esm] as Record<string, unknown>;
    },
    style: (key, css) => styles.set(key, css),
    theme: (css) => styles.set("theme", css),
    root: root as unknown as HTMLElement,
  };
  const runner = runtime(env);
  const send = (...messages: ToFrame[]) => messages.forEach((message) => runner.receive(message));
  return { posted, styles, root, send, of: <T extends FromFrame["t"]>(t: T) => posted.filter((m) => m.t === t) as Extract<FromFrame, { t: T }>[] };
}

async function settled(): Promise<void> {
  for (let turn = 0; turn < 5; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

const COUNTER = { _model_module: "anywidget", _model_name: "AnyModel", _esm: "counter", _css: "button { color: red }", count: 1 };

/** A widget module that records what the runtime gives it. */
function recorder() {
  const seen = { initialized: 0, rendered: [] as Props[], cleanups: [] as string[], changes: [] as unknown[] };
  const module = {
    default: {
      initialize({ model }: Props) {
        seen.initialized += 1;
        model.on("change:count", () => seen.changes.push(["init", model.get("count")]));
        return () => seen.cleanups.push("initialize");
      },
      render(props: Props) {
        seen.rendered.push(props);
        props.model.on("change:count", () => seen.changes.push(["view", props.model.get("count")]));
        return () => seen.cleanups.push("render");
      },
    },
  };
  return { seen, module };
}

afterEach(() => vi.restoreAllMocks());

describe("the frame's runtime", () => {
  it("initialises the widget once, draws its view, and tells the page that it is drawn", async () => {
    const { seen, module } = recorder();
    const { send, of, styles, root } = frame({ counter: module });
    send({ t: "theme", css: ":root {}", scheme: "dark" }, { t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    expect(seen.initialized).toBe(1);
    expect(seen.rendered).toHaveLength(1);
    expect(seen.rendered[0]!.el).toBe(root);
    expect(seen.rendered[0]!.model.get("count")).toBe(1);
    expect(of("status")).toEqual([{ t: "status", error: null }]);
    expect([styles.get("theme"), styles.get("widget-c")]).toEqual([":root {}", "button { color: red }"]);
  });

  it("sends a value the widget sets, and saves it when the widget says so; the same value is no change", async () => {
    const { seen, module } = recorder();
    const { send, posted } = frame({ counter: module });
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    posted.length = 0;
    const { model } = seen.rendered[0]!;
    model.set("count", 2);
    model.set("count", 2);
    model.save_changes();
    expect(posted).toEqual([{ t: "set", id: "c", state: { count: 2 } }, { t: "save", id: "c" }]);
    expect(model.get("count")).toBe(2);
    expect(seen.changes).toEqual([["init", 2], ["view", 2]]); // the widget hears its own change, once
  });

  it("takes the page's changes, and only those that differ: binary values are compared by their bytes", async () => {
    const { seen, module } = recorder();
    const { send } = frame({ counter: module });
    const bytes = new DataView(new Uint8Array([1, 2, 3]).buffer);
    send({ t: "model", id: "c", state: { ...COUNTER, data: bytes } }, { t: "render", id: "c" });
    await settled();
    const { model } = seen.rendered[0]!;
    const heard: unknown[] = [];
    model.on("change:data change", () => heard.push(model.get("data")));
    send({ t: "change", id: "c", state: { count: 5, data: new DataView(new Uint8Array([1, 2, 3]).buffer) } });
    expect(seen.changes).toEqual([["init", 5], ["view", 5]]);
    expect(heard).toHaveLength(1); // `change` only: the bytes of `data` are the same
    send({ t: "change", id: "c", state: { data: new DataView(new Uint8Array([9]).buffer) } });
    expect(heard).toHaveLength(3);
    expect(new Uint8Array((model.get("data") as DataView).buffer)).toEqual(new Uint8Array([9]));
    send({ t: "change", id: "c", state: { count: 5 } });
    expect(seen.changes).toHaveLength(2);
  });

  it("passes custom messages both ways with their binary values as they are", async () => {
    const { seen, module } = recorder();
    const { send, of } = frame({ counter: module });
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    const { model } = seen.rendered[0]!;
    const got: unknown[][] = [];
    model.on("msg:custom", (content, buffers) => got.push([content, buffers]));
    const buffer = new DataView(new Uint8Array([7, 8]).buffer);
    send({ t: "custom", id: "c", content: { hello: 1 }, buffers: [buffer] });
    expect(got).toEqual([[{ hello: 1 }, [buffer]]]);
    expect((got[0]![1] as DataView[])[0]).toBe(buffer);

    const out = new Uint8Array([1, 2]);
    model.send({ kind: "click" }, undefined, [out]);
    expect(of("send")).toEqual([{ t: "send", id: "c", content: { kind: "click" }, buffers: [out] }]);
    expect(of("send")[0]!.buffers[0]).toBe(out);
  });

  it("answers `experimental.invoke` with the command's response from the kernel", async () => {
    const { seen, module } = recorder();
    const { send, of } = frame({ counter: module });
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    const answer = seen.rendered[0]!.experimental.invoke("ping", { n: 1 });
    const request = of("send")[0]!;
    expect(request.content).toMatchObject({ kind: "anywidget-command", name: "ping", msg: { n: 1 } });
    const id = (request.content as { id: string }).id;
    const buffer = new DataView(new ArrayBuffer(2));
    send({ t: "custom", id: "c", content: { id: "other", kind: "anywidget-command-response", response: "no" }, buffers: [] });
    send({ t: "custom", id: "c", content: { id, kind: "anywidget-command-response", response: "pong" }, buffers: [buffer] });
    await expect(answer).resolves.toEqual(["pong", [buffer]]);

    const late = seen.rendered[0]!.experimental.invoke("slow", null, { signal: AbortSignal.abort(new Error("gave up")) });
    await expect(late).rejects.toThrow("gave up");
  });

  it("asks the page for another model, and fails clearly for one the page cannot give", async () => {
    const { seen, module } = recorder();
    const { send, of } = frame({ counter: module });
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    const { model, host } = seen.rendered[0]!;
    const other = model.widget_manager.get_model("slider");
    const again = host.getModel("anywidget:slider");
    expect(of("need")).toEqual([{ t: "need", id: "slider" }]); // asked once
    send({ t: "model", id: "slider", state: { value: 3 } });
    expect([(await other).get("value"), (await again).get("value")]).toEqual([3, 3]);

    const missing = model.widget_manager.get_model("gone");
    send({ t: "missing", id: "gone", error: "the kernel has no widget model gone" });
    await expect(missing).rejects.toThrow("no widget model gone");
    await expect(host.getModel("IPY_MODEL_x")).rejects.toThrow("not a widget reference");
  });

  it("replaces the module when `_esm` changes: the old cleanups run, the new module draws the view again", async () => {
    const first = recorder();
    const second = recorder();
    const { send, of, root } = frame({ counter: first.module, "counter-2": second.module });
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    const signals = [first.seen.rendered[0]!.signal];

    send({ t: "change", id: "c", state: { _esm: "counter-2", _css: "" } });
    await settled();
    expect(first.seen.cleanups.sort()).toEqual(["initialize", "render"]);
    expect(signals[0]!.aborted).toBe(true);
    expect([second.seen.initialized, second.seen.rendered.length, root.cleared]).toEqual([1, 1, 2]);
    expect(of("status")).toEqual([
      { t: "status", error: null },
      { t: "status", error: null },
    ]);
    // The old module's listeners are gone: a change reaches the new module only.
    send({ t: "change", id: "c", state: { count: 9 } });
    expect(first.seen.changes).toEqual([]);
    expect(second.seen.changes).toEqual([["init", 9], ["view", 9]]);
  });

  it("tells the page, in one line, when the module cannot be loaded or the widget throws", async () => {
    const broken = { default: { render: () => { throw new TypeError("model.nope is not a function"); } } };
    const { send, of } = frame({ broken, empty: {} });
    vi.spyOn(console, "error").mockImplementation(() => {});
    send({ t: "model", id: "a", state: { _esm: "missing" } }, { t: "render", id: "a" });
    send({ t: "model", id: "b", state: { _esm: "broken" } }, { t: "render", id: "b" });
    send({ t: "model", id: "e", state: { _esm: "empty" } }, { t: "render", id: "e" });
    send({ t: "model", id: "n", state: {} }, { t: "render", id: "n" });
    await settled();
    expect(of("status").map((status) => status.error).sort()).toEqual([
      "SyntaxError: Unexpected token in missing",
      "TypeError: model.nope is not a function",
      "the widget's module has no default export",
      "this widget has no front-end code (`_esm`)",
    ]);
  });

  it("draws a module of anywidget before 0.9, which exported `render` itself, and a default that is a function", async () => {
    const drawn: string[] = [];
    const legacy = { render: ({ model }: Props) => void drawn.push(`legacy ${model.get("count")}`) };
    const factory = { default: async () => ({ render: () => void drawn.push("factory") }) };
    const { send } = frame({ legacy, factory });
    send({ t: "model", id: "l", state: { ...COUNTER, _esm: "legacy" } }, { t: "render", id: "l" });
    send({ t: "model", id: "f", state: { ...COUNTER, _esm: "factory" } }, { t: "render", id: "f" });
    await settled();
    expect(drawn.sort()).toEqual(["factory", "legacy 1"]);
  });

  it("uses nothing from outside its own source: the frame gets it as text", async () => {
    // Made from its text, the function sees the globals and none of this module's bindings: a reference
    // to one would fail here.
    const isolated = new Function(`return (${anywidgetRuntime.toString()});`)() as typeof anywidgetRuntime;
    const { seen, module } = recorder();
    const { send, of } = frame({ counter: module }, isolated);
    send({ t: "model", id: "c", state: COUNTER }, { t: "render", id: "c" });
    await settled();
    seen.rendered[0]!.model.set("count", 4);
    expect(of("status")).toEqual([{ t: "status", error: null }]);
    expect(of("set")).toHaveLength(1);
    // The frame's document holds that source, with what connects it to the page, as one valid script.
    const script = /<script>([\s\S]*)<\/script>/.exec(widgetDocument())![1]!;
    expect(script).toContain(anywidgetRuntime.toString());
    expect(() => new Function(script)).not.toThrow();
  });
});

describe("the page's side", () => {
  it("reads only the messages a frame may send", () => {
    const bytes = new Uint8Array([1]);
    expect(readFrameMessage({ t: "ready" })).toEqual({ t: "ready" });
    expect(readFrameMessage({ t: "set", id: "c", state: { count: 2 } })).toEqual({ t: "set", id: "c", state: { count: 2 } });
    expect(readFrameMessage({ t: "send", id: "c", content: 1, buffers: [bytes, bytes.buffer] })).toEqual({
      t: "send",
      id: "c",
      content: 1,
      buffers: [bytes, bytes.buffer],
    });
    expect(readFrameMessage({ t: "height", value: 80 })).toEqual({ t: "height", value: 80 });
    expect(readFrameMessage({ t: "status", error: "it broke" })).toEqual({ t: "status", error: "it broke" });
    for (const bad of [
      null,
      "ready",
      { t: "open", id: "c" }, // the frame cannot open or close a model
      { t: "set", id: 3, state: {} },
      { t: "set", id: "c", state: [1] },
      { t: "send", id: "c", content: 1, buffers: ["base64"] },
      { t: "height", value: Number.NaN },
      { t: "status", error: 3 },
      { t: "need" },
    ]) {
      expect(readFrameMessage(bad)).toBeNull();
    }
  });

  it("gives the frame a model's state: models it names as references, binary values as they are", () => {
    const layout = Object.create(WidgetModel.prototype) as WidgetModel;
    Object.defineProperty(layout, "model_id", { value: "layout-1" });
    const bytes = new DataView(new ArrayBuffer(4));
    const state = frameState({ layout, children: [layout, { inner: layout }], data: bytes, count: 3, none: null });
    expect(state).toEqual({
      layout: "IPY_MODEL_layout-1",
      children: ["IPY_MODEL_layout-1", { inner: "IPY_MODEL_layout-1" }],
      data: bytes,
      count: 3,
      none: null,
    });
    expect(state.data).toBe(bytes);
  });
});
