/**
 * Whether the token's user is viewing the board as somebody else.
 *
 * The switch lives on the backend and is asked for, never chosen, here: nothing this
 * app sends names a person. It is read again when the window regains focus, because it
 * is changed on the backend's own page, in another tab. A changed answer reloads the
 * page, since the board and the chat on screen are then somebody else's.
 */

import { authHeaders } from "./api";

export interface Impersonation {
  actor: string;
  subject: string;
}

/** Where to stop. The backend's own origin, whose session signs in to that page. */
export const SUPPORT_URL = "http://127.0.0.1:8000/support/";

/** Tells `show` the answer at load, and keeps watching until the returned function is called. */
export function watchImpersonation(show: (viewing: Impersonation | null) => void): () => void {
  let atLoad: string | null = null;
  const read = async (): Promise<void> => {
    const response = await fetch("/api/impersonation/", {
      headers: authHeaders(),
    }).catch(() => null);
    if (response === null || !response.ok) {
      return;
    }
    const viewing = (await response.json()) as Impersonation | null;
    const answer = JSON.stringify(viewing);
    if (atLoad === null) {
      atLoad = answer;
      show(viewing);
    } else if (answer !== atLoad) {
      window.location.reload();
    }
  };
  const onFocus = (): void => void read();
  void read();
  window.addEventListener("focus", onFocus);
  return () => window.removeEventListener("focus", onFocus);
}
