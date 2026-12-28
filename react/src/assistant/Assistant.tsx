/**
 * The chat element, hosted in React.
 *
 * The one thing to copy from this file is the order of operations. Several of the
 * element's inputs are read once, while it connects — the chrome-building
 * `data-*` attributes, and the catalogs it fetches immediately after. React
 * attaches refs *after* it inserts a node, so writing `<ag-ui-chat ref={...} />`
 * in JSX puts the configuration on the wrong side of that boundary. Create the
 * element, configure it, then append it.
 *
 * The second thing is `latest`: the element is created once, but its callbacks
 * must see the board as it is now. A ref updated on every render is what closes
 * that gap without recreating the element (which would discard the transcript).
 */

import type { PageMap, RouteMap, UiStrings } from "@artooi/agents-web-components";
import { registerA2ui } from "@artooi/agents-web-components/a2ui";
import { defineChat } from "@artooi/agents-web-components/chat";
import { registerMcpApps, type McpAppsHost } from "@artooi/agents-web-components/mcp-apps";
import { CHAT_ABOUT_EVENT, type WidgetReference } from "@artooi/agents-web-components/widget";
import { useEffect, useRef } from "react";
import { useLocation } from "react-router-dom";
import { SANDBOX_PROXY_URL, authHeaders } from "../api";
import { WIDGETS_URL } from "../widgets/widgetList";
import { boardCatalog } from "./boardCatalog";

export interface AssistantProps {
  /** The board's addressable surface, recomputed per tool round. */
  getPageMap: () => PageMap;
  /** The view/filter/selection the agent may read. */
  readBoardState: () => unknown;
  /** The subset of that state the agent may set. */
  writeBoardState: (patch: Record<string, unknown>) => unknown;
  routeMap: RouteMap;
  /** Client-side routing: this single seam is what makes the app an SPA. */
  navigate: (path: string) => void;
  /**
   * Refetch the board. Called when a run finishes having used a *server* tool,
   * which is a write this page had no other way to learn about.
   */
  reload: () => void;
  /**
   * Values a templated skill's `{placeholder}`s are filled from. Read per pick,
   * so it reflects the page as it is when the chip is pressed.
   */
  skillContext: () => Record<string, unknown>;
  /** The shared week note, as the page currently holds it. */
  note: string;
  /** The agent rewrote the note: adopt it. */
  onNoteChanged: (note: string) => void;
}

/** The element's typed shape, as far as this host uses it. */
type ChatElement = HTMLElement & {
  headers: Record<string, string>;
  askUser: boolean;
  skillContext: () => Record<string, unknown>;
  sharedState: Record<string, unknown>;
  getPageMap: () => PageMap;
  resolvePageTarget: (target: string) => HTMLElement | null;
  routeMap: RouteMap;
  navigate: (path: string) => void;
  confirmPredicate: (name: string, args: Record<string, unknown>) => boolean;
  strings: Partial<UiStrings>;
  refreshPlace: () => void;
  setCollapsed: (collapsed: boolean) => void;
  chatAbout: (reference: WidgetReference | null) => void;
  registerPageState: (binding: {
    name: string;
    read: () => unknown;
    write?: (args: Record<string, unknown>) => unknown;
    schema?: Record<string, unknown>;
  }) => void;
};

