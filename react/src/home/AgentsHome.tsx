/**
 * The agents home: every agent this user may talk to, on one page.
 *
 * Elements the library already has, under one `<ag-ui-agents>` provider,
 * as the agents-web-components "An agents home" recipe lays them out: what waits
 * on the user (`<ag-ui-inbox variant="list">`, with a badge in the header), the
 * widgets they pinned on the board (`<ag-ui-widgets pinned>`), the
 * conversations of the agent in front (`<ag-ui-threads>`, a rail on a wide page
 * and pills on a narrow one), and the chat as the page. The gallery adds
 * only the fold and heading over the pinned ones: the run marks on each row
 * (running, waiting, unread) are the threads element's, from the mount's thread
 * status.
 *
 * The same order of operations as `Assistant.tsx`: create, configure, append.
 * The provider reads the directory on connect, with its own headers, and the
 * chat keeps its own for its requests, so both get the token before insertion.
 */

import { THREAD_EVENT, defineAgents } from "@artooi/agents-web-components";
import { registerA2ui } from "@artooi/agents-web-components/a2ui";
import { defineChat } from "@artooi/agents-web-components/chat";
import { registerMcpApps } from "@artooi/agents-web-components/mcp-apps";
import { defineInbox } from "@artooi/agents-web-components/inbox";
import { defineThreads } from "@artooi/agents-web-components/threads";
import { CHAT_ABOUT_EVENT, type WidgetReference } from "@artooi/agents-web-components/widget";
import { useEffect, useRef, useState } from "react";
import { SANDBOX_PROXY_URL, authHeaders } from "../api";
import { boardCatalog } from "../assistant/boardCatalog";
import { createSavedWidgets } from "../widgets/widgetList";
import "./home.css";

const NARROW = "(max-width: 640px)";

/** The agent whose mount keeps the widgets, and whose tools can read one. */
const WIDGETS_AGENT = "board";

type WithHeaders = HTMLElement & { headers: Record<string, string> };
type Provider = WithHeaders & {
  agent: string | null;
  openThread: (agentId: string, threadId: string) => Promise<void>;
};
type Entry = { id: string; name: string };

