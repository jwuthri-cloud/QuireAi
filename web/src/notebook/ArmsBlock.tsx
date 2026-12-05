/** A block of arms: one tab per arm and, under the open tab, what that arm did and its cells. */

import { type ReactNode, useState } from "react";
import { TurnBody } from "../agent/TurnBody";
import { Markdown } from "../lib/Markdown";
import { formatSeconds, plural } from "../lib/format";
import type { ArmInfo, Turn } from "../protocol/types";
import { useClient } from "../sync/store";
import { ArmScope, type BlockRow, armKey, armName } from "./arms";
import { useUiActions } from "./ui";

interface ArmsBlockProps {
  row: BlockRow;
  /** 1-based place of the block in the notebook: `@3` in a prompt means the block at position 3. */
  position: number;
  /** The arm whose tab is open. */
  open: string;
  /** The work of the arms that started since Quire started, by arm key. */
  turns: ReadonlyMap<string, Turn>;
  /** The arms whose variables are in the kernel, as arm keys. */
  live: readonly string[];
  selected: boolean;
  /** The cells of the open arm, with the seams to add more. */
  children: ReactNode;
}

const MAX_ARMS = 4; // as the server's doc/arms.py

type State = "working" | ArmInfo["status"];

function stateOf(arm: ArmInfo, turn: Turn | undefined): State {
  if (turn !== undefined && (turn.status === "running" || turn.status === "queued")) return "working";
  // An arm that the file calls running but has no work in this session was cut short.
  return arm.status === "running" ? "stopped" : arm.status;
}

const DOT: Record<State, string> = {
  working: "dot dot--busy",
  done: "dot dot--live",
  error: "dot dot--bad",
  stopped: "dot",
  running: "dot",
};

/** A name that turns into a text box on double-click: Enter or leaving the box keeps it, Escape drops it. */
function Rename({ name, label, onRename }: { name: string; label: string; onRename(title: string): void }) {
  const [editing, setEditing] = useState(false);
  if (!editing) {
    return (
      <span title="Double-click to rename" onDoubleClick={() => setEditing(true)}>
        {name}
      </span>
    );
  }
  const done = (input: HTMLInputElement, keep: boolean) => {
    const title = input.value.trim();
    setEditing(false);
    if (keep && title !== "" && title !== name) onRename(title);
  };
  return (
    <input
      className="arms-rename"
      aria-label={label}
      defaultValue={name}
      autoFocus
      onFocus={(event) => event.currentTarget.select()}
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        event.stopPropagation(); // the notebook's single-key commands must not fire while typing
        if (event.key === "Enter") done(event.currentTarget, true);
        if (event.key === "Escape") done(event.currentTarget, false);
      }}
      onBlur={(event) => done(event.currentTarget, true)}
    />
  );
}

function stateText(state: State, turn: Turn | undefined): string {
  if (state === "working") return "working…";
  if (state === "error") return "failed";
  if (state === "done" && turn?.seconds != null) return `done in ${formatSeconds(turn.seconds)}`;
  return state;
}

