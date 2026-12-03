/** The docked Claude panel: the chats of this notebook, the timeline of the open one (cells and panel
 * share it) and the composer. */

import { SquarePen } from "lucide-react";
import { type RefObject, useEffect, useRef } from "react";
import { PromptText, TurnBody, turnStatusText } from "../agent/TurnBody";
import type { EditorHandle } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { type UiState, useUiActions } from "../notebook/ui";
import type { AgentState, ContextReport, Turn } from "../protocol/types";
import type { NotebookState } from "../sync/reducer";
import { useClient } from "../sync/store";
import { ChatMenu } from "./ChatMenu";
import { Composer } from "./Composer";
import { FileChip } from "./FileChip";
import { Inspector } from "./Inspector";

function sessionLine(agent: AgentState): string {
  const parts = [agent.model];
  if (agent.login === "none") parts.push("Claude Code sign-in");
  else if (agent.login !== null) parts.push(`key: ${agent.login}`);
  parts.push(agent.session_turns === 0 ? "new session" : `turn ${agent.session_turns} of this session`);
  return parts.filter((part) => part !== null).join(" · ");
}

function WindowPill({ agent }: { agent: AgentState }) {
  if (agent.context_used === null || agent.context_max === null) return null;
  const share = Math.round((100 * agent.context_used) / agent.context_max);
  return (
    <span className="pill" title={`Claude's context window is ${share}% full`}>
      {share}%
    </span>
  );
}

interface TurnItemProps {
  turn: Turn;
  /** 1-based position of the asking cell, when it still exists. */
  cellPosition: number | null;
  report: ContextReport | undefined;
  inspected: boolean;
}

function CellTurn({ turn, cellPosition, report, inspected }: TurnItemProps) {
  const actions = useUiActions();
  return (
    <>
      <button className="turn-link" onClick={() => actions.select(turn.cell)} disabled={cellPosition === null}>
        <span className="where">✦ {cellPosition === null ? "deleted cell" : `cell ${cellPosition}`}</span>
        <span className="q">{turn.prompt}</span>
        <span className="n">{turnStatusText(turn)}</span>
      </button>
      {inspected && report !== undefined && <Inspector report={report} usage={turn.usage} startOpen />}
    </>
  );
}

function PanelTurn({ turn, report, inspected }: TurnItemProps) {
  return (
    <>
      <div className="msg-user">
        <PromptText text={turn.prompt} />
        {turn.attachments.length > 0 && (
          <div className="files">
            {turn.attachments.map((file, index) => (
              <FileChip key={index} name={file.name} mediaType={file.media_type} size={file.size} />
            ))}
          </div>
        )}
      </div>
      {report !== undefined && <Inspector report={report} usage={turn.usage} startOpen={inspected} />}
      <div className="msg-claude">
        <TurnBody turn={turn} />
      </div>
    </>
  );
}

interface PanelProps {
  state: NotebookState;
  ui: UiState;
  composer: RefObject<EditorHandle | null>;
  mentions: () => MentionData;
}

export function Panel({ state, ui, composer, mentions }: PanelProps) {
  const { agent, turns } = state;
  const client = useClient();
  const timeline = useRef<HTMLDivElement>(null);
  const pinnedToEnd = useRef(true);

  // Follow the stream while the reader is at the end; stay put once they scroll up.
  useEffect(() => {
    const list = timeline.current;
    if (list !== null && pinnedToEnd.current) list.scrollTop = list.scrollHeight;
  }, [turns]);

  const positions = new Map(state.cells.map((cell, index) => [cell.id, index + 1]));
  return (
    <aside className="panel" aria-label="Claude">
      <div className="panel-head">
        <span className="spark">✦</span>
        <span className="title">Claude</span>
        <ChatMenu agent={agent} session={sessionLine(agent)} />
        {agent.login !== null && agent.login !== "none" && (
          <span className="pill pill--warn" title="Claude runs on an API key, not on Claude Code's own sign-in">
            key: {agent.login}
          </span>
        )}
        <WindowPill agent={agent} />
        <button
          className="icon-btn"
          aria-label="New chat"
          title="New chat. This one stays in the list. Same as /clear."
          disabled={agent.busy || !agent.available || turns.length === 0}
          onClick={() => client.newChat()}
        >
          <SquarePen />
        </button>
      </div>
      <div
        className="timeline"
        ref={timeline}
        onScroll={(event) => {
          const list = event.currentTarget;
          pinnedToEnd.current = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
        }}
      >
        {!agent.available && (
          <p className="panel-note panel-note--bad">{agent.reason ?? "Claude is not available."}</p>
        )}
        {agent.available && turns.length === 0 && (
          <p className="panel-note">
            Ask about this notebook here, or add an “Ask Claude” cell. Both use one session: Claude sees the
            cells, their outputs and the kernel’s variables.
          </p>
        )}
        {turns.map((turn) => {
          const item = {
            turn,
            cellPosition: turn.cell === null ? null : (positions.get(turn.cell) ?? null),
            report: state.reports[turn.id],
            inspected: ui.inspector === turn.id,
          };
          return turn.cell === null ? <PanelTurn key={turn.id} {...item} /> : <CellTurn key={turn.id} {...item} />;
        })}
      </div>
      <Composer agent={agent} editor={composer} mentions={mentions} />
    </aside>
  );
}
