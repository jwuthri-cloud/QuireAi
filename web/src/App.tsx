import { NotebookPage } from "./notebook/NotebookPage";
import { StartPage } from "./start/StartPage";

/** `/` lists the notebooks; `/?path=<relative path>` opens one. */
export function App() {
  const path = new URLSearchParams(location.search).get("path");
  return path === null ? <StartPage /> : <NotebookPage path={path} />;
}