export function ArmsBlock({ row, position, open, turns, live, selected, children }: ArmsBlockProps) {
  const client = useClient();
  const actions = useUiActions();
  const [discarding, setDiscarding] = useState(false);
  const { block, header } = row;
  const arm = block.arms.find((entry) => entry.id === open) ?? block.arms[0]!;
  const ref = { group: block.id, id: arm.id };
  const turn = turns.get(armKey(ref));
  const state = stateOf(arm, turn);
  const anyWorking = block.arms.some((entry) => stateOf(entry, turns.get(armKey({ group: block.id, id: entry.id }))) === "working");
  const count = row.cells[arm.id]?.length ?? 0;
  const panel = `arms-${block.id}-panel`;
  // A block the user made by hand has no agent: no instruction, no state, no verdict, no turn.
  const manual = block.arms.every((entry) => entry.instruction === "");
  return (
    <section
      className={selected ? "arms is-selected" : "arms"}
      data-cell={header.id}
      aria-label={`Arms: ${block.goal}`}
      // A click on the block itself selects it; a click in one of its cells selects that cell.
      onMouseDown={(event) => {
        if (!selected && (event.target as Element).closest(".cell") === null) actions.select(header.id);
      }}
    >
      <span className="cell-pos" title={`Block ${position}. In a question to Claude, @${position} points at all of it.`}>
        @{position}
      </span>
      <div className="arms-mark">✦</div>
      <div className="arms-head">
        <span className="arms-kicker">{plural(block.arms.length, "arm")}</span>
        <span className="arms-goal">
          <Rename name={block.goal} label="Name of the block" onRename={(title) => client.renameArms(block.id, null, title)} />
        </span>
        <span className="grow" />
        {anyWorking && (
          <button className="btn btn--sm btn--ghost" onClick={() => client.arms("stop", block.id)}>
            Stop all
          </button>
        )}
        {discarding ? (
          <>
            <button className="btn btn--sm btn--primary" onClick={() => client.arms("discard", block.id)}>
              Discard {plural(block.arms.length, "arm")}
            </button>
            <button className="btn btn--sm btn--ghost" onClick={() => setDiscarding(false)}>
              Cancel
            </button>
          </>
        ) : (
          <button
            className="btn btn--sm btn--ghost"
            title="Removes every arm: its cells and its variables"
            onClick={() => setDiscarding(true)}
          >
            Discard all
          </button>
        )}
      </div>
      <div className="arms-tabs" role="tablist" aria-label="Arms">
        {block.arms.map((entry) => {
          const key = armKey({ group: block.id, id: entry.id });
          return (
            <button
              key={entry.id}
              role="tab"
              className="arms-tab"
              aria-selected={entry.id === arm.id}
              aria-controls={panel}
              onClick={() => {
                actions.showTab(block.id, entry.id);
                actions.select(header.id);
              }}
            >
              {!manual && <span className={DOT[stateOf(entry, turns.get(key))]} />}
              <span className="arms-letter">{entry.id.toUpperCase()}</span>
              <Rename
                name={entry.title}
                label={`Name of arm ${entry.id.toUpperCase()}`}
                onRename={(title) => client.renameArms(block.id, entry.id, title)}
              />
            </button>
          );
        })}
        {manual && block.arms.length < MAX_ARMS && (
          <button className="arms-tab" title="Adds an empty arm" onClick={() => client.addArm(block.id)}>
            + Arm
          </button>
        )}
      </div>
      <div className="arms-panel" id={panel} role="tabpanel" aria-label={`Arm ${armName(arm)}`}>
        <div className="arms-line">
          <span>
            {manual ? "" : `${stateText(state, turn)} · `}
            {plural(count, "cell")}
          </span>
          <span className="grow" />
          {state === "working" ? (
            <button className="btn btn--sm btn--ghost" onClick={() => client.arms("stop", block.id, arm.id)}>
              Stop
            </button>
          ) : (
            <button
              className="btn btn--sm"
              title="Its cells and variables become the notebook's. The other arms are removed."
              onClick={() => client.arms("keep", block.id, arm.id)}
            >
              Keep this arm
            </button>
          )}
        </div>
        {arm.instruction !== "" && <p className="arms-task">{arm.instruction}</p>}
        {arm.leaked.length > 0 && (
          <p className="arms-note arms-note--warn">
            Changed in place in the main notebook: {arm.leaked.join(", ")}. Objects are shared with the arms, so
            the notebook has this change already.
          </p>
        )}
        {state !== "working" && !live.includes(armKey(ref)) && (
          <p className="arms-note">
            This arm’s variables are gone (the kernel was restarted since). Keeping it keeps its cells only.
          </p>
        )}
        {turn !== undefined ? (
          <TurnBody turn={turn} />
        ) : (
          arm.verdict !== "" && (
            <div className="prose answer">
              <Markdown text={arm.verdict} />
            </div>
          )
        )}
        <ArmScope.Provider value={ref}>{children}</ArmScope.Provider>
      </div>
    </section>
  );
}
