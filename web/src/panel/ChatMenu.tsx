/** The chats of this notebook: the open one names the button; the menu opens an earlier one or a new one. */

import { ChevronDown, ScrollText, SquarePen } from "lucide-react";
import { useRef, useState } from "react";
import { formatAgo, plural } from "../lib/format";
import { useDismiss } from "../lib/useDismiss";
import { useUiActions } from "../notebook/ui";
import type { AgentState } from "../protocol/types";
import { useClient } from "../sync/store";

interface ChatMenuProps {
  agent: AgentState;
  /** Model, login and place in the Claude session: shown under the list. */
  session: string;
}

export function ChatMenu({ agent, session }: ChatMenuProps) {
  const client = useClient();
  const actions = useUiActions();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useDismiss(open, setOpen, root);

  const current = agent.chats.find((chat) => chat.id === agent.chat);
  const asked = agent.chats.filter((chat) => chat.turns > 0).sort((a, b) => b.updated_at - a.updated_at);
  const act = (action: () => void) => {
    setOpen(false);
    action();
  };

  return (
    <div className="chat-menu-anchor" ref={root}>
      <button
        className="chat-pick"
        aria-haspopup="menu"
        aria-expanded={open}
        title={`Chats about this notebook · ${session}`}
        onClick={() => setOpen(!open)}
      >
        <span className="name">{current?.title || "New chat"}</span>
        <ChevronDown />
      </button>
      {open && (
        <div className="menu chat-menu" role="menu">
          <button role="menuitem" className="chat-new" disabled={agent.busy} onClick={() => act(() => client.newChat())}>
            <SquarePen />
            New chat
          </button>
          {asked.map((chat) => (
            <button
              key={chat.id}
              role="menuitem"
              className="chat-row"
              aria-current={chat.id === agent.chat}
              disabled={agent.busy && chat.id !== agent.chat}
              onClick={() => act(() => client.openChat(chat.id))}
            >
              <span className="name">{chat.title}</span>
              <span className="meta">
                {formatAgo(chat.updated_at)} · {plural(chat.turns, "question")}
              </span>
            </button>
          ))}
          {asked.length === 0 && <p className="chat-note">No chats yet. Ask something below.</p>}
          {agent.busy && <p className="chat-note">Claude is working: other chats open after this turn.</p>}
          <button role="menuitem" className="chat-new" onClick={() => act(() => actions.setPromptEditor(true))}>
            <ScrollText />
            System prompt
          </button>
          <p className="chat-note chat-note--session">{session}</p>
        </div>
      )}
    </div>
  );
}
