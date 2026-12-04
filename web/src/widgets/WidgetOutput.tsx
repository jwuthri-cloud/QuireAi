/**
 * A widget of the kernel, shown as an output (`application/vnd.jupyter.widget-view+json`).
 *
 * The output only names a model. The model lives in the kernel: when the kernel has none with that
 * name (a notebook read from disk, a restarted kernel), there is nothing to draw, and one line says so.
 */

import { useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useWidgetLink } from "./context";
import { SESSION_OVER, type WidgetLink } from "./link";

/** The id of the model that a widget view output shows, or null when the output is not one. */
export function viewedModel(view: unknown): string | null {
  if (typeof view !== "object" || view === null || !("model_id" in view)) return null;
  return typeof view.model_id === "string" ? view.model_id : null;
}

function LiveWidget({ link, modelId }: { link: WidgetLink; modelId: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [problem, setProblem] = useState<string | null>(null);

  // A layout effect: its cleanup runs while `host` is still on the page, so the view leaves it in order.
  useLayoutEffect(() => {
    const place = host.current;
    if (place === null) return;
    let shown: { dispose(): void } | null = null;
    let gone = false;
    link
      .manager()
      .then((manager) => manager.display(modelId, place))
      .then(
        (view) => {
          if (gone) view.dispose();
          else shown = view;
        },
        (error: unknown) => {
          if (!gone) setProblem(error instanceof Error ? error.message : String(error));
        },
      );
    return () => {
      gone = true;
      shown?.dispose();
    };
  }, [link, modelId]);

  if (problem !== null) return <pre className="out-stream out-note">This widget could not be shown: {problem}</pre>;
  return <div ref={host} className="out-widget" />;
}

export function WidgetOutput({ view }: { view: unknown }) {
  const link = useWidgetLink();
  const modelId = viewedModel(view);
  const read = () => (modelId === null ? null : link.standing(modelId));
  const standing = useSyncExternalStore(link.subscribe, read, read);
  if (modelId === null) return <pre className="out-stream out-note">This output is malformed: not a widget view.</pre>;
  if (standing === null) return <pre className="out-stream out-note">{SESSION_OVER}</pre>;
  // The kernel closed the widget (a progress bar that is not kept when it is done): nothing is left of it.
  if (standing === "closed") return null;
  // A new snapshot makes the models anew: the view of the old model is gone, so this one is made again.
  return <LiveWidget key={standing} link={link} modelId={modelId} />;
}
