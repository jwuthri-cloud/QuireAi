/**
 * How a file that is not a notebook is shown: text in the editor, an image as a picture, anything else
 * as one line. Text is only ever shown as text: never drawn as HTML, and Markdown is not rendered.
 */

import { highlightActiveLineGutter, lineNumbers, EditorView } from "@codemirror/view";
import { EditorState } from "@codemirror/state";
import { useEffect, useMemo, useRef, useState } from "react";
import { CodeEditor, type EditorHandle } from "../editor/CodeEditor";
import { type FileDocument, type FileView, rawUrl } from "./fileDocument";
import { type FileInfo, flavorOf, formatBytes } from "./fileKinds";

/**
 * The editor of a text file. It takes the text again each time the file is read from disk. `crlf`: the
 * file's lines end with "\r\n", and the editor writes them back so (read once: the page remounts it).
 */
export function TextView({ file, view, crlf }: { file: FileDocument; view: FileView; crlf: boolean }) {
  const editor = useRef<EditorHandle>(null);
  const { reads } = view;
  useEffect(() => {
    editor.current?.setText(file.getView().text ?? "");
  }, [file, reads]);
  const extensions = useMemo(
    () => [
      lineNumbers(),
      highlightActiveLineGutter(),
      EditorView.contentAttributes.of({ "aria-label": `Text of ${file.path}` }),
      crlf ? EditorState.lineSeparator.of("\r\n") : [],
    ],
    [file, crlf],
  );
  return (
    <div className="file-text">
      <CodeEditor
        ref={editor}
        flavor={flavorOf(file.path)}
        initialText={view.text ?? ""}
        extensions={extensions}
        onChange={(text) => file.edit(text)}
      />
    </div>
  );
}

/** An image, fitted to the page, with its size in bytes and in pixels. */
export function ImageView({ info }: { info: FileInfo }) {
  const [pixels, setPixels] = useState<{ width: number; height: number } | null>(null);
  const [failed, setFailed] = useState(false);
  const size = pixels === null || pixels.width === 0 ? null : `${pixels.width} × ${pixels.height} px`;
  return (
    <figure className="file-image">
      {failed ? (
        <p className="file-message" role="alert">
          The browser cannot draw this image.
        </p>
      ) : (
        <img
          src={rawUrl(info.path, info.version)}
          alt={info.path}
          onLoad={(event) => setPixels({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })}
          onError={() => setFailed(true)}
        />
      )}
      <figcaption>{size === null ? formatBytes(info.size) : `${formatBytes(info.size)} · ${size}`}</figcaption>
    </figure>
  );
}

/** A file Quire does not show: a binary file, or text too large to open. */
export function NoView({ info }: { info: FileInfo }) {
  const why = info.too_large ? ": it is too large to open as text" : "";
  return (
    <p className="file-message">
      Quire cannot show this file here{why}. Size: {formatBytes(info.size)}.
    </p>
  );
}
