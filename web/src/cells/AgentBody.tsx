/** An agent cell: a question to Claude, anchored at this place in the notebook, and what came back. */

import { useRef, useState } from "react";
import { PromptText, TurnBody, turnStatusText } from "../agent/TurnBody";
import { CodeEditor } from "../editor/CodeEditor";
import type { MentionData } from "../editor/mentions";
import { Markdown } from "../lib/Markdown";
import { formatTokens } from "../lib/format";
import { useUiActions } from "../notebook/ui";
import type { ContextReport, Turn } from "../protocol/types";
import { flagsOf } from "../sync/ops";
import { useClient } from "../sync/store";
import type { BodyProps } from "./bodies";
import { useCellEditor } from "./useCellEditor";

interface AgentBodyProps extends BodyProps {
  /** The latest turn asked from this cell, if it happened in this session. */
  turn: Turn | undefined;
  report: ContextReport | undefined;
  /** The next cell is an agent cell: the follow-up exists, so no "Reply…" here. */
  hasReply: boolean;
  /** Collapsed: show the question and the start of the answer, one line each. */
  folded: boolean;
  mentions: () => MentionData;
}

/** The first line of an answer as plain text, for a collapsed cell. */
function peekOf(answer: string): string {
  const line = answer.split("\n").find((candidate) => candidate.trim() !== "") ?? "";
  return line.replace(/[*`#>]/g, "").trim();
}

function ContextChip({ turn, report }: { turn: Turn; report: ContextReport | undefined }) {
  const actions = useUiActions();
  if (turn.context_tokens === null) return null;
  const share = report === undefined ? 0 : Math.min(100, (100 * report.tokens) / report.budget);
  return (
    <button className="ctx-chip" aria-label="Show the context sent to Claude" onClick={() => actions.inspect(turn.id)}>
      <span className="bar">
        <i style={{ width: `${share}%` }} />
      </span>
      context · {formatTokens(turn.context_tokens)} tok
    </button>
  );
}

/** A follow-up under an answer. Enter puts it in a new agent cell right below and asks; Claude's session
 * is the same, so it still knows the answer above. */
function Reply({ cellId, mentions }: { cellId: string; mentions: () => MentionData }) {
  const client = useClient();
  const actions = useUiActions();
  const [open, setOpen] = useState(false);
  const text = useRef("");
  if (!open) {
    return (
      <button className="reply-open" onClick={() => setOpen(true)}>
        Reply…
      </button>
    );
  }
  const close = (): boolean => {
    text.current = "";
    setOpen(false);
    return true;
  };
  const send = (): boolean => {
    const prompt = text.current.trim();
    if (prompt === "") return true;
    const id = client.replyBelow(cellId, prompt);
    if (id !== null) actions.select(id);
    return close();
  };
  return (
    <div className="reply">
      <CodeEditor
        flavor="prompt"
        initialText=""
        focusOnMount
        placeholder="Reply to Claude. Enter sends, Esc closes."
        mentions={mentions}
        onChange={(value) => {
          text.current = value;
        }}
        onBlur={() => {
          if (text.current.trim() === "") close();
        }}
        keys={{ Enter: send, Escape: close }}
      />
    </div>
  );
}

export function AgentBody(props: AgentBodyProps) {
  const { cell, source, editing, focusPoint, turn, report, hasReply, folded, mentions } = props;
  const actions = useUiActions();
  const client = useClient();
  const editor = useCellEditor(cell, editing, focusPoint);
  const flags = flagsOf(cell);
  const stored = flags.answer;
  const waiting = turn?.status === "queued" || turn?.status === "running";
  const answered = turn === undefined ? stored !== undefined && stored !== "" : !waiting;
  if (folded) {
    const peek = peekOf(turn?.answer || stored || "");
    return (
      <button
        className="fold"
        aria-label="Expand this question and Claude's answer"
        onClick={() => client.setFlag(cell.id, "collapsed", null)}
      >
        <span className="q">{source.trim() === "" ? "Ask Claude…" : <PromptText text={source} />}</span>
        <span className="a">{peek || (turn === undefined ? "No answer yet" : turnStatusText(turn))}</span>
      </button>
    );
  }
  return (
    <>
      {editing ? (
        <CodeEditor
          flavor="prompt"
          placeholder="Ask Claude about this notebook. @ for a cell, $ for a variable."
          mentions={mentions}
          {...editor}
        />
      ) : (
        <div className="ask" onClick={() => actions.edit(cell.id)}>
          {source.trim() === "" ? <span className="placeholder">Ask Claude…</span> : <PromptText text={source} />}
        </div>
      )}
      {turn !== undefined && (
        <div className="turn-meta">
          <ContextChip turn={turn} report={report} />
          <span>{turnStatusText(turn)}</span>
        </div>
      )}
      {turn !== undefined ? (
        <TurnBody turn={turn} />
      ) : (
        stored !== undefined &&
        stored !== "" && (
          <div className="prose answer">
            <Markdown text={stored} />
          </div>
        )
      )}
      {answered && !hasReply && <Reply cellId={cell.id} mentions={mentions} />}
    </>
  );
}
