/** The notebook's terminal: a shell on the machine that runs Quire, in the notebook's folder.
 * The shell lives on the server. This pane only shows it: hiding the pane, a reload or a dropped
 * connection leaves the shell running, and connecting again shows its recent output first. */

import { FitAddon } from "@xterm/addon-fit";
import { type ITheme, Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import "../styles/terminal.css";
import { X } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { useTheme } from "../lib/theme";
import type { TerminalMessage } from "../protocol/types";

const RETRY_MS = 1500;
const ANSI = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"] as const;

type Status = "connecting" | "open" | "ended";

function socketUrl(path: string): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}/terminal?path=${encodeURIComponent(path)}`;
}

/** The terminal's colours, read from the page's tokens so that it follows the theme. */
function colors(): ITheme {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const theme: ITheme = {
    background: token("--bg-2"),
    foreground: token("--ink-1"),
    cursor: token("--ink-1"),
    cursorAccent: token("--bg-2"),
    selectionBackground: token("--focus-line"),
  };
  for (const name of ANSI) {
    theme[name] = token(`--ansi-${name}`);
    theme[`bright${name[0]!.toUpperCase()}${name.slice(1)}` as `bright${Capitalize<typeof name>}`] = token(
      `--ansi-bright-${name}`,
    );
  }
  return theme;
}

interface TerminalPaneProps {
  /** The notebook, relative to the served folder: its terminal starts in its folder. */
  path: string;
  /** The tabs of the drawer this pane is in: they stand first in its head. */
  tabs: ReactNode;
  /** Another tab of the drawer is on show: the terminal keeps its screen and is not displayed. */
  hidden: boolean;
  onHide(): void;
}

export default function TerminalPane({ path, tabs, hidden, onHide }: TerminalPaneProps) {
  const host = useRef<HTMLDivElement>(null);
  const terminal = useRef<Terminal | null>(null);
  const endShell = useRef<() => void>(() => {});
  const [status, setStatus] = useState<Status>("connecting");
  const theme = useTheme();

  useEffect(() => {
    const term = new Terminal({
      fontFamily: getComputedStyle(document.documentElement).getPropertyValue("--font-mono"),
      fontSize: 12.5,
      lineHeight: 1.1, // on top of the font's own line height
      cursorBlink: true,
      scrollback: 5000,
      theme: colors(),
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(host.current!);
    fit.fit();
    terminal.current = term;

    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let ended = false; // the shell ended: Enter starts a new one
    let gone = false; // this pane was closed

    const send = (message: TerminalMessage) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
    };

    const connect = () => {
      ended = false;
      setStatus("connecting");
      const next = new WebSocket(socketUrl(path));
      next.binaryType = "arraybuffer";
      socket = next;
      next.onopen = () => {
        term.reset(); // the server sends the recent output again
        setStatus("open");
        send({ t: "size", cols: term.cols, rows: term.rows });
      };
      next.onmessage = (event: MessageEvent<ArrayBuffer | string>) => {
        if (typeof event.data !== "string") {
          term.write(new Uint8Array(event.data));
          return;
        }
        ended = true; // the only text message is the shell's exit
        setStatus("ended");
        term.write("\r\n\x1b[2mThe shell ended. Press Enter for a new one.\x1b[0m\r\n");
      };
      next.onclose = () => {
        // Lost, not ended: the shell is still running on the server. Connect again.
        if (gone || ended || socket !== next) return;
        setStatus("connecting");
        retry = setTimeout(connect, RETRY_MS);
      };
    };

    term.onData((data) => {
      if (!ended) send({ t: "in", data });
      else if (data === "\r") {
        socket?.close();
        connect();
      }
    });
    term.onResize(({ cols, rows }) => send({ t: "size", cols, rows }));
    const observer = new ResizeObserver(() => fit.fit());
    observer.observe(host.current!);
    void document.fonts.ready.then(() => fit.fit()); // the cell size depends on the font
    endShell.current = () => send({ t: "end" });

    connect();
    term.focus();
    return () => {
      gone = true;
      clearTimeout(retry);
      observer.disconnect();
      socket?.close();
      term.dispose();
      terminal.current = null;
    };
  }, [path]);

  useEffect(() => {
    if (terminal.current !== null) terminal.current.options.theme = colors();
  }, [theme]);

  // On show again after another tab: the keys go to the shell, as when the terminal opens.
  useEffect(() => {
    if (!hidden) terminal.current?.focus();
  }, [hidden]);

  const folder = path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ".";
  return (
    <section className="terminal" aria-label="Terminal" hidden={hidden}>
      <div className="terminal-head">
        {tabs}
        <span className="where">{folder}</span>
        <span className="state" role="status">
          {status === "connecting" && "connecting…"}
          {status === "ended" && "ended"}
        </span>
        <span className="grow" />
        <button
          className="btn btn--sm btn--ghost"
          title="End the shell and what runs in it"
          disabled={status !== "open"}
          onClick={() => endShell.current()}
        >
          End shell
        </button>
        <button
          className="icon-btn"
          aria-label="Hide the terminal"
          title="Hide the terminal (⌘J). The shell keeps running."
          onClick={onHide}
        >
          <X />
        </button>
      </div>
      <div className="terminal-host" ref={host} />
    </section>
  );
}
