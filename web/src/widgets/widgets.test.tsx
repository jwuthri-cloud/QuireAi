/**
 * Widgets without a DOM: the link, and the manager making models of the real widget library from the
 * states the server sends. What needs a page (views, sanitised HTML, styles) is checked in a browser.
 */

import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, WidgetNews, WidgetState } from "../protocol/types";
import { reduce } from "../sync/reducer";
import { makeSnapshot } from "../sync/testing";

// The widget libraries make a few elements and test what the browser can do when they load. A model
// never touches the page after that, so these stand-ins are all the DOM the tests need.
vi.hoisted(() => {
  const inert: unknown = new Proxy(function () {}, {
    get: (_target, key) => (key === Symbol.toPrimitive ? () => "" : inert),
    apply: () => inert,
  });
  vi.stubGlobal("document", { createElement: () => inert, compatMode: "CSS1Compat" });
  vi.stubGlobal("Element", class {});
  vi.stubGlobal("DragEvent", class {});
});

import { LayoutModel, type WidgetModel } from "@jupyter-widgets/base";
import { BoxModel, IntSliderModel } from "@jupyter-widgets/controls";
import { WidgetOutput, viewedModel } from "./WidgetOutput";
import { AnyModel, AnyView } from "./anywidget/view";
import { decodeBase64, encodeBase64 } from "./base64";
import { WidgetLinkContext } from "./context";
import { SESSION_OVER, WidgetLink, isWidgetNews, withChange } from "./link";
import { WidgetManager } from "./manager";
import { OutputModel } from "./output";
import { PlaceholderModel } from "./placeholder";
import { missingLibrary, widgetClass } from "./registry";

const CONTROLS = { _model_module: "@jupyter-widgets/controls", _model_module_version: "2.0.0" };

function wire(id: string, state: Record<string, unknown>, extra: Partial<WidgetState> = {}): WidgetState {
  return { id, state, buffer_paths: [], buffers: [], ...extra };
}

const LAYOUT = wire("layout", {
  _model_module: "@jupyter-widgets/base",
  _model_module_version: "2.0.0",
  _model_name: "LayoutModel",
  width: "420px",
});
const STYLE = wire("style", { ...CONTROLS, _model_name: "SliderStyleModel", handle_color: "red" });
const SLIDER = wire("slider", {
  ...CONTROLS,
  _model_name: "IntSliderModel",
  value: 3,
  max: 10,
  layout: "IPY_MODEL_layout",
  style: "IPY_MODEL_style",
});

function update(comm: string, state: Record<string, unknown>, echo: string | null = null): WidgetNews {
  return { t: "widget.update", comm, state, buffer_paths: [], buffers: [], echo };
}

/** A widget link whose page records what is sent, and whose manager is at hand at once. */
function page() {
  const sent: Extract<ClientMessage, { t: "widget.msg" }>[] = [];
  const notices: string[] = [];
  const wires = { connected: true, loads: 0 };
  const link = new WidgetLink(
    {
      post(message) {
        if (wires.connected && message.t === "widget.msg") sent.push(message);
        return wires.connected;
      },
      notify: (text) => notices.push(text),
    },
    async () => {
      wires.loads += 1;
      return { WidgetManager };
    },
  );
  return { link, sent, notices, wires };
}

