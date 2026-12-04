/** Claude's system prompt, to read and to change. After a saved change each chat goes on in a new Claude session. */

import { X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useUiActions } from "../notebook/ui";
import { estimateTokens, readPrompt, type SystemPrompt, savePrompt } from "./systemPrompt";

function reason(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function PromptEditor() {
  const actions = useUiActions();
  const [saved, setSaved] = useState<SystemPrompt | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    let live = true;
    readPrompt().then(
      (prompt) => {
        if (!live) return;
        setSaved(prompt);
        setDraft(prompt.text);
      },
      (error: unknown) => live && setProblem(reason(error)),
    );
    return () => {
      live = false;
    };
  }, []);

  const changed = saved !== null && draft !== saved.text;
  const canSave = changed && !saving && draft.trim() !== "";
  // A click beside the dialog or Escape must not throw typed text away: with a change, only Discard closes.
  const closeIfSafe = () => {
    if (!changed) actions.setPromptEditor(false);
  };

  const save = async () => {
    if (!canSave) return;
    setSaving(true);
    setProblem(null);
    try {
      const prompt = await savePrompt(draft);
      setSaved(prompt);
      setDraft(prompt.text);
      setNote(`Saved. Claude uses ${prompt.custom ? "your prompt" : "the built-in prompt"} from your next question.`);
      box.current?.focus();
    } catch (error) {
      setProblem(reason(error));
    } finally {
      setSaving(false);
    }
  };

  // On the document, so the keys work wherever the focus is, and before the notebook's own shortcuts.
  const live = useRef({ closeIfSafe, save });
  useLayoutEffect(() => {
    live.current = { closeIfSafe, save };
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        live.current.closeIfSafe();
      } else if (event.key.toLowerCase() === "s" && (event.metaKey || event.ctrlKey)) {
        // Here the save shortcut saves the prompt, not the notebook.
        event.preventDefault();
        event.stopPropagation();
        void live.current.save();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);

  return (
    <div className="prompt-backdrop" onMouseDown={closeIfSafe}>
      <div
        className="prompt-editor"
        role="dialog"
        aria-label="Claude's system prompt"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header>
          <h2>Claude's system prompt</h2>
          {saved !== null && <span className="pill">{saved.custom ? "Yours" : "Built-in"}</span>}
          <span className="grow" />
          <button
            className="icon-btn"
            aria-label="Close"
            title={changed ? "Save or discard your changes first" : "Close"}
            disabled={changed}
            onClick={closeIfSafe}
          >
            <X />
          </button>
        </header>
        <p className="prompt-about">
          Claude gets this text in every chat, in every notebook on this computer. The cells and the variables are
          not in it: Quire sends them with each question. After a change, each chat goes on in a fresh Claude
          session: Claude gets the notebook again, but not the earlier talk.
        </p>
        {saved === null ? (
          <p className={problem === null ? "panel-note" : "panel-note panel-note--bad"}>{problem ?? "Loading…"}</p>
        ) : (
          <>
            <textarea
              ref={box}
              autoFocus
              spellCheck={false}
              aria-label="System prompt"
              value={draft}
              onChange={(event) => {
                setDraft(event.target.value);
                setNote(null);
              }}
            />
            <footer>
              <span className={problem === null ? "prompt-state" : "prompt-state is-bad"}>
                {problem ??
                  note ??
                  `About ${estimateTokens(draft).toLocaleString()} tokens · ${draft.length.toLocaleString()} characters${changed ? " · not saved" : ""}`}
              </span>
              <button
                className="btn btn--ghost"
                disabled={draft === saved.builtin}
                title="Puts Quire's own prompt in the box. Nothing changes until you save."
                onClick={() => {
                  setDraft(saved.builtin);
                  setNote(null);
                }}
              >
                Use built-in text
              </button>
              {changed && (
                <button className="btn" onClick={() => actions.setPromptEditor(false)}>
                  Discard
                </button>
              )}
              <button className="btn btn--primary" disabled={!canSave} onClick={() => void save()}>
                {saving ? "Saving…" : "Save"}
              </button>
            </footer>
          </>
        )}
      </div>
    </div>
  );
}
