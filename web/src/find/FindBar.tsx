/**
 * The find bar: searches the source of every cell on the page, steps through the matches, and replaces
 * one or all of them.
 *
 * Going to a match opens its cell for editing with the match selected, but the keyboard stays in the
 * bar, so that Enter goes on to the next match. Esc closes the bar and hands the keyboard to that editor.
 */

import "../styles/find.css";
import { ArrowDown, ArrowUp, CaseSensitive, ChevronDown, ChevronRight, type LucideIcon, Regex, WholeWord, X } from "lucide-react";
import { type FocusEvent, type KeyboardEvent, type Ref, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { blockOf, visibleCells } from "../notebook/arms";
import { type UiState, useUiActions } from "../notebook/ui";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { replaceIn, selectIn } from "./editors";
import { clearMatches, paintMatches } from "./pageMarks";
import {
  type Edit,
  type FindOptions,
  type Match,
  type Source,
  applyEdits,
  compile,
  countLabel,
  editorText,
  findMatches,
  neighbour,
  replaceAll,
  replaceOne,
  replacedLabel,
} from "./search";

export interface FindHandle {
  /** Puts the cursor in the search field and selects what is in it. */
  focus(): void;
}

/** The keyboard is in the find bar. */
export function findHasFocus(): boolean {
  return document.activeElement?.closest(".find") instanceof Element;
}

interface FindBarProps {
  ref: Ref<FindHandle>;
  state: NotebookState;
  drafts: Readonly<Record<string, string>>;
  ui: UiState;
  /** The notebook is the one on show: only then are its matches marked on the page. */
  active: boolean;
  onClose(): void;
}

const OPTIONS: { key: keyof FindOptions; label: string; icon: LucideIcon }[] = [
  { key: "matchCase", label: "Match case", icon: CaseSensitive },
  { key: "wholeWord", label: "Whole word", icon: WholeWord },
  { key: "regex", label: "Regular expression", icon: Regex },
];

function same(one: Match, other: Match): boolean {
  return one.cell === other.cell && one.from === other.from && one.to === other.to;
}

/** Enter in a field runs `action`. Not the Enter that ends the composition of an input method. */
function onEnter(action: (shift: boolean) => void): (event: KeyboardEvent<HTMLInputElement>) => void {
  return (event) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    event.preventDefault();
    action(event.shiftKey);
  };
}