/** Lets the manager finish what it started: models are made in a few turns of the loop. */
async function settled(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

afterEach(() => vi.restoreAllMocks());

describe("WidgetLink", () => {
  it("holds the latest state of each model until the manager is fetched, and fetches it for the first model", async () => {
    const { link, wires } = page();
    link.reset([]);
    expect(wires.loads).toBe(0); // a notebook without widgets never fetches the widget libraries
    expect(link.standing("slider")).toBeNull();

    link.receive({ t: "widget.open", model: LAYOUT });
    link.receive({ t: "widget.open", model: STYLE });
    link.receive({ t: "widget.open", model: SLIDER });
    link.receive(update("slider", { value: 5 }));
    expect(wires.loads).toBe(1);
    expect(link.standing("slider")).not.toBeNull();

    const manager = await link.manager();
    expect(wires.loads).toBe(1);
    const slider = await manager.get_model("slider");
    expect(slider).toBeInstanceOf(IntSliderModel);
    expect([slider.get("value"), slider.get("max"), slider.get("min")]).toEqual([5, 10, 0]);
    // The layout and the style are models themselves: the slider's state names them, the model holds them.
    expect(slider.get("layout")).toBeInstanceOf(LayoutModel);
    expect(slider.get("layout").get("width")).toBe("420px");
    expect(slider.get("style")).toBe(await manager.get_model("style"));
  });

  it("tells its listeners where each model stands: live, closed by the kernel, or unknown", () => {
    const { link } = page();
    const changes: (number | "closed" | null)[] = [];
    link.subscribe(() => changes.push(link.standing("slider")));
    link.reset([SLIDER]);
    link.receive(update("slider", { value: 4 }));
    link.receive({ t: "widget.close", comm: "slider" });
    link.receive({ t: "widget.clear" });
    link.receive({ t: "widget.open", model: SLIDER });
    expect(changes).toEqual([1, "closed", null, 1]); // nothing for the update: the model stands as it did

    link.reset([], ["slider"]); // a page that opens after the kernel closed the model
    expect([link.standing("slider"), link.standing("never-seen")]).toEqual(["closed", null]);
  });

  it("tries again after the widget libraries could not be fetched", async () => {
    let fails = true;
    const link = new WidgetLink({ post: () => true, notify() {} }, async () => {
      if (fails) throw new Error("offline");
      return { WidgetManager };
    });
    link.reset([LAYOUT]);
    await expect(link.manager()).rejects.toThrow("offline");
    link.receive(update("layout", { width: "50%" }));
    fails = false;
    const manager = await link.manager();
    expect((await manager.get_model("layout")).get("width")).toBe("50%"); // the state was kept meanwhile
  });

  it("merges a change into a held state, binary values with their key", () => {
    const held = wire("image", { format: "png", value: null, thumb: {} }, { buffer_paths: [["value"], ["thumb", "data"]], buffers: ["AAAA", "BBBB"] });
    const merged = withChange(held, { state: { value: null, format: "gif" }, buffer_paths: [["value"]], buffers: ["CCCC"] });
    expect(merged.state).toEqual({ format: "gif", value: null, thumb: {} });
    expect(merged.buffer_paths).toEqual([["thumb", "data"], ["value"]]);
    expect(merged.buffers).toEqual(["BBBB", "CCCC"]);
    expect(withChange(merged, { state: { value: "text" }, buffer_paths: [], buffers: [] }).buffers).toEqual(["BBBB"]);
  });

  it("takes widget news apart from the notebook state", () => {
    expect(isWidgetNews(update("slider", { value: 1 }))).toBe(true);
    expect(isWidgetNews({ t: "error", message: "x" })).toBe(false);
    const state = reduce(null, makeSnapshot([], { widgets: [SLIDER] }));
    expect(state).not.toHaveProperty("widgets");
    expect(reduce(state, update("slider", { value: 1 }))).toBe(state);
  });
});

describe("WidgetManager", () => {
  async function withSlider() {
    const made = page();
    made.link.reset([SLIDER, LAYOUT, STYLE]); // the slider first: it names models that come after it
    const manager = await made.link.manager();
    const slider = await manager.get_model("slider");
    return { ...made, manager, slider };
  }

  it("makes the models of a snapshot whatever their order", async () => {
    const { manager, slider } = await withSlider();
    expect(slider.get("layout")).toBe(await manager.get_model("layout"));
    const { link } = page();
    link.reset([
      wire("box", { ...CONTROLS, _model_name: "VBoxModel", children: ["IPY_MODEL_a", "IPY_MODEL_b"] }),
      wire("a", { ...CONTROLS, _model_name: "IntSliderModel", value: 1 }),
      wire("b", { ...CONTROLS, _model_name: "IntSliderModel", value: 2 }),
    ]);
    const box = await (await link.manager()).get_model("box");
    expect(box).toBeInstanceOf(BoxModel);
    expect(box.get("children").map((child: WidgetModel) => child.get("value"))).toEqual([1, 2]);
  });

  it("sends a control's change through the socket, the next one when the kernel has handled it", async () => {
    const { link, sent, slider } = await withSlider();
    slider.set("value", 6);
    slider.save_changes();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ t: "widget.msg", comm: "slider", buffers: [] });
    expect(sent[0]!.data).toEqual({ method: "update", state: { value: 6 }, buffer_paths: [] });

    slider.set("value", 7);
    slider.save_changes();
    slider.set("value", 8);
    slider.save_changes();
    expect(sent).toHaveLength(1); // the kernel is still busy with the first: these wait, as one change
    link.receive({ t: "widget.idle", id: sent[0]!.id });
    expect(sent).toHaveLength(2);
    expect(sent[1]!.data).toEqual({ method: "update", state: { value: 8 }, buffer_paths: [] });
    expect(sent[1]!.id).not.toBe(sent[0]!.id);
  });

  it("does not let the echo of an older change undo a newer one", async () => {
    const { link, sent, slider } = await withSlider();
    slider.set("value", 6);
    slider.save_changes();
    slider.set("value", 7); // the user drags on: this change waits for the kernel
    slider.save_changes();
    link.receive(update("slider", { value: 6 }, sent[0]!.id));
    await settled();
    expect(slider.get("value")).toBe(7);

    link.receive({ t: "widget.idle", id: sent[0]!.id });
    link.receive(update("slider", { value: 9 }, "another-page-1")); // older than our 7, which is on its way
    await settled();
    expect(slider.get("value")).toBe(7);
    link.receive(update("slider", { value: 7 }, sent[1]!.id));
    link.receive(update("slider", { value: 2 }, "another-page-2")); // after our last change: it counts
    await settled();
    expect(slider.get("value")).toBe(2);
  });

  it("follows the kernel: updates, events and the end of a model", async () => {
    const { link, manager, sent, slider } = await withSlider();
    link.receive(update("slider", { value: 9, description: "Level" }));
    await settled();
    expect([slider.get("value"), slider.get("description")]).toEqual([9, "Level"]);
    expect(sent).toEqual([]); // what came from the kernel is not sent back to it

    const events: unknown[] = [];
    slider.on("msg:custom", (content: unknown) => events.push(content));
    link.receive({ t: "widget.custom", comm: "slider", content: { do: "focus" }, buffers: [] });
    await settled();
    expect(events).toEqual([{ do: "focus" }]);

    const ended = vi.fn();
    slider.on("comm:close", ended);
    link.receive({ t: "widget.close", comm: "slider" });
    await settled();
    expect(ended).toHaveBeenCalledOnce();
    expect(manager.has_model("slider")).toBe(false);
    expect(link.standing("slider")).toBe("closed");
    await expect(manager.get_model("slider")).rejects.toThrow("no widget model");
  });

  it("sends an event of a widget, such as a click, as a custom message", async () => {
    const { sent, slider } = await withSlider();
    slider.send({ event: "click" }, {}, [new Uint8Array([1, 2, 3]).buffer]);
    expect(sent[0]!.data).toEqual({ method: "custom", content: { event: "click" } });
    expect(sent[0]!.buffers).toEqual(["AQID"]);
  });

  it("puts binary values in their places and sends them back as base64", async () => {
    const { link, sent } = page();
    const image = { ...CONTROLS, _model_name: "ImageModel", format: "png", value: null };
    link.reset([wire("image", image, { buffer_paths: [["value"]], buffers: [encodeBase64(new Uint8Array([137, 80, 78, 71]))] })]);
    const model = await (await link.manager()).get_model("image");
    const value: DataView = model.get("value");
    expect([...new Uint8Array(value.buffer)]).toEqual([137, 80, 78, 71]);

    link.receive({ t: "widget.update", comm: "image", state: { value: null }, buffer_paths: [["value"]], buffers: ["R0lG"], echo: null });
    await settled();
    expect(new TextDecoder().decode(model.get("value"))).toBe("GIF");

    model.set("value", new DataView(new Uint8Array([1, 2, 3, 4, 5]).buffer));
    model.save_changes();
    expect(sent[0]!.data).toEqual({ method: "update", state: {}, buffer_paths: [["value"]] });
    expect([...new Uint8Array(decodeBase64(sent[0]!.buffers[0]!))]).toEqual([1, 2, 3, 4, 5]);
  });

  it("makes an anywidget's model, which sends the binary values that its frame sets, nested ones too", async () => {
    const { link, sent } = page();
    const state = { _model_module: "anywidget", _model_module_version: "~0.11.*", _model_name: "AnyModel", _esm: "", data: null };
    link.reset([wire("any", state, { buffer_paths: [["data"]], buffers: [encodeBase64(new Uint8Array([7]))] })]);
    const model = await (await link.manager()).get_model("any");
    expect(model).toBeInstanceOf(AnyModel);
    expect([...new Uint8Array((model.get("data") as DataView).buffer)]).toEqual([7]);

    // What a frame sets arrives as it was made there: a typed array, inside an object or not.
    model.set({ data: new Uint8Array([1, 2]), points: { xs: new Float32Array([0.5]) }, label: "x" });
    model.save_changes();
    expect(sent[0]!.data).toEqual({ method: "update", state: { points: {}, label: "x" }, buffer_paths: [["data"], ["points", "xs"]] });
    expect(sent[0]!.buffers).toEqual([encodeBase64(new Uint8Array([1, 2])), encodeBase64(new Float32Array([0.5]))]);
  });

  it("makes the models anew for a new snapshot, and drops them when the kernel restarts", async () => {
    const { link, manager, slider } = await withSlider();
    const before = link.standing("slider");
    const gone = vi.fn();
    slider.on("destroy", gone);
    link.reset([wire("slider", { ...SLIDER.state, value: 4 }), LAYOUT, STYLE]); // the socket came back
    await settled();
    expect(gone).toHaveBeenCalledOnce(); // its views go with it: a widget output draws the new model
    expect(link.standing("slider")).not.toBe(before);
    const again = await manager.get_model("slider");
    expect(again).not.toBe(slider);
    expect(again.get("value")).toBe(4);

    link.receive({ t: "widget.clear" });
    expect(link.standing("slider")).toBeNull();
    expect(manager.has_model("slider")).toBe(false);
  });

  it("holds the outputs of an Output widget, which the server fills", async () => {
    const { link, sent } = page();
    const state = { _model_module: "@jupyter-widgets/output", _model_module_version: "1.0.0", _model_name: "OutputModel", msg_id: "", outputs: [] };
    link.reset([wire("out", state)]);
    const out = await (await link.manager()).get_model("out");
    expect(out).toBeInstanceOf(OutputModel);
    expect(out.get("_view_name")).toBe("OutputView");
    const outputs = [{ output_type: "stream", name: "stdout", text: "f(3)\n" }];
    link.receive(update("out", { outputs }));
    await settled();
    expect(out.get("outputs")).toEqual(outputs);
    expect(sent).toEqual([]); // the page never sends `outputs`: the server syncs them to the kernel
  });

  it("puts one line in the place of a widget whose library is not in the page", async () => {
    const { link } = page();
    link.reset([
      wire("canvas", { _model_module: "jupyter-matplotlib", _model_module_version: "^0.11", _model_name: "MPLCanvasModel" }),
      wire("seven", { ...CONTROLS, _model_module_version: "1.5.0", _model_name: "IntSliderModel", value: 1 }),
      wire("unknown", { ...CONTROLS, _model_name: "HologramModel" }),
      wire("orphan", { ...CONTROLS, _model_name: "IntSliderModel", layout: "IPY_MODEL_nowhere" }),
      wire("broken", { ...CONTROLS, _model_name: "ImageModel" }, { buffer_paths: [["a", "b"]], buffers: ["AAAA"] }),
      wire("box", { ...CONTROLS, _model_name: "VBoxModel", children: ["IPY_MODEL_canvas"] }),
    ]);
    const manager = await link.manager();
    const problem = async (id: string) => {
      const model = await manager.get_model(id);
      expect(model).toBeInstanceOf(PlaceholderModel);
      return (model as PlaceholderModel).problem;
    };
    expect(await problem("canvas")).toBe("This widget needs the library jupyter-matplotlib, which Quire does not include.");
    expect(await problem("canvas")).toBe(missingLibrary("jupyter-matplotlib"));
    expect(await problem("seven")).toContain("made for version 1.5.0 of @jupyter-widgets/controls");
    expect(await problem("unknown")).toBe("@jupyter-widgets/controls 2.0.0 has no model named HologramModel.");
    expect(await problem("orphan")).toContain("could not be made: the kernel has no widget model nowhere");
    expect(await problem("broken")).toContain("could not be made");
    // A box still holds the widget it cannot draw: the line shows among its other children.
    expect((await manager.get_model("box")).get("children")[0]).toBe(await manager.get_model("canvas"));
  });

  it("only makes classes of the bundled widget libraries", () => {
    expect(widgetClass("model", "@jupyter-widgets/controls", "IntSliderModel", "2.0.0")).toBe(IntSliderModel);
    expect(widgetClass("model", "@jupyter-widgets/controls", "IntSliderModel", "^2.0.0")).toBe(IntSliderModel);
    expect(widgetClass("view", "@jupyter-widgets/output", "OutputView", "1.0.0").name).toBe("OutputView");
    // The HTML widgets get Quire's views, which sanitise what the kernel sends.
    expect(widgetClass("view", "@jupyter-widgets/controls", "HTMLView", "2.0.0").name).toBe("SafeHTMLView");
    expect(widgetClass("view", "@jupyter-widgets/controls", "HTMLMathView", "2.0.0").name).toBe("SafeHTMLMathView");
    // anywidget sends its version as `~0.11.*`; its own code is drawn by these classes.
    expect(widgetClass("model", "anywidget", "AnyModel", "~0.11.*")).toBe(AnyModel);
    expect(widgetClass("view", "anywidget", "AnyView", "~0.9.*")).toBe(AnyView);
    expect(() => widgetClass("model", "anywidget", "AnyModel", "~1.0.*")).toThrow("Quire includes version 0.11.0, the one of anywidget 0.11.");
    for (const [kind, library, name] of [
      ["model", "@jupyter-widgets/base", "uuid"], // a function of the library, not a widget
      ["model", "@jupyter-widgets/controls", "IntSliderView"], // a view where a model is asked for
      ["view", "@jupyter-widgets/controls", "IntSliderModel"],
      ["model", "@jupyter-widgets/controls", "constructor"],
      ["view", "@jupyter-widgets/controls", null],
      ["model", "ipympl", "MPLCanvasModel"],
    ] as const) {
      expect(() => widgetClass(kind, library, name, "2.0.0")).toThrow();
    }
  });

  it("tells the user when a widget's message is too large or cannot be sent", async () => {
    const { notices, sent, slider, wires } = await withSlider();
    expect(() => slider.send({ event: "upload" }, {}, [new ArrayBuffer(5 * 1024 * 1024 + 1)])).toThrow("over the limit");
    expect(notices).toEqual(["What the widget sent is 5.0 MB, over the limit of 5 MB: it was dropped."]);
    wires.connected = false;
    expect(() => slider.send({ event: "click" }, {})).toThrow("not connected");
    expect(sent).toEqual([]);
  });

  it("does not make or close a kernel's model from the page", async () => {
    const { manager, slider } = await withSlider();
    await expect(manager.new_widget()).rejects.toThrow("made by the kernel");
    expect(() => slider.comm!.close()).toThrow("closed by the kernel");
  });
});