export function Assistant(props: AssistantProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const element = useRef<ChatElement | null>(null);
  const latest = useRef(props);
  latest.current = props;

  // The page's own edits go the other way. Assigning `sharedState` is the seam for
  // it, and unlike the connect-time inputs it can be written at any time -- the
  // element carries whatever it holds into the next run.
  useEffect(() => {
    if (element.current !== null && element.current.sharedState["note"] !== props.note) {
      element.current.sharedState = { ...element.current.sharedState, note: props.note };
    }
  }, [props.note]);

  // The element re-reads the place on focus, popstate and before each run, not
  // on `pushState`, so the place chip would show the last view until then. The
  // first render has no element yet; it reads the place itself at connect.
  const { pathname } = useLocation();
  useEffect(() => {
    element.current?.refreshPlace();
  }, [pathname]);

  useEffect(() => {
    // Registering the custom element is an explicit call, not an import side
    // effect, and it is idempotent — so calling it here is safe under Strict
    // Mode's double-invoked effects.
    defineChat();
    const chat = document.createElement("ag-ui-chat") as ChatElement;

    // --- read once, at connect: set them before the element is inserted -----
    chat.setAttribute("endpoint", "/agent/");
    chat.setAttribute("data-tools-url", "/agent/tools/");
    chat.setAttribute("data-skills-url", "/agent/skills/");
    // The skill editor: a Skills button in the header and Manage skills at the foot of
    // the / palette. What a caller may write is the server's policy, not the page's.
    chat.setAttribute("data-skill-editor-url", "/agent/skills/editor/");
    chat.setAttribute("data-skill-editor-button", "");
    // Connectors: remote MCP servers in the header's More menu, the caller's own and the
    // organisation's. Sign-in opens a popup, which the server's callback answers.
    chat.setAttribute("data-connectors-url", "/agent/connectors/");
    chat.setAttribute("data-threads-url", "/agent/threads/");
    // Checking the thread list lets an open chat follow a run the server started, such as a
    // named agent's answer.
    chat.setAttribute("data-thread-status", "poll");
    // A Save as a widget button under each drawn surface. A surface reads this when it is
    // drawn, a restored one included, so it is set before the conversation is.
    chat.setAttribute("data-widgets-url", WIDGETS_URL);
    // The clip in the composer. Without this attribute the endpoint is still
    // mounted and the button is not built at all, so uploads are opt-in per host
    // rather than per deployment.
    chat.setAttribute("data-attachments-url", "/agent/attachments/");
    // Mentions: `@` opens a menu of people and `#` one of your own conversations. The
    // server names the characters and answers each search (`agent/server.py`).
    chat.setAttribute("data-mentions-url", "/agent/mentions/");
    // The ⭯ panel in the header, which only exists when this is set: it lists the
    // runs the server says have a snapshot to seed from. Type the next turn, then
    // pick resume, which continues this conversation, or fork, which opens a new one.
    chat.setAttribute("data-runs-url", "/agent/runs/");
    // The mic, on the same terms as the clip: built only when a host points at
    // an endpoint, so an app that says nothing gets no dead control.
    chat.setAttribute("data-transcribe-url", "/agent/transcribe/");
    // A run outlives the page: switching threads or reloading mid-answer leaves it
    // going on the server, and opening that thread again joins it. It needs the
    // threads URL above and a mount with a run store (`agent/server.py`).
    chat.setAttribute("data-detach-runs", "");
    chat.setAttribute("data-prompt-chips", "");
    chat.setAttribute("data-slash-commands", "");
    // A muted token-count line under each finished turn, from the usage the
    // board mount puts on `RUN_FINISHED` (`include_usage=True` in
    // `agent/server.py`). Only this app shows it, so the other three show the
    // element without it.
    chat.setAttribute("show-usage", "");
    // Opting in to the two built-in page actions. Without this the agent has no
    // way to scroll or drag: the host decides its own interaction surface.
    chat.setAttribute("data-page-actions", "scroll,drag");
    chat.setAttribute("placement", "embedded");
    chat.setAttribute("title-text", "Board assistant");
    chat.setAttribute("data-answer-well", "");
    chat.setAttribute("data-text-animation", "fade");

    // --- read per request or per round: these may be set at any time --------
    // The agent may ask a question and wait for the answer. This offers it a
    // *frontend* tool -- the model calls `ask_user`, the component renders a card
    // in the transcript, and the answer comes back as that call's result. Nothing
    // is configured server-side and no new protocol is involved: it is an ordinary
    // client tool whose handler happens to be a person.
    chat.askUser = true;

    chat.headers = authHeaders();
    // A connector's tool can carry a view; it is read through this mount's route.
    registerMcpApps(chat as unknown as McpAppsHost, {
      url: "/agent/mcp-apps/",
      sandboxProxyUrl: SANDBOX_PROXY_URL,
    });
    // A2UI: the agent may draw a surface, from this catalog and nothing else. Registering
    // posts the catalog on each run, and only a run that carries one is offered the tool.
    const stopPosting = registerA2ui(chat as unknown as Parameters<typeof registerA2ui>[0], {
      catalog: boardCatalog,
      // The agent reads text people type, and text can ask it to draw an image whose
      // address carries what it read to another server.
      blockRemoteImages: true,
    });
    chat.getPageMap = () => latest.current.getPageMap();
    // A skill whose prompt carries `{day}` is filled from here. An absent value
    // is not an error: the component blocks the send and names what is missing,
    // which is how the same chip can be ready in the day view and not in the week
    // view without the catalog knowing anything about views.
    chat.skillContext = () => latest.current.skillContext();
    // Page-map ids are not CSS selectors, so the default `querySelector`
    // resolver cannot find them. This is the documented seam for a host with
    // its own ids; the selector fallback keeps plain selectors working too.
    chat.resolvePageTarget = (target) =>
      document.getElementById(target) ?? document.querySelector<HTMLElement>(target);
    chat.routeMap = props.routeMap;
    chat.navigate = (path) => latest.current.navigate(path);

    // The board saves a move the moment a card lands, so the agent's drag is a
    // durable action and gets a confirmation card. Reordering the backlog does
    // not need one. A predicate can express that; a static schema flag cannot.
    // It is also authoritative in the other direction: `set_board` is stamped
    // destructive by `registerPageState`, and returning false here means
    // changing a filter does not prompt.
    chat.confirmPredicate = (name, args) =>
      name === "drag_and_drop" && String(args["to"] ?? "").startsWith("slot-");
    chat.strings = {
      confirmRun: "Move this on the board? The change is saved immediately.",
    };

    // AG-UI shared state, seeded before insertion like everything else read at
    // connect. The element sends it as `RunAgentInput.state` on every run.
    chat.sharedState = { note: latest.current.note };

    // The agent rewrote it. That is the whole inbound half: no tool result, no
    // transcript entry, just the object both ends hold.
    chat.addEventListener("ag-ui-state", (event) => {
      const state = (event as CustomEvent<{ state: Record<string, unknown> }>).detail.state;
      if (typeof state["note"] === "string") {
        latest.current.onNoteChanged(state["note"]);
      }
    });

    chat.registerPageState({
      name: "board",
      read: () => latest.current.readBoardState(),
      write: (patch) => latest.current.writeBoardState(patch),
      schema: {
        type: "object",
        properties: {
          room: { type: "string", description: "Room filter, or 'all'." },
          selection: { type: ["integer", "null"], description: "Selected event id." },
        },
      },
    });

    // A server-side tool writes without this page's knowledge: approve a booking
    // and the row exists while the board keeps showing what it fetched on mount.
    // Nothing else the element dispatches implies "something may have moved
    // underneath you" -- so this event is the signal, and a host that renders
    // agent-touchable data wants it.
    //
    // Only `side === "server"` matters. A `client` tool ran in this app's own
    // handler, which already refetched if it needed to.
    //
    // `invalidated` is the precise half and `tools` is the fallback, and the
    // `else` is the whole compatibility story: an older component leaves
    // `invalidated` undefined and this reloads coarsely, exactly as it did
    // before. Nothing negotiates and there is no version check.
    //
    // The board is one resource, so any key under `board.events` means reload.
    // Matching a prefix is the *host's* call -- on the wire matching is exact,
    // because a prefix rule there would be the library guessing at a scheme it
    // does not own.
    chat.addEventListener("ag-ui-run-finished", (event) => {
      const detail = (
        event as CustomEvent<{
          tools: { name: string; side: string }[];
          invalidated?: string[];
        }>
      ).detail;
      const moved = detail.invalidated ?? [];
      if (moved.length > 0) {
        if (moved.some((key) => key === "board.events" || key.startsWith("board.events/"))) {
          latest.current.reload();
        }
        return;
      }
      if (detail.tools.some((tool) => tool.side === "server")) {
        latest.current.reload();
      }
    });

    // A child-session link on a card names the agent the child runs on. This chat is the
    // board agent's only, so a child on another agent opens in the agents home, which
    // holds every mount; the board's own threads still open in place.
    chat.addEventListener("ag-ui-open-thread", (event) => {
      const { agentId, threadId } = (
        event as CustomEvent<{ agentId: string | null; threadId: string }>
      ).detail;
      if (agentId === null || agentId === "board") {
        return;
      }
      event.preventDefault();
      const query = new URLSearchParams({ agent: agentId, thread: threadId });
      latest.current.navigate(`/home?${query}`);
    });

    // Chat about this, on a saved widget beside the chat. The event names the widget and
    // holds none of its data; the agent reads that on the server, as this user.
    const chatAbout = (event: Event) => {
      chat.setCollapsed(false);
      chat.chatAbout((event as CustomEvent<WidgetReference>).detail);
    };
    document.addEventListener(CHAT_ABOUT_EVENT, chatAbout);

    host.current?.appendChild(chat);
    element.current = chat;
    return () => {
      document.removeEventListener(CHAT_ABOUT_EVENT, chatAbout);
      element.current = null;
      stopPosting();
      chat.remove();
    };
    // Configured once, on mount, on purpose: recreating the element would throw
    // the conversation away. Everything that varies is read through `latest`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <div className="assistant" ref={host} />;
}
