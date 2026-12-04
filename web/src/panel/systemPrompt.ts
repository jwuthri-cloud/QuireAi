/** Claude's system prompt, as the server keeps it: one for every notebook on this computer. */

export interface SystemPrompt {
  /** The prompt in use. */
  text: string;
  /** True when `text` is the user's own, false when it is the built-in prompt. */
  custom: boolean;
  /** The prompt Quire ships with. */
  builtin: string;
}

const CHARS_PER_TOKEN = 3.5; // the server's own estimate, see context/tokens.py

export function estimateTokens(text: string): number {
  return Math.ceil(text.length / CHARS_PER_TOKEN);
}

async function answer(response: Response): Promise<SystemPrompt> {
  if (!response.ok) {
    const why = (await response.text()).trim();
    throw new Error(why === "" ? `The server answered ${response.status} ${response.statusText}.` : why);
  }
  return (await response.json()) as SystemPrompt;
}

export async function readPrompt(): Promise<SystemPrompt> {
  return answer(await fetch("/api/prompt"));
}

/** Keeps `text` as the system prompt. Saving the built-in text takes the user's own away. */
export async function savePrompt(text: string): Promise<SystemPrompt> {
  return answer(
    await fetch("/api/prompt", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),
  );
}
