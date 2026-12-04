/** React access to the notebook client. */

import { type ReactNode, createContext, useContext, useSyncExternalStore } from "react";
import { WidgetLinkContext } from "../widgets/context";
import type { ClientView, NotebookClient } from "./client";

const ClientContext = createContext<NotebookClient | null>(null);

export function ClientProvider({ client, children }: { client: NotebookClient; children: ReactNode }) {
  return (
    <ClientContext value={client}>
      <WidgetLinkContext value={client.widgets}>{children}</WidgetLinkContext>
    </ClientContext>
  );
}

export function useClient(): NotebookClient {
  const client = useContext(ClientContext);
  if (client === null) throw new Error("useClient needs a ClientProvider above it");
  return client;
}

export function useClientView(client: NotebookClient): ClientView {
  return useSyncExternalStore(client.subscribe, client.getView);
}
