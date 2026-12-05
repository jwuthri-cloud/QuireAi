/**
 * A CodeMirror 6 editor. The editor owns its text: the parent seeds it once and afterwards changes it
 * only through the handle (`setText`), so a late React render can never overwrite what the user typed.
 */

import { autocompletion, closeBrackets, closeBracketsKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { markdown } from "@codemirror/lang-markdown";
import { python } from "@codemirror/lang-python";
import { bracketMatching, indentOnInput, indentUnit, syntaxHighlighting } from "@codemirror/language";
import { highlightSelectionMatches } from "@codemirror/search";
import { Annotation, EditorState, type Extension, Prec } from "@codemirror/state";
import { EditorView, drawSelection, highlightSpecialChars, keymap, placeholder } from "@codemirror/view";
import { type Ref, useEffect, useImperativeHandle, useLayoutEffect, useRef } from "react";
import { quireHighlighter } from "./highlight";
import { type KernelHelp, kernelHelp } from "./kernelHelp";
import { type MentionData, mentionCompletion, mentionMarks } from "./mentions";

/** "plain": text with no highlighting, for the text files that are neither Python nor Markdown. */
export type EditorFlavor = "python" | "markdown" | "prompt" | "plain";

export interface Point {
  x: number;
  y: number;
}

export interface EditorHandle {
  /** Replaces the text from outside (the server changed the cell). No `onChange` follows. */
  setText(text: string): void;
  focus(): void;
  blur(): void;
}

export interface EditorProps {
  ref?: Ref<EditorHandle>;
  flavor: EditorFlavor;
  initialText: string;
  /** Take the focus when mounted; with a point, put the cursor at that screen position. */
  focusOnMount?: boolean | Point;
  placeholder?: string;
  /** Prompt editors: what `@` and `$` complete to. */
  mentions?: () => MentionData;
  /** Code editors: completion and docs from the live kernel, on top of the editor's own completion. */
  kernel?: KernelHelp;
  onChange(text: string): void;
  onFocus?(): void;
  onBlur?(): void;
  /** Extra keys by CodeMirror key name ("Shift-Enter", "Escape"). Return true when the key is handled. */
  keys?: Readonly<Record<string, () => boolean>>;
  /** More CodeMirror extensions, read once when the editor mounts. */
  extensions?: Extension;
}

const External = Annotation.define<true>();
const NO_MENTIONS: MentionData = { cells: [], variables: [] };

function flavorExtensions(
  flavor: EditorFlavor,
  mentions: () => MentionData,
  kernel: () => KernelHelp | null,
): Extension[] {
  switch (flavor) {
    case "python":
      return [
        python(),
        indentUnit.of("    "),
        indentOnInput(),
        bracketMatching(),
        closeBrackets(),
        highlightSelectionMatches(),
        kernelHelp(kernel),
        keymap.of([...closeBracketsKeymap, indentWithTab]),
      ];
    case "markdown":
      return [markdown(), EditorView.lineWrapping];
    case "prompt":
      return [EditorView.lineWrapping, mentionMarks, autocompletion({ override: [mentionCompletion(mentions)] })];
    case "plain":
      return [];
  }
}

export function CodeEditor(props: EditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const latest = useRef(props);
  useLayoutEffect(() => {
    latest.current = props;
  });

  useEffect(() => {
    const first = latest.current;
    const userKeys = Object.keys(first.keys ?? {}).map((key) => ({
      key,
      run: () => latest.current.keys?.[key]?.() ?? false,
    }));
    const editor = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: first.initialText,
        extensions: [
          history(),
          drawSelection(),
          highlightSpecialChars(),
          syntaxHighlighting(quireHighlighter),
          EditorView.editorAttributes.of({ class: `cm-quire cm-quire--${first.flavor}` }),
          first.placeholder === undefined ? [] : placeholder(first.placeholder),
          ...flavorExtensions(
            first.flavor,
            () => latest.current.mentions?.() ?? NO_MENTIONS,
            () => latest.current.kernel ?? null,
          ),
          first.extensions ?? [],
          // Same precedence as the completion keymap but later in the list: Enter and Escape reach
          // these only when no completion list is open.
          Prec.highest(keymap.of(userKeys)),
          keymap.of([...defaultKeymap, ...historyKeymap]),
          EditorView.updateListener.of((update) => {
            if (update.docChanged && !update.transactions.some((tr) => tr.annotation(External))) {
              latest.current.onChange(update.state.doc.toString());
            }
            if (update.focusChanged) {
              if (update.view.hasFocus) latest.current.onFocus?.();
              else latest.current.onBlur?.();
            }
          }),
        ],
      }),
    });
    view.current = editor;
    const focus = first.focusOnMount;
    if (focus !== undefined && focus !== false) {
      editor.focus();
      const at = focus === true ? editor.state.doc.length : editor.posAtCoords(focus);
      if (at !== null) editor.dispatch({ selection: { anchor: at } });
    }
    return () => {
      editor.destroy();
      view.current = null;
    };
  }, []);

  useImperativeHandle(
    props.ref,
    () => ({
      setText(text) {
        const editor = view.current;
        if (editor === null || editor.state.doc.toString() === text) return;
        editor.dispatch({
          changes: { from: 0, to: editor.state.doc.length, insert: text },
          annotations: External.of(true),
        });
      },
      focus: () => view.current?.focus(),
      blur: () => view.current?.contentDOM.blur(),
    }),
    [],
  );

  return <div className="editor" ref={host} />;
}