/** Always mounted, so that the query is still there when the bar opens again; closed, it renders nothing. */
export function FindBar({ ref, state, drafts, ui, active, onClose }: FindBarProps) {
  const client = useClient();
  const { editors } = client;
  const actions = useUiActions();
  const open = ui.find;
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const [options, setOptions] = useState<FindOptions>({ matchCase: false, wholeWord: false, regex: false });
  const [replacing, setReplacing] = useState(false);
  /** The match that was shown last. */
  const [current, setCurrent] = useState<Match | null>(null);
  /** What the last "Replace all" did. */
  const [report, setReport] = useState<string | null>(null);
  const bar = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  /** What had the focus when the bar was opened. */
  const origin = useRef<HTMLElement | null>(null);

  // The cells on the page. The header of a block of arms is not one of them: it has no source to edit.
  const cells = useMemo(
    () => visibleCells(state.cells, ui.tabs).filter((cell) => blockOf(cell) === null),
    [state.cells, ui.tabs],
  );
  const sources = useMemo(
    () => cells.map((cell) => ({ id: cell.id, text: editorText(drafts[cell.id] ?? cell.source) })),
    [cells, drafts],
  );
  const { search, error } = useMemo(() => compile(query, options), [query, options]);
  const matches = useMemo(() => (open && search !== null ? findMatches(sources, search) : []), [open, sources, search]);
  // The bar is at the match it showed last while that cell is still the selected one: selecting
  // another cell moves the place to go on from. Text that was edited since is no match any more.
  const at = current !== null && current.cell === ui.selected ? current : null;
  const index = at === null ? -1 : matches.findIndex((match) => same(match, at));

  useImperativeHandle(
    ref,
    () => ({
      focus() {
        const active = document.activeElement;
        // Called from outside the bar, this opens it: remember what had the focus, to give it back.
        if (active instanceof HTMLElement && bar.current?.contains(active) !== true) origin.current = active;
        input.current?.focus();
        input.current?.select();
      },
    }),
    [],
  );

  // The open editors mark the matches themselves.
  useEffect(() => {
    editors.show(open ? search : null);
    return () => editors.show(null);
  }, [editors, open, search]);

  // The other cells are marked on the page. After every render: which cells show their source as
  // static text changes with the selection, with the cells themselves and with Claude's proposals.
  // The page has one set of marks: the notebook on show paints it.
  useEffect(() => {
    const page = bar.current?.closest(".app");
    if (!active || matches.length === 0 || page == null) return;
    paintMatches(page, sources, matches);
    return clearMatches;
  });

  /** The text of the cells at this instant. An open editor is asked itself: a selection or an edit
   * there counts from the editor's own text. */
  const liveSources = (): Source[] =>
    cells.map((cell) => ({
      id: cell.id,
      text: editors.of(cell.id)?.state.doc.toString() ?? editorText(client.sourceOf(cell)),
    }));

  /** Goes to a match: its cell opens for editing with the match selected, and the bar keeps the keyboard. */
  const show = (match: Match) => {
    const active = document.activeElement;
    const keeper = active instanceof HTMLElement && bar.current?.contains(active) === true ? active : input.current;
    // Now, not after this event: the editor must be on the page before the match can be selected in it.
    flushSync(() => {
      setCurrent(match);
      actions.edit(match.cell);
    });
    // The editor took the focus when its cell opened. The bar takes it back before the match is
    // selected: an editor that changes while it has the focus tells its cell that typing started.
    keeper?.focus();
    const view = editors.of(match.cell);
    if (view === undefined) throw new Error(`cell '${match.cell}' is open for editing but has no editor`);
    selectIn(view, match);
  };

  const step = (by: 1 | -1) => {
    if (search === null) return;
    const live = liveSources();
    const found = findMatches(live, search);
    // From the match the bar is at. When the query or the text changed under it, from where it
    // started: typing more of a word stays on that word. Else from the top of the selected cell.
    const top = ui.selected === null ? null : { cell: ui.selected, from: 0, to: 0 };
    const from = at === null ? top : found.some((match) => same(match, at)) ? at : { ...at, to: at.from };
    const next = neighbour(found, live.map((source) => source.id), from, by);
    setReport(null);
    if (next !== null) show(next);
  };

  /** Changes a cell's source as typing does: in its editor when one is open, else as a draft that the client sends. */
  const write = (cell: string, edits: readonly Edit[], text: string) => {
    const view = editors.of(cell);
    if (view === undefined) client.editSource(cell, text);
    else replaceIn(view, edits);
  };

  const replaceCurrent = () => {
    if (search === null) return;
    const text = liveSources().find((source) => source.id === at?.cell)?.text;
    const edit = at === null || text === undefined ? null : replaceOne(text, search, at, replacement);
    // Not at a match (none shown yet, or its text changed since): the first press goes to one.
    if (at === null || text === undefined || edit === null) {
      step(1);
      return;
    }
    write(at.cell, [edit], applyEdits(text, [edit]));
    setReport(null);
    // Go on from the end of what was put in.
    const live = liveSources();
    const end = edit.from + edit.insert.length;
    const next = neighbour(findMatches(live, search), live.map((source) => source.id), { cell: at.cell, from: end, to: end }, 1);
    if (next === null) setCurrent(null);
    else show(next);
  };

  const replaceEverywhere = () => {
    if (search === null) return;
    const changes = replaceAll(liveSources(), search, replacement);
    if (changes.length === 0) return;
    for (const change of changes) write(change.cell, change.edits, change.text);
    setCurrent(null);
    setReport(replacedLabel(changes.reduce((sum, change) => sum + change.edits.length, 0), changes.length));
  };

  const close = () => {
    // The keyboard goes to the editor that shows a match, or that the bar was opened from; else to
    // what had the focus before.
    const editor = ui.mode === "edit" && ui.selected !== null ? editors.of(ui.selected) : undefined;
    if (editor !== undefined) editor.focus();
    else if (origin.current?.isConnected === true) origin.current.focus();
    onClose();
  };

  // A cell is open for editing without the focus only while the keyboard is in the bar. When the
  // focus goes elsewhere than into a cell's editor, the notebook is in command mode again.
  const left = (event: FocusEvent<HTMLDivElement>) => {
    const to = event.relatedTarget;
    if (to instanceof Node && (event.currentTarget.contains(to) || editors.contain(to))) return;
    // The window lost the focus, not the bar: the bar has it again when the window comes back.
    if (!document.hasFocus()) return;
    actions.leaveEdit();
  };

  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    close();
  };

  if (!open) return null;
  const none = matches.length === 0;
  return (
    <div ref={bar} className="find" role="search" aria-label="Find and replace in the cells" onKeyDown={onKey} onBlur={left}>
      <div className="find-row">
        <button
          className="icon-btn"
          aria-expanded={replacing}
          aria-label="Replace"
          title={replacing ? "Hide replace" : "Show replace"}
          onClick={() => setReplacing(!replacing)}
        >
          {replacing ? <ChevronDown /> : <ChevronRight />}
        </button>
        <input
          ref={input}
          className="find-input"
          value={query}
          placeholder="Find in the cells"
          aria-label="Find"
          aria-invalid={error !== null}
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => {
            setQuery(event.target.value);
            setReport(null);
          }}
          onKeyDown={onEnter((shift) => step(shift ? -1 : 1))}
        />
        {OPTIONS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            className="icon-btn"
            aria-pressed={options[key]}
            aria-label={label}
            title={label}
            onClick={() => {
              setOptions({ ...options, [key]: !options[key] });
              setReport(null);
            }}
          >
            <Icon />
          </button>
        ))}
        <span className={error === null ? "find-count" : "find-count is-bad"} role="status">
          {error ?? (search === null ? "" : countLabel(matches.length, index))}
        </span>
        <button className="icon-btn" aria-label="Previous match" title="Previous match (⇧↵)" aria-disabled={none} onClick={() => step(-1)}>
          <ArrowUp />
        </button>
        <button className="icon-btn" aria-label="Next match" title="Next match (↵)" aria-disabled={none} onClick={() => step(1)}>
          <ArrowDown />
        </button>
        <button className="icon-btn" aria-label="Close the find bar" title="Close (esc)" onClick={close}>
          <X />
        </button>
      </div>
      {replacing && (
        <div className="find-row find-row--replace">
          <input
            className="find-input"
            value={replacement}
            placeholder="Replace with"
            aria-label="Replace with"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setReplacement(event.target.value)}
            onKeyDown={onEnter(replaceCurrent)}
          />
          <button className="btn btn--sm" aria-disabled={none} onClick={replaceCurrent}>
            Replace
          </button>
          <button className="btn btn--sm" aria-disabled={none} onClick={replaceEverywhere}>
            Replace all
          </button>
          <span className="find-count" role="status">
            {report}
          </span>
        </div>
      )}
    </div>
  );
}