export function AgentsHome({ onBoard }: { onBoard: () => void }) {
  const badgeHost = useRef<HTMLDivElement | null>(null);
  const host = useRef<HTMLDivElement | null>(null);
  const providerRef = useRef<Provider | null>(null);
  // The picker is the host's own chrome over the provider's `agents` and `agent`.
  const [agents, setAgents] = useState<Entry[]>([]);
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    defineAgents();
    defineChat();
    defineThreads();
    defineInbox();

    const provider = document.createElement("ag-ui-agents") as Provider;
    provider.id = "home";
    provider.setAttribute("data-agents-url", "/agents-home/agents/");
    provider.setAttribute("data-inbox-url", "/agents-home/inbox/");
    provider.style.display = "contents";
    provider.headers = authHeaders();

    const rail = document.createElement("aside");
    rail.className = "home-rail";
    const needsYou = document.createElement("ag-ui-inbox");
    needsYou.setAttribute("variant", "list");
    const threads = document.createElement("ag-ui-threads");

    const pinned = document.createElement("details");
    pinned.className = "home-pinned";
    const pinnedTitle = document.createElement("summary");
    pinnedTitle.textContent = "Pinned widgets";
    // No `read_board` here: there is no board to read. A widget drawn from it comes back
    // with that data empty, and the element's own line does not say why.
    pinned.append(
      pinnedTitle,
      createSavedWidgets({
        noPinnedWidgets:
          "Nothing pinned yet. Press Pin on a saved widget on the scheduling board.",
        unread:
          "Some of this data could not be read. If it was drawn from the board's screen, open the board to read it.",
      }),
    );
    pinned.querySelector("ag-ui-widgets")?.setAttribute("pinned", "");
    rail.append(needsYou, pinned, threads);

    const chat = document.createElement("ag-ui-chat") as WithHeaders & {
      endpoint: string;
      chatAbout: (reference: WidgetReference | null) => void;
    };
    chat.setAttribute("placement", "page");
    chat.setAttribute("title-text", "Agents home");
    // Runs outlive this page, so a thread left mid-answer is joined again when opened.
    chat.setAttribute("data-detach-runs", "");
    // A Skills button, for the agent in front whose directory entry names a skill editor.
    chat.setAttribute("data-skill-editor-button", "");
    chat.headers = authHeaders();
    // A view is read through the mount of the agent in front: the MCP agent's first-party
    // views and the board agent's connector views each reach their own `mcp-apps/` route.
    // A connector's view is withheld without the proxy, as in `Assistant.tsx`.
    registerMcpApps(chat as unknown as Parameters<typeof registerMcpApps>[0], {
      url: () => `${chat.endpoint}mcp-apps/`,
      sandboxProxyUrl: SANDBOX_PROXY_URL,
    });

    // The board's catalog, so a board thread opened here draws its surfaces too. Posted to
    // whichever agent is in front; one whose mount has A2UI off is not offered the tool.
    const stopPosting = registerA2ui(chat as unknown as Parameters<typeof registerA2ui>[0], {
      catalog: boardCatalog,
      blockRemoteImages: true,
    });

    // `/home?agent=mcp&thread=<id>` opens that thread once the directory lists its agent:
    // how a child-session link on the board's own chat lands here.
    const wanted = new URLSearchParams(window.location.search);
    let pending =
      wanted.get("agent") !== null && wanted.get("thread") !== null
        ? { agent: wanted.get("agent") as string, thread: wanted.get("thread") as string }
        : null;

    // Chat about this, on a pinned widget: the agent that can read it comes to the front
    // first. Its conversation is restored some time after the switch, and the chat drops a
    // reference given before that as belonging to the last one, so it waits for the thread.
    let about: WidgetReference | null = null;
    let restored = false;
    const giveAbout = () => {
      if (about !== null && restored && provider.agent === WIDGETS_AGENT) {
        chat.chatAbout(about);
        about = null;
      }
    };
    chat.addEventListener(THREAD_EVENT, () => {
      restored = true;
      giveAbout();
    });
    provider.addEventListener(CHAT_ABOUT_EVENT, (event) => {
      about = (event as CustomEvent<WidgetReference>).detail;
      if (provider.agent !== WIDGETS_AGENT) {
        provider.agent = WIDGETS_AGENT;
      }
      giveAbout();
    });

    provider.append(rail, chat);
    provider.addEventListener("ag-ui-agents-change", (event) => {
      const listed = (event as CustomEvent<{ agents: Entry[] }>).detail.agents;
      setAgents(listed);
      setCurrent(provider.agent);
      const target = pending;
      if (target !== null && listed.some((entry) => entry.id === target.agent)) {
        pending = null;
        void provider.openThread(target.agent, target.thread);
      }
    });
    provider.addEventListener("ag-ui-agent-change", (event) => {
      const { id } = (event as CustomEvent<{ agent: Entry }>).detail.agent;
      setCurrent(id);
      restored = false;
      if (id !== WIDGETS_AGENT) {
        about = null;
      }
    });

    // The badge sits outside the provider, in the header, bound by the provider's id.
    const badge = document.createElement("ag-ui-inbox");
    badge.setAttribute("agents", "home");

    // A rail of rows when there is room, a strip of pills when there is not.
    const narrow = window.matchMedia(NARROW);
    const fit = () => threads.setAttribute("variant", narrow.matches ? "pills" : "list");
    fit();
    // Folded in the strip, where an open card would push the conversations out of sight.
    pinned.open = !narrow.matches;
    narrow.addEventListener("change", fit);

    host.current?.appendChild(provider);
    providerRef.current = provider;
    badgeHost.current?.appendChild(badge);
    return () => {
      providerRef.current = null;
      narrow.removeEventListener("change", fit);
      badge.remove();
      stopPosting();
      provider.remove();
    };
  }, []);

  return (
    <div className="home">
      <header className="topbar home-header">
        <h1>Agents home</h1>
        <nav>
          <button type="button" onClick={onBoard}>
            Scheduling board
          </button>
        </nav>
        <label>
          <span className="home-label">Agent </span>
          <select
            value={current ?? ""}
            onChange={(event) => {
              if (providerRef.current !== null) {
                providerRef.current.agent = event.target.value;
              }
            }}
          >
            {agents.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
              </option>
            ))}
          </select>
        </label>
        <div className="home-badge" ref={badgeHost} />
      </header>
      <div ref={host} />
    </div>
  );
}
