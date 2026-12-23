// Writes the A2UI catalog this app posts to the backend, which gives it to the runs no page
// starts (`a2ui_catalog=` in `backend/agent/server.py`) and to the tests.
//
//   pnpm --dir react catalog
//
// Run it after a change to `src/assistant/boardCatalog.ts` or a new release of the component:
// a surface drawn from a catalog the page does not register is a notice, not a drawing.

import { writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const RECORDED = resolve(APP, "../backend/agent/board_catalog.json");

const vite = await createServer({
  root: APP,
  appType: "custom",
  logLevel: "error",
  server: { middlewareMode: true, ws: false, watch: null },
});
try {
  const { registerA2ui } = await vite.ssrLoadModule("@artooi/agents-web-components/a2ui");
  const { boardCatalog } = await vite.ssrLoadModule("/src/assistant/boardCatalog.ts");
  // A chat that only keeps what it is given: the document is the component's to build.
  let read;
  const chat = {
    run: async () => {},
    registerActivityRenderer: () => {},
    registerContext: (provide) => {
      read = provide;
      return () => {};
    },
  };
  registerA2ui(chat, { catalog: boardCatalog, blockRemoteImages: true });
  const [entry] = read();
  writeFileSync(RECORDED, `${JSON.stringify(JSON.parse(entry.value), null, 2)}\n`);
} finally {
  await vite.close();
}
