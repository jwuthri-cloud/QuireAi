import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, ServerMessage } from "../protocol/types";
import { NotebookClient, type SocketLike } from "./client";
import { makeCell, makeSnapshot } from "./testing";

class FakeSocket implements SocketLike {
  sent: ClientMessage[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((data: unknown) => void) | null = null;
  onclose: (() => void) | null = null;
  send(data: string): void {
    this.sent.push(JSON.parse(data) as ClientMessage);
  }
  close(): void {
    this.onclose?.();
  }
  deliver(message: ServerMessage): void {
    this.onmessage?.(JSON.stringify(message));
  }
  take(): ClientMessage[] {
    return this.sent.splice(0);
  }
}

function connect() {
  const sockets: FakeSocket[] = [];
  const client = new NotebookClient("ws://test/ws?path=nb.ipynb", () => {
    const socket = new FakeSocket();
    sockets.push(socket);
    return socket;
  });
  client.start();
  const socket = sockets[0]!;
  socket.onopen?.();
  socket.deliver(makeSnapshot([makeCell("a", { source: "x", rev: 2 }), makeCell("b")]));
  return { client, sockets, socket };
}

function ack(socket: FakeSocket, message: ClientMessage, rev: number): void {
  if (message.t !== "op") throw new Error("not an op");
  socket.deliver({ t: "ops", rev, origin: "user", actor: "me", ack: message.id, ops: message.ops });
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("NotebookClient source drafts", () => {
  it("sends the text typed just before it stops, as when its tab closes", () => {
    const { client, sockets, socket } = connect();
    client.editSource("a", "x = 9");
    client.stop();
    expect(socket.take()).toMatchObject([{ t: "op", ops: [{ type: "cell.source", id: "a", source: "x = 9" }] }]);
    vi.advanceTimersByTime(10_000);
    expect(socket.take()).toEqual([]); // nothing more, and no new socket
    expect(sockets).toHaveLength(1);
  });

  it("debounces typing and bases the op on the cell revision", () => {
    const { client, socket } = connect();
    client.editSource("a", "x =");
    client.editSource("a", "x = 1");
    expect(socket.take()).toEqual([]);
    expect(client.getView().drafts).toEqual({ a: "x = 1" });

    vi.advanceTimersByTime(150);
    const sent = socket.take();
    expect(sent).toMatchObject([{ t: "op", ops: [{ type: "cell.source", id: "a", source: "x = 1" }], base: { a: 2 } }]);

    ack(socket, sent[0]!, 1);
    expect(client.getView().drafts).toEqual({});
    expect(client.getView().state!.cells[0]).toMatchObject({ source: "x = 1", rev: 3 });
  });

  it("keeps one source op in flight per cell and sends the rest after the ack", () => {
    const { client, socket } = connect();
    client.editSource("a", "one");
    vi.advanceTimersByTime(150);
    const first = socket.take();
    client.editSource("a", "one two");
    vi.advanceTimersByTime(150);
    expect(socket.take()).toEqual([]);

    ack(socket, first[0]!, 1);
    const second = socket.take();
    expect(second).toMatchObject([{ t: "op", ops: [{ source: "one two" }], base: { a: 3 } }]);
    expect(client.getView().drafts).toEqual({ a: "one two" });
    ack(socket, second[0]!, 2);
    expect(client.getView().drafts).toEqual({});
  });

  it("flushes the draft before running the cell", async () => {
    const { client, socket } = connect();
    client.editSource("a", "print(1)");
    const running = client.run(["a"]);
    const sent = socket.take();
    expect(sent).toMatchObject([{ t: "op", ops: [{ source: "print(1)" }] }]);
    ack(socket, sent[0]!, 1);
    await running;
    expect(socket.take()).toEqual([{ t: "exec", cells: ["a"] }]);
  });

  it("sends the width of the page's output with a run, once it is measured", async () => {
    const { client, socket } = connect();
    client.outputColumns = 96;
    await client.run(["a"]);
    expect(socket.take()).toEqual([{ t: "exec", cells: ["a"], columns: 96 }]);
  });

  it("drops the draft and tells the user when the server rejects the edit", () => {
    const { client, socket } = connect();
    client.editSource("a", "mine");
    vi.advanceTimersByTime(150);
    const sent = socket.take()[0]!;
    if (sent.t !== "op") throw new Error("not an op");
    socket.deliver({ t: "reject", id: sent.id, reason: "cell changed", cells: [makeCell("a", { source: "theirs", rev: 5 })] });
    const view = client.getView();
    expect(view.drafts).toEqual({});
    expect(view.state!.cells[0]!.source).toBe("theirs");
    expect(view.notices[0]!.text).toContain("cell changed");
  });

  it("resends unsent text and the lease after a reconnect", () => {
    const { client, sockets, socket } = connect();
    client.setEditing("a");
    client.editSource("a", "typed offline");
    vi.advanceTimersByTime(150);
    socket.take();
    socket.close();
    expect(client.getView().connection).toBe("reconnecting");

    vi.advanceTimersByTime(500);
    const next = sockets[1]!;
    next.onopen?.();
    next.deliver(makeSnapshot([makeCell("a", { source: "x", rev: 7 }), makeCell("b")]));
    expect(next.take()).toMatchObject([
      { t: "op", ops: [{ type: "cell.source", id: "a", source: "typed offline" }], base: { a: 7 } },
      { t: "lease", cell: "a", held: true },
    ]);
    expect(client.getView().failures).toBe(0);
  });

  it("asks for a new snapshot when a message does not fit", () => {
    const { client, socket } = connect();
    socket.deliver({ t: "ops", rev: 1, origin: "agent", actor: null, ack: null, ops: [{ type: "cell.delete", id: "nope" }] });
    expect(client.getView().connection).toBe("reconnecting");
    expect(client.getView().notices[0]!.text).toContain("Lost sync");
  });

  it("puts a reply in a new agent cell right below and asks from it", async () => {
    const { client, socket } = connect();
    const id = client.replyBelow("a", "and why?");
    await Promise.resolve();
    expect(socket.take()).toMatchObject([
      { t: "op", ops: [{ type: "cell.insert", index: 1, cell: { id, kind: "agent", source: "and why?" } }] },
      { t: "agent.ask", cell: id, prompt: "" },
    ]);
    expect(client.replyBelow("gone", "?")).toBeNull();
    expect(socket.take()).toEqual([]);
  });

  it("copies a cell with the text typed in it, and pastes it as a new cell", () => {
    const { client, socket } = connect();
    expect(client.pasteCell(1)).toBeNull();
    expect(client.getView().notices.at(-1)!.text).toContain("Nothing to paste");
    client.editSource("a", "x = 1");
    client.copyCell("a");
    const id = client.pasteCell(2);
    expect(id).not.toBe("a");
    expect(socket.take()).toMatchObject([
      { t: "op", ops: [{ type: "cell.insert", index: 2, cell: { id, source: "x = 1", rev: 0 } }] },
    ]);
  });

  it("puts a deleted or cut cell back where it was", () => {
    const { client, socket } = connect();
    expect(client.undoDelete()).toBeNull();
    client.cutCell("b");
    client.deleteCell("a");
    socket.take();
    expect(client.undoDelete()).toBe("a");
    expect(client.undoDelete()).toBe("b");
    expect(socket.take()).toMatchObject([
      { t: "op", ops: [{ type: "cell.insert", index: 0, cell: { id: "a", source: "x", rev: 2 } }] },
      { t: "op", ops: [{ type: "cell.insert", index: 1, cell: { id: "b" } }] },
    ]);
    expect(client.pasteCell(0)).not.toBeNull(); // the cut cell is still on the clipboard
  });

  it("clears the outputs of many cells in one edit", () => {
    const { client, socket } = connect();
    client.clearOutputs(["a", "b"]);
    client.clearOutputs([]);
    expect(socket.take()).toMatchObject([{ t: "op", ops: [{ type: "out.clear", id: "a" }, { type: "out.clear", id: "b" }] }]);
  });

  it("says so when the user acts while disconnected", () => {
    const { client, socket } = connect();
    socket.close();
    client.kernel("restart");
    expect(client.getView().notices.at(-1)!.text).toContain("Not connected");
  });
});