describe("WidgetOutput", () => {
  function render(view: unknown, models: WidgetState[] = [], closed: string[] = []): string {
    const { link } = page();
    link.reset(models, closed);
    return renderToString(
      <WidgetLinkContext value={link}>
        <WidgetOutput view={view} />
      </WidgetLinkContext>,
    );
  }

  it("reads the model id of a widget view", () => {
    expect(viewedModel({ model_id: "abc", version_major: 2, version_minor: 0 })).toBe("abc");
    expect([viewedModel({}), viewedModel({ model_id: 3 }), viewedModel("abc"), viewedModel(null)]).toEqual([null, null, null, null]);
  });

  it("says that the kernel session is over when the kernel has no such model", () => {
    expect(SESSION_OVER).toBe("This widget's kernel session is over. Run the cell again.");
    const quiet = "This widget&#x27;s kernel session is over. Run the cell again.";
    expect(render({ model_id: "from-a-saved-notebook" })).toContain(quiet);
    expect(render({ model_id: "other" }, [SLIDER])).toContain(quiet);
    expect(render({ no: "model" })).toContain("not a widget view");
    // A live model gets a place on the page: the manager attaches the view there.
    expect(render({ model_id: "slider" }, [SLIDER])).toBe('<div class="out-widget"></div>');
  });

  it("shows nothing for a widget that the kernel closed, such as a progress bar that is not kept", () => {
    expect(render({ model_id: "bar" }, [], ["bar"])).toBe("");
  });
});

describe("base64", () => {
  it("round-trips bytes, also more than one chunk of them", () => {
    const bytes = Uint8Array.from({ length: 100_000 }, (_, index) => index % 251);
    expect(encodeBase64(new Uint8Array([104, 105]))).toBe("aGk=");
    expect([...new Uint8Array(decodeBase64(encodeBase64(bytes)))]).toEqual([...bytes]);
    expect(encodeBase64(new DataView(bytes.buffer, 1, 2))).toBe(encodeBase64(new Uint8Array([1, 2])));
  });
});
