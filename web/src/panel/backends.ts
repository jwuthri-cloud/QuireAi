/** What the composer offers: the agents a chat can run on, and the models of the open chat's agent.
 * Both lists come from the server, which asks each agent's CLI; nothing here is typed from memory. */

import type { AgentState, BackendId } from "../protocol/types";

export interface AgentOption {
  value: BackendId;
  label: string;
  /** The tooltip: why the agent cannot run here, or what choosing it does. */
  title: string;
}

/** A model as a <select> holds it: "" is the CLI's own default. */
export interface ModelChoice {
  value: string;
  label: string;
}

/** Every agent, the ones that cannot run here marked so. They stay selectable: choosing one checks its
 * CLI again (the user may have logged in since) and the panel then says what is missing. */
export function agentOptions(agent: AgentState): AgentOption[] {
  return agent.backends.map((backend) => ({
    value: backend.id,
    label: backend.available ? backend.label : `${backend.label} (not available)`,
    title: backend.available
      ? `Run this chat on ${backend.label}. A chat that has turns stays on its agent: a new chat opens.`
      : (backend.reason ?? `${backend.label} cannot run here.`),
  }));
}

/** The models of the open chat's agent. A model chosen with `quire --model` may not be listed: it is added. */
export function modelChoices(agent: AgentState): ModelChoice[] {
  const backend = agent.backends.find((each) => each.id === agent.backend);
  const listed = (backend?.models ?? []).map((model) => ({ value: model.value ?? "", label: model.label }));
  const models = listed.length > 0 ? listed : [{ value: "", label: "Default model" }];
  const choice = agent.model_choice ?? "";
  return models.some((model) => model.value === choice) ? models : [...models, { value: choice, label: choice }];
}

/** The open chat's agent, as the composer names it. */
export function agentLabel(agent: AgentState): string {
  return agent.backends.find((each) => each.id === agent.backend)?.label ?? agent.backend;
}
