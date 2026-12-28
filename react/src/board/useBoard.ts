/**
 * The board's state, and the two mutations the page can perform.
 *
 * A drop persists immediately — which is what makes the agent's `drag_and_drop`
 * a durable action rather than a cosmetic one, and why the chat element gates it
 * behind a confirmation card.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { type EventRow, listEvents, moveEvent, reorderEvent } from "../api";

export type RoomFilter = "all" | string;

export interface BoardState {
  events: EventRow[];
  scheduled: EventRow[];
  backlog: EventRow[];
  rooms: string[];
  filter: RoomFilter;
  selection: number | null;
  error: string | null;
  loading: boolean;
  /** Whether the events have been read at least once: until then, none is not an empty board. */
  loaded: boolean;
  /**
   * True while a move is being saved. It is reported in the page map on purpose:
   * a page action returns as soon as it has dispatched the DOM event, so an
   * agent that reads the page straight afterwards can outrun the page's own
   * save and conclude that nothing happened. A page that says when it is busy is
   * a page an agent can wait for.
   */
  saving: boolean;
  setFilter: (room: RoomFilter) => void;
  select: (eventId: number | null) => void;
  schedule: (eventId: number, day: string, hour: number) => Promise<void>;
  unschedule: (eventId: number) => Promise<void>;
  reorder: (eventId: number, beforeEventId: number | null) => Promise<void>;
  reload: () => Promise<void>;
}

export function useBoard(): BoardState {
  const [events, setEvents] = useState<EventRow[]>([]);
  const [filter, setFilter] = useState<RoomFilter>("all");
  const [selection, select] = useState<number | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);

  const reload = useCallback(async () => {
    try {
      setEvents(await listEvents());
      setLoaded(true);
      setLoadError(null);
    } catch (cause) {
      setLoadError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const persist = useCallback(
    async (operation: Promise<EventRow>) => {
      let refused: string | null = null;
      setSaving(true);
      try {
        await operation;
      } catch (cause) {
        // The move was refused — a slot already taken, most likely. The page has
        // to say so itself: the agent's drag tool reports only that it dispatched
        // the drag, so this banner is how the refusal becomes visible.
        refused = cause instanceof Error ? cause.message : String(cause);
      }
      // Kept apart from the load error: the board also reloads when a run ends,
      // and that must not clear the refusal. The next move does.
      setRefusal(refused);
      await reload();
      setSaving(false);
    },
    [reload],
  );

  const filtered = useMemo(
    () => (filter === "all" ? events : events.filter((event) => event.room === filter)),
    [events, filter],
  );

  return {
    events: filtered,
    scheduled: filtered.filter((event) => event.day !== null),
    backlog: filtered
      .filter((event) => event.day === null)
      .sort((left, right) => left.position - right.position),
    rooms: [...new Set(events.map((event) => event.room).filter(Boolean))].sort(),
    filter,
    selection,
    error: refusal ?? loadError,
    loading,
    loaded,
    saving,
    setFilter,
    select,
    schedule: (eventId, day, hour) => persist(moveEvent(eventId, day, hour)),
    unschedule: (eventId) => persist(moveEvent(eventId, null, null)),
    reorder: (eventId, beforeEventId) => persist(reorderEvent(eventId, beforeEventId)),
    reload,
  };
}
