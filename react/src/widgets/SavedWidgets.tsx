import {
  WIDGET_ACTED_EVENT,
  WIDGET_ERROR_EVENT,
  WIDGET_SAVED_EVENT,
  type WidgetErrorDetail,
} from "@artooi/agents-web-components/widget";
import { useEffect, useRef } from "react";
import { createSavedWidgets } from "./widgetList";

export interface SavedWidgetsProps {
  /** What the chat's `read_board` answers. It throws where the board was not read, so a refresh draws no zeros. */
  readBoardState: () => unknown;
  /** Refetch the board: a widget's button may have written to it. */
  reload: () => void;
}

/** The surfaces this user saved, here or on the agents home, on the board they were drawn about. */
export function SavedWidgets(props: SavedWidgetsProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const latest = useRef(props);
  latest.current = props;

  useEffect(() => {
    const list = createSavedWidgets({
      noWidgets:
        'No saved widgets yet. Ask the assistant to "draw the hours per room", then press Save as a widget under the drawing.',
    });

    // The name the chat's `registerPageState({ name: "board" })` gives its read tool: the
    // server asks for a saved call by that name. `refreshable` lets a refresh run it with
    // nobody asked, which only a tool that changes nothing may say.
    list.registerTool({
      name: "read_board",
      description: 'Read the "board" state.',
      parameters: { type: "object", properties: {}, required: [] },
      refreshable: true,
      handler: () => latest.current.readBoardState(),
    });

    // Whatever the answer: a refusal can also mean the board moved on since the widget read it.
    list.addEventListener(WIDGET_ACTED_EVENT, () => latest.current.reload());
    // An action whose answer was lost may still have been done.
    list.addEventListener(WIDGET_ERROR_EVENT, (event) => {
      if ((event as CustomEvent<WidgetErrorDetail>).detail.during === "action") {
        latest.current.reload();
      }
    });

    // The chat fires it, and it bubbles.
    const saved = () => void list.reload();
    document.addEventListener(WIDGET_SAVED_EVENT, saved);

    host.current?.appendChild(list);
    return () => {
      document.removeEventListener(WIDGET_SAVED_EVENT, saved);
      list.remove();
    };
  }, []);

  return (
    <section className="saved-widgets" aria-labelledby="saved-widgets-title">
      <h2 id="saved-widgets-title">Saved widgets</h2>
      <div ref={host} />
    </section>
  );
}
