/**
 * The widget classes Quire can make: those in the page's own bundle, and no others. A widget names the
 * library and the class of its model and of its view. Other front ends fetch a library they do not
 * have from the web; Quire never loads code from a URL into the page, so such a widget gets one line in
 * its place. An anywidget brings its own code: that runs in a sandboxed frame, not in the page.
 */

import * as base from "@jupyter-widgets/base";
import * as controls from "@jupyter-widgets/controls";
import { ANYWIDGET_MODULE, ANYWIDGET_VERSION, AnyModel, AnyView } from "./anywidget/view";
import { SafeHTMLMathView, SafeHTMLView } from "./html";
import { OUTPUT_MODULE, OUTPUT_VERSION, OutputModel, OutputView } from "./output";

interface Library {
  /** The version of the library's widget classes that the bundle holds. */
  version: string;
  /** The release of the Python package that speaks this version. */
  release: string;
  classes: Readonly<Record<string, unknown>>;
}

const LIBRARIES: Readonly<Record<string, Library>> = {
  "@jupyter-widgets/base": { version: base.JUPYTER_WIDGETS_VERSION, release: "ipywidgets 8", classes: base },
  "@jupyter-widgets/controls": {
    version: controls.JUPYTER_CONTROLS_VERSION,
    release: "ipywidgets 8",
    classes: { ...controls, HTMLView: SafeHTMLView, HTMLMathView: SafeHTMLMathView },
  },
  [OUTPUT_MODULE]: { version: OUTPUT_VERSION, release: "ipywidgets 8", classes: { OutputModel, OutputView } },
  // Its classes draw any widget's own code, in a sandboxed frame (widgets/anywidget/view.ts).
  [ANYWIDGET_MODULE]: { version: ANYWIDGET_VERSION, release: "anywidget 0.11", classes: { AnyModel, AnyView } },
};

const KINDS = { model: base.WidgetModel, view: base.WidgetView } as const;

/** A widget cannot be made. The message is the line shown in its place. */
export class WidgetProblem extends Error {}

export function missingLibrary(library: string): string {
  return `This widget needs the library ${library}, which Quire does not include.`;
}

function major(version: string): string | null {
  return /\d+/.exec(version)?.[0] ?? null;
}

/** The class a widget names for its model or for its view. Throws a WidgetProblem when the bundle has none. */
export function widgetClass<K extends keyof typeof KINDS>(
  kind: K,
  library: string,
  name: string | null,
  version: string,
): (typeof KINDS)[K] {
  const bundled = LIBRARIES[library];
  if (bundled === undefined) throw new WidgetProblem(missingLibrary(library));
  // The classes of another major version read other state: drawing them anyway would draw them wrong.
  if (major(version) !== major(bundled.version)) {
    throw new WidgetProblem(
      `This widget is made for version ${version} of ${library}. Quire includes version ${bundled.version}, the one of ${bundled.release}.`,
    );
  }
  if (name === null) throw new WidgetProblem("This widget has nothing to show.");
  // Only a class of the right kind: the name comes from the kernel, and a library exports other things too.
  const found = Object.hasOwn(bundled.classes, name) ? bundled.classes[name] : undefined;
  if (typeof found !== "function" || !(found === KINDS[kind] || found.prototype instanceof KINDS[kind])) {
    throw new WidgetProblem(`${library} ${bundled.version} has no ${kind} named ${name}.`);
  }
  return found as (typeof KINDS)[K];
}
