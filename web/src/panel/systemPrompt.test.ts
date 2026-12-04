import { afterEach, describe, expect, it, vi } from "vitest";
import { estimateTokens, readPrompt, savePrompt } from "./systemPrompt";

const BUILT_IN = { text: "You work in a notebook.", custom: false, builtin: "You work in a notebook." };

function serverAnswers(status: number, body: string) {
  const fetched = vi.fn(async (_url: string, _init?: RequestInit) => new Response(body, { status }));
  vi.stubGlobal("fetch", fetched);
  return fetched;
}

afterEach(() => vi.unstubAllGlobals());

describe("the system prompt on the server", () => {
  it("is read as the server gives it", async () => {
    const fetched = serverAnswers(200, JSON.stringify(BUILT_IN));
    expect(await readPrompt()).toEqual(BUILT_IN);
    expect(fetched).toHaveBeenCalledWith("/api/prompt");
  });

  it("is saved with PUT, and the answer is the prompt now in use", async () => {
    const mine = { ...BUILT_IN, text: "Be brief.", custom: true };
    const fetched = serverAnswers(200, JSON.stringify(mine));
    expect(await savePrompt("Be brief.")).toEqual(mine);
    expect(fetched).toHaveBeenCalledWith(
      "/api/prompt",
      expect.objectContaining({ method: "PUT", body: '{"text":"Be brief."}' }),
    );
  });

  it("gives the server's reason when a prompt is refused", async () => {
    serverAnswers(400, "The system prompt is empty. Write one, or use the built-in text.");
    await expect(savePrompt(" ")).rejects.toThrow("The system prompt is empty.");
    serverAnswers(401, "");
    await expect(readPrompt()).rejects.toThrow("The server answered 401");
  });

  it("estimates tokens as the server does", () => {
    expect([estimateTokens(""), estimateTokens("abcdefg"), estimateTokens("abcdefgh")]).toEqual([0, 2, 3]);
  });
});
