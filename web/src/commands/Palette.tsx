/** Command palette: every command, filtered by what you type. */

import { useEffect, useMemo, useRef, useState } from "react";
import { useUiActions } from "../notebook/ui";
import { COMMANDS, type Command } from "./commands";

const LISTED = COMMANDS.filter((command) => command.id !== "view.palette");

function matches(command: Command, words: string[]): boolean {
  const title = command.title.toLowerCase();
  return words.every((word) => title.includes(word));
}

export function Palette() {
  const actions = useUiActions();
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const list = useRef<HTMLUListElement>(null);
  const found = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return LISTED.filter((command) => matches(command, words));
  }, [query]);
  const active = Math.min(cursor, found.length - 1);

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const choose = (command: Command | undefined) => {
    if (command === undefined) return;
    actions.setPalette(false);
    actions.run(command.id);
  };

  return (
    <div className="palette-backdrop" onMouseDown={() => actions.setPalette(false)}>
      <div className="palette" role="dialog" aria-label="Commands" onMouseDown={(event) => event.stopPropagation()}>
        <input
          autoFocus
          value={query}
          placeholder="Type a command"
          aria-label="Filter commands"
          onChange={(event) => {
            setQuery(event.target.value);
            setCursor(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown") setCursor(Math.min(active + 1, found.length - 1));
            else if (event.key === "ArrowUp") setCursor(Math.max(active - 1, 0));
            else if (event.key === "Enter") choose(found[active]);
            else if (event.key === "Escape") actions.setPalette(false);
            else return;
            event.preventDefault();
          }}
        />
        <ul ref={list} role="listbox">
          {found.map((command, index) => (
            <li
              key={command.id}
              role="option"
              aria-selected={index === active}
              onMouseEnter={() => setCursor(index)}
              onClick={() => choose(command)}
            >
              <span>{command.title}</span>
              {command.keys !== undefined && <kbd>{command.keys}</kbd>}
            </li>
          ))}
          {found.length === 0 && <li className="palette-none">No command matches.</li>}
        </ul>
      </div>
    </div>
  );
}
