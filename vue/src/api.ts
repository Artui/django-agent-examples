/**
 * The board API, as the browser sees it.
 *
 * One token in one header, on every request — the same header the chat element
 * is given, so the board and the agent act as the same principal. The dev server
 * proxies `/api` and `/agent` to Django, so nothing here is cross-origin.
 */

export interface EventRow {
  id: number;
  title: string;
  room: string;
  day: string | null;
  start_hour: number | null;
  duration_hours: number;
  position: number;
  updated_at: string;
}

/** The demo token seeded by `manage.py seed_board`. Not a secret, by design. */
export const DEMO_TOKEN = readToken();

function readToken(): string {
  // Vite substitutes `import.meta.env.VITE_*` only where it is written out in
  // full: read through an alias, a set variable is silently ignored.
  // The `||` is load-bearing for the demo and wrong for anything else. It reads an
  // empty `VITE_DEMO_TOKEN=` as unset, where `??` kept the empty string and sent
  // `Token ` with no key. It is safe here because the fallback *is* the seeded
  // token and running with no configuration at all is the point. Rename this to a
  // real credential and the shape has to go with it: a build environment that
  // forgot the variable would otherwise succeed quietly and bake this literal into
  // every browser bundle. A value that matters should throw when it is missing,
  // not default.
  return import.meta.env.VITE_DEMO_TOKEN || "demo-token-not-a-secret";
}

export function authHeaders(): Record<string, string> {
  return { Authorization: `Token ${DEMO_TOKEN}` };
}

export class ApiError extends Error {}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: { ...authHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    // A business-rule failure arrives as 422 with the service's own message,
    // which is worth showing verbatim: it is the same sentence the agent gets
    // when it calls the operation as a tool.
    throw new ApiError(readDetail(payload) ?? `${path} failed (${response.status})`);
  }
  return payload as T;
}

function readDetail(payload: unknown): string | null {
  if (payload === null || typeof payload !== "object") {
    return null;
  }
  const record = payload as Record<string, unknown>;
  if (typeof record["detail"] === "string") {
    return record["detail"];
  }
  const first = Object.values(record)[0];
  if (Array.isArray(first) && typeof first[0] === "string") {
    return first[0];
  }
  return typeof first === "string" ? first : null;
}

export async function listEvents(): Promise<EventRow[]> {
  const response = await fetch("/api/events/", { headers: authHeaders() });
  if (!response.ok) {
    throw new ApiError(`Could not load the board (${response.status})`);
  }
  return (await response.json()) as EventRow[];
}

export function moveEvent(
  eventId: number,
  day: string | null,
  startHour: number | null,
): Promise<EventRow> {
  return post<EventRow>("/api/events/move/", {
    event_id: eventId,
    day,
    start_hour: startHour,
  });
}

export function reorderEvent(eventId: number, beforeEventId: number | null): Promise<EventRow> {
  return post<EventRow>("/api/events/reorder/", {
    event_id: eventId,
    before_event_id: beforeEventId,
  });
}

// MCP Apps views are framed through the backend's proxy page, on its own origin rather
// than this dev server's, so a view is never same-origin with the app. The component
// draws a connector's view only through it.
export const SANDBOX_PROXY_URL = "http://127.0.0.1:8000/sandbox-proxy/";
