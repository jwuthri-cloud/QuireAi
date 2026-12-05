/**
 * A dialog over the window, for the Git views. While it is open the keys are its own: they never reach
 * the notebook, where a letter is a command. Escape or a click beside it closes it.
 */

import "../styles/git.css";
import { X } from "lucide-react";
import { type ReactNode, useEffect, useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";

interface ModalProps {
  title: string;
  onClose(): void;
  children: ReactNode;
  /** For the cells of a notebook: wider, and as tall as the window. */
  wide?: boolean;
}

export function Modal({ title, onClose, children, wide = false }: ModalProps) {
  const live = useRef(onClose);
  useLayoutEffect(() => {
    live.current = onClose;
  });

  useEffect(() => {
    const before = document.activeElement;
    // In the capture phase on the document, before React's own listeners and the notebook's. Default
    // actions still happen: Tab moves the focus, Enter and Space press a button, the arrows scroll.
    const onKey = (event: KeyboardEvent) => {
      event.stopPropagation();
      if (event.key === "Escape") live.current();
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);

  // In the body: the dialog may be opened from inside the sidebar, and must lie over the whole window.
  return createPortal(
    <div className="git-backdrop" onMouseDown={() => live.current()}>
      <div
        className={wide ? "git-dialog git-dialog--wide" : "git-dialog"}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header>
          <h2>{title}</h2>
          <span className="grow" />
          <button className="icon-btn" aria-label="Close" title="Close (Esc)" autoFocus onClick={() => live.current()}>
            <X />
          </button>
        </header>
        {children}
      </div>
    </div>,
    document.body,
  );
}
