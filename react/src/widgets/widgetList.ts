import { type AgUiWidgets, defineWidgets } from "@artooi/agents-web-components/widget";
import { authHeaders } from "../api";
import { boardCatalog } from "../assistant/boardCatalog";

/** The board mount's route: the chat saves to it, and both lists read it. */
export const WIDGETS_URL = "/agent/widgets/";

/**
 * A list of saved widgets, configured and not yet inserted: its cards are fetched
 * with what the list holds when it connects. The catalog is the one the chat drew
 * them from, or a saved LoadBar would have no renderer.
 */
export function createSavedWidgets(strings: Partial<AgUiWidgets["strings"]>): AgUiWidgets {
  defineWidgets();
  const list = document.createElement("ag-ui-widgets") as AgUiWidgets;
  list.setAttribute("data-widgets-url", WIDGETS_URL);
  list.setAttribute("chat-about", "");
  // As the chat draws them: see `blockRemoteImages` in `Assistant.tsx`.
  list.setAttribute("block-remote-images", "");
  list.headers = authHeaders();
  list.catalog = boardCatalog;
  list.strings = strings;
  return list;
}
