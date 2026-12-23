import { useEffect, useState } from "react";
import { type Impersonation, SUPPORT_URL, watchImpersonation } from "./impersonation";

export function ImpersonationBanner() {
  const [viewing, setViewing] = useState<Impersonation | null>(null);
  useEffect(() => watchImpersonation(setViewing), []);
  return viewing === null ? null : (
    <p className="impersonation" role="status">
      Signed in as {viewing.actor}, viewing {viewing.subject}'s board.{" "}
      <a href={SUPPORT_URL} target="_blank" rel="noreferrer">
        Stop on the support page
      </a>
    </p>
  );
}
