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
        <span className="arms-goal">{block.goal}</span>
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
              <span className={DOT[stateOf(entry, turns.get(key))]} />
              <span className="arms-letter">{entry.id.toUpperCase()}</span>
              {entry.title}
            </button>
          );
        })}
      </div>
      <div className="arms-panel" id={panel} role="tabpanel" aria-label={`Arm ${armName(arm)}`}>
        <div className="arms-line">
          <span>
            {stateText(state, turn)} · {plural(count, "cell")}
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
        <p className="arms-task">{arm.instruction}</p>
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
