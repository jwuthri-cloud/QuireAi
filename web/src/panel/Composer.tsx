/** The side panel's message box, with what Claude may do and which model answers.
 * Enter sends; Shift+Enter makes a new line; Shift+Tab switches the mode; `/clear` starts a new chat.
 * Images and text files go with a message: the paperclip, a paste, or a drop on the box. */

import { ArrowUp, Paperclip, Square } from "lucide-react";
import { type RefObject, useRef, useState } from "react";
import { CodeEditor, type EditorHandle } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { type Draft, readAttachment } from "../lib/attachments";
import type { AgentState, PermissionMode } from "../protocol/types";
import { useClient } from "../sync/store";
import { FileChip } from "./FileChip";

const MODES: { mode: PermissionMode; label: string; title: string }[] = [
  { mode: "read", label: "Read", title: "Claude may read cells, outputs and variables. No edits, no runs." },
  { mode: "ask", label: "Ask", title: "Claude asks before it runs code. You keep or undo its edits." },
  { mode: "auto", label: "Auto", title: "Claude edits and runs without asking. You can undo its edits." },
];

/** Names the `claude` command resolves itself; "" is the default of the user's Claude Code. */
const MODELS: { value: string; label: string }[] = [
  { value: "", label: "Default model" },
  { value: "fable", label: "Fable" },
  { value: "opus", label: "Opus" },
  { value: "sonnet", label: "Sonnet" },
  { value: "haiku", label: "Haiku" },
];

interface ComposerProps {
  agent: AgentState;
  /** The page keeps this handle to focus the composer from a shortcut. */
  editor: RefObject<EditorHandle | null>;
  mentions: () => MentionData;
}

export function Composer({ agent, editor, mentions }: ComposerProps) {
  const client = useClient();
  const text = useRef("");
  const [empty, setEmpty] = useState(true);
  const [files, setFiles] = useState<Draft[]>([]);
  const held = useRef<Draft[]>([]); // the same list, for `attach`, which reads files one after the other
  const picker = useRef<HTMLInputElement>(null);

  const hold = (next: Draft[]) => {
    held.current = next;
    setFiles(next);
  };

  const attach = async (picked: File[]) => {
    for (const file of picked) {
      const read = await readAttachment(file, held.current);
      if (typeof read === "string") client.notify("error", read);
      else hold([...held.current, read]);
    }
  };
  const choice = agent.model_choice ?? "";
  // A model given with `quire --model` may be none of the names above: list it too.
  const models = MODELS.some((model) => model.value === choice) ? MODELS : [...MODELS, { value: choice, label: choice }];

  const send = (): boolean => {
    const prompt = text.current.trim();
    if (prompt === "" || !agent.available) return true;
    if (prompt === "/clear") client.newChat();
    else {
      client.askFromPanel(
        prompt,
        held.current.map(({ name, media_type, data }) => ({ name, media_type, data })),
      );
      hold([]);
    }
    text.current = "";
    setEmpty(true);
    editor.current?.setText("");
    return true;
  };

  const nextMode = (): boolean => {
    const index = MODES.findIndex(({ mode }) => mode === agent.mode);
    client.setMode(MODES[(index + 1) % MODES.length]!.mode);
    return true;
  };

  return (
    <div
      className={agent.available ? "composer" : "composer is-off"}
      // Capture: files are taken here before the editor sees the event. Pasted or dropped text goes on to it.
      onPasteCapture={(event) => {
        const pasted = [...event.clipboardData.files];
        if (pasted.length === 0) return;
        event.preventDefault();
        event.stopPropagation();
        void attach(pasted);
      }}
      onDragOver={(event) => {
        if (event.dataTransfer.types.includes("Files")) event.preventDefault();
      }}
      onDropCapture={(event) => {
        const dropped = [...event.dataTransfer.files];
        if (dropped.length === 0) return;
        event.preventDefault();
        event.stopPropagation();
        void attach(dropped);
      }}
    >
      <CodeEditor
        ref={editor}
        flavor="prompt"
        initialText=""
        placeholder={agent.available ? "Ask about this notebook. @ cell, $ variable" : "Claude is not available"}
        mentions={mentions}
        onChange={(value) => {
          text.current = value;
          setEmpty(value.trim() === "");
        }}
        keys={{
          Enter: send,
          "Shift-Tab": nextMode,
          Escape: () => {
            editor.current?.blur();
            return true;
          },
        }}
      />
      {files.length > 0 && (
        <div className="files">
          {files.map((file) => (
            <FileChip
              key={file.id}
              name={file.name}
              mediaType={file.media_type}
              size={file.size}
              preview={file.data}
              onRemove={() => hold(held.current.filter((other) => other.id !== file.id))}
            />
          ))}
        </div>
      )}
      <div className="bar">
        <div className="seg" role="group" aria-label="What Claude may do (Shift+Tab switches)">
          {MODES.map(({ mode, label, title }) => (
            <button key={mode} title={title} aria-pressed={agent.mode === mode} onClick={() => client.setMode(mode)}>
              {label}
            </button>
          ))}
        </div>
        <select
          className="model-pick"
          aria-label="Claude model"
          title="The model that answers, from the next question on. The conversation stays."
          value={choice}
          disabled={agent.busy || !agent.available}
          onChange={(event) => client.setModel(event.target.value === "" ? null : event.target.value)}
        >
          {models.map((model) => (
            <option key={model.value} value={model.value}>
              {model.label}
            </option>
          ))}
        </select>
        <span className="grow" />
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          onChange={(event) => {
            void attach([...(event.target.files ?? [])]);
            event.target.value = ""; // so the same file can be picked again
          }}
        />
        <button
          className="icon-btn"
          aria-label="Attach images or text files"
          title="Attach images or text files. You can also paste or drop them here."
          disabled={!agent.available}
          onClick={() => picker.current?.click()}
        >
          <Paperclip />
        </button>
        {agent.busy ? (
          <button className="send" aria-label="Stop Claude" onClick={() => client.interruptAgent()}>
            <Square />
          </button>
        ) : (
          <button className="send" aria-label="Send" disabled={empty || !agent.available} onClick={send}>
            <ArrowUp />
          </button>
        )}
      </div>
    </div>
  );
}
