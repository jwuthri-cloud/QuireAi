import { useEffect, useState } from "react";
import type { FolderListing } from "./protocol/types";
import { Shell } from "./shell/Shell";
import { Workspace } from "./shell/workspace";

type Boot =
  | { status: "loading" }
  | { status: "ready"; workspace: Workspace }
  | { status: "login" }
  | { status: "error"; message: string };

async function boot(): Promise<Boot> {
  const response = await fetch("/api/files");
  if (response.status === 401) return { status: "login" };
  if (!response.ok) return { status: "error", message: `The server answered ${response.status} ${response.statusText}.` };
  return { status: "ready", workspace: await Workspace.restore((await response.json()) as FolderListing) };
}

/** Lists the served folder, then opens the window with the tabs of the last visit. `/?path=<relative path>` shows that notebook. */
export function App() {
  const [load, setLoad] = useState<Boot>({ status: "loading" });

  useEffect(() => {
    let current = true;
    boot()
      .catch((error: unknown): Boot => ({ status: "error", message: `Cannot reach the Quire server (${String(error)}).` }))
      .then((result) => {
        if (current) setLoad(result);
      });
    return () => {
      current = false;
    };
  }, []);

  if (load.status === "ready") return <Shell workspace={load.workspace} />;
  return (
    <div className="waiting" role="status">
      <span className="wordmark">Quire</span>
      {load.status === "loading" && <p>Opening the folder…</p>}
      {load.status === "login" && (
        <p role="alert">
          This browser is not signed in to the local Quire server. Open the link that <code>quire</code> printed in
          your terminal.
        </p>
      )}
      {load.status === "error" && <p role="alert">{load.message}</p>}
    </div>
  );
}
