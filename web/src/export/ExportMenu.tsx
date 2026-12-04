/** The Export button of the toolbar: the notebook as a Python script, an HTML file or a PDF. */

import { Download } from "lucide-react";
import { useRef, useState } from "react";
import { commandById } from "../commands/commands";
import { useDismiss } from "../lib/useDismiss";
import { useUiActions } from "../notebook/ui";

const EXPORT_COMMANDS = ["export.py", "export.html", "export.pdf"] as const;

export function ExportMenu() {
  const actions = useUiActions();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useDismiss(open, setOpen, root);
  return (
    <div className="menu-anchor" ref={root}>
      <button
        className="icon-btn tool-text"
        title="Export the notebook"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Download />
        Export
      </button>
      {open && (
        <div className="menu" role="menu">
          {EXPORT_COMMANDS.map((command) => (
            <button
              key={command}
              role="menuitem"
              onClick={() => {
                setOpen(false);
                actions.run(command);
              }}
            >
              {commandById(command).title}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
