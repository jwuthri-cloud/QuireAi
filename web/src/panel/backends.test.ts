import { describe, expect, it } from "vitest";
import type { AgentState } from "../protocol/types";
import { AGENT } from "../sync/testing";
import { agentLabel, agentOptions, modelChoices } from "./backends";

const OPENCODE: AgentState["backends"][number] = {
  id: "opencode",
  label: "opencode",
  available: true,
  reason: null,
  models: [
    { value: null, label: "Default model" },
    { value: "opencode/big-pickle", label: "opencode/big-pickle" },
  ],
};

describe("the agent picker", () => {
  it("lists every agent and marks the ones that cannot run here, with the reason as the tooltip", () => {
    const options = agentOptions(AGENT);
    expect(options.map((option) => [option.value, option.label])).toEqual([
      ["claude", "Claude"],
      ["codex", "Codex (not available)"],
    ]);
    expect(options[1]!.title).toBe("Codex is not installed on this machine: the `codex` command was not found.");
    expect(options[0]!.title).toContain("a new chat opens");
  });

  it("names the agent of the open chat", () => {
    expect(agentLabel(AGENT)).toBe("Claude");
    expect(agentLabel({ ...AGENT, backend: "opencode", backends: [...AGENT.backends, OPENCODE] })).toBe("opencode");
  });
});

describe("the model picker", () => {
  it("offers the models the open chat's agent lists, the CLI's default as the empty value", () => {
    expect(modelChoices(AGENT)).toEqual([
      { value: "", label: "Default model" },
      { value: "opus", label: "Opus" },
    ]);
    const onOpencode = { ...AGENT, backend: "opencode" as const, backends: [...AGENT.backends, OPENCODE] };
    expect(modelChoices(onOpencode).map((model) => model.value)).toEqual(["", "opencode/big-pickle"]);
  });

  it("keeps a chosen model that the list does not have, such as one given with `quire --model`", () => {
    expect(modelChoices({ ...AGENT, model_choice: "claude-opus-5-5" }).at(-1)).toEqual({
      value: "claude-opus-5-5",
      label: "claude-opus-5-5",
    });
  });

  it("offers only the default when the agent lists no models (it cannot run here)", () => {
    expect(modelChoices({ ...AGENT, backend: "codex" })).toEqual([{ value: "", label: "Default model" }]);
  });
});
