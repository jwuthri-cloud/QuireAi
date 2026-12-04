/** The theme picker: a button and a list of every theme, each with a sample of its colours. */

import { Palette } from "lucide-react";
import { useRef, useState } from "react";
import { THEMES, setTheme, useTheme } from "./theme";
import { useDismiss } from "./useDismiss";

export function ThemeMenu() {
  const theme = useTheme();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useDismiss(open, setOpen, root);
  return (
    <div className="menu-anchor" ref={root}>
      <button
        className="icon-btn"
        aria-label={`Theme: ${theme.name}`}
        title="Theme"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Palette />
      </button>
      {open && (
        // A pick applies at once and the list stays open, so several can be tried in a row.
        <div className="menu theme-menu" role="menu">
          {THEMES.map((item) => (
            <button
              key={item.id}
              className="theme-row"
              role="menuitemradio"
              aria-checked={item.id === theme.id}
              onClick={() => setTheme(item.id)}
            >
              {/* `data-theme` gives the sample that theme's own colours. */}
              <span className="theme-sample" data-theme={item.id} aria-hidden>
                <i />
                <i />
                <i />
                <i />
              </span>
              <span className="name">{item.name}</span>
              <span className="from">{item.origin}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
