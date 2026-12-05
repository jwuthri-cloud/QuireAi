/**
 * The page's side of completion and inspection: each request gets the next number, and the answer with
 * that number resolves it. An answer that comes too late, or to a request nobody waits for, is dropped.
 *
 * When the kernel is off, nothing is asked: the editor then offers only what it finds by itself.
 */

import type { KernelHelp } from "../editor/kernelHelp";
import type { ClientMessage, CodeHelpRequest, CompleteReply, InspectReply, KernelState } from "../protocol/types";

/** How long a completion list waits for the kernel before it shows the editor's own completions. */
export const COMPLETE_WAIT_MS = 1000;
/** Docs can take longer: the user waits for them on purpose. */
export const INSPECT_WAIT_MS = 4000;

export interface CodeHelpLink {
  /** False: the server cannot be reached now. */
  send(message: ClientMessage): boolean;
  kernel(): KernelState | null;
}

type Reply = CompleteReply | InspectReply;

export class CodeHelp implements KernelHelp {
  private counter = 0;
  private readonly waiting = new Map<number, (reply: Reply) => void>();

  constructor(private readonly link: CodeHelpLink) {}

  available(): boolean {
    // Paused in the debugger counts: the kernel's subshell still answers.
    const state = this.link.kernel();
    return state === "idle" || state === "busy" || state === "paused";
  }

  async complete(code: string, cursor: number): Promise<CompleteReply | null> {
    const reply = await this.ask("complete", code, cursor, COMPLETE_WAIT_MS);
    return reply?.t === "complete" ? reply : null;
  }

  async inspect(code: string, cursor: number): Promise<InspectReply | null> {
    const reply = await this.ask("inspect", code, cursor, INSPECT_WAIT_MS);
    return reply?.t === "inspect" ? reply : null;
  }

  /** An answer from the server. */
  receive(reply: Reply): void {
    const resolve = this.waiting.get(reply.id);
    this.waiting.delete(reply.id);
    resolve?.(reply);
  }

  private ask(t: CodeHelpRequest["t"], code: string, cursor: number, wait: number): Promise<Reply | null> {
    if (!this.available()) return Promise.resolve(null);
    this.counter += 1;
    const id = this.counter;
    if (!this.link.send({ t, id, code, cursor })) return Promise.resolve(null);
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.waiting.delete(id);
        resolve(null);
      }, wait);
      this.waiting.set(id, (reply) => {
        clearTimeout(timer);
        resolve(reply);
      });
    });
  }
}
