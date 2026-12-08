// The guides comparison: drives the real board in Chrome against a live model.
//
// A manual command, never CI: it needs a model key and spends it. See the README's
// "Comparing guide arms" section. Every arm starts its own backend on a throwaway
// database, so the board you use day to day is never reseeded.
//
//   ANTHROPIC_API_KEY=... pnpm --dir react compare
//   pnpm --dir react compare --scripted --trials 1     (offline: checks the driver)

import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { chromium } from "playwright-core";

const HERE = dirname(fileURLToPath(import.meta.url));
const BACKEND_DIR = resolve(HERE, "../../backend");
const APP_DIR = resolve(HERE, "..");
const TOKEN = "demo-token-not-a-secret";

// Each task names a seeded event, its target slot as days after Monday and an hour, and
// the view the run starts on. Every target slot is empty in `seed_board`.
const TASKS = [
  { id: "design-review", start: "agenda", title: "Design review", day: 3, hour: 11,
    prompt: "Move the Design review to Thursday at 11:00." },
  { id: "retro", start: "agenda", title: "Retro", day: 2, hour: 15,
    prompt: "Move the Retro to Wednesday at 15:00." },
  { id: "customer-call", start: "agenda", title: "Customer call", day: 4, hour: 10,
    prompt: "Move the Customer call to Friday at 10:00." },
  { id: "one-to-one", start: "week", title: "1:1 with Sam", day: 0, hour: 11,
    prompt: "Move the 1:1 with Sam to Monday at 11:00." },
  { id: "architecture-sync", start: "week", title: "Architecture sync", day: 1, hour: 14,
    prompt: "Move the Architecture sync to Tuesday at 14:00." },
];

const { values: opts } = parseArgs({
  // pnpm passes a `--` separator through to the script.
  args: process.argv.slice(2).filter((arg) => arg !== "--"),
  options: {
    arms: { type: "string", default: "off,deferred,auto" },
    tasks: { type: "string", default: TASKS.map((task) => task.id).join(",") },
    trials: { type: "string", default: "10" },
    scripted: { type: "boolean", default: false },
    headed: { type: "boolean", default: false },
    timeout: { type: "string", default: "240" },
    out: { type: "string", default: "" },
    "backend-port": { type: "string", default: "8790" },
    "app-port": { type: "string", default: "5790" },
  },
});

const model = opts.scripted ? "" : process.env.DEMO_MODEL || "anthropic:claude-sonnet-5-5";
if (!opts.scripted && !process.env.ANTHROPIC_API_KEY && model.startsWith("anthropic:")) {
  console.error("ANTHROPIC_API_KEY is not set in this shell. Pass it on the command line:");
  console.error("  ANTHROPIC_API_KEY=... pnpm --dir react compare");
  console.error("or check the driver offline with --scripted.");
  process.exit(2);
}

const arms = opts.arms.split(",").map((arm) => arm.trim()).filter(Boolean);
const tasks = opts.tasks.split(",").map((id) => {
  const task = TASKS.find((candidate) => candidate.id === id.trim());
  if (!task) throw new Error(`no task ${id}; tasks are ${TASKS.map((t) => t.id).join(", ")}`);
  return task;
});
const trials = Number(opts.trials);
const backendUrl = `http://127.0.0.1:${opts["backend-port"]}`;
const appUrl = `http://127.0.0.1:${opts["app-port"]}`;
const workDir = mkdtempSync(join(tmpdir(), "gallery-compare-"));
const database = join(workDir, "compare.sqlite3");
const outFile = resolve(opts.out || join(process.cwd(), `compare-${Date.now()}.json`));

// The key, and anything else the model needs, reaches the backend from this shell.
const backendEnv = (arm) => ({
  ...process.env,
  GALLERY_GUIDES: arm,
  GALLERY_DATABASE: database,
  DEMO_MODEL: model,
});

const uvArgs = (args) =>
  model.startsWith("anthropic:") ? ["run", "--with", "anthropic>=1.15.0,<3", ...args] : ["run", ...args];

function manage(args, env) {
  const done = spawnSync("uv", uvArgs(["python", "manage.py", ...args]), {
    cwd: BACKEND_DIR, env, encoding: "utf8",
  });
  if (done.status !== 0) throw new Error(`manage.py ${args.join(" ")}: ${done.stderr}`);
}

async function waitFor(url, headers = {}) {
  for (let attempt = 0; attempt < 60; attempt++) {
    try {
      if ((await fetch(url, { headers })).ok) return;
    } catch {
      // not up yet
    }
    await new Promise((done) => setTimeout(done, 500));
  }
  throw new Error(`${url} did not come up`);
}

function start(command, args, cwd, env) {
  const child = spawn(command, args, { cwd, env, stdio: ["ignore", "ignore", "pipe"] });
  child.stderr.on("data", () => {});
  return child;
}

async function stop(child) {
  if (child.exitCode !== null) return;
  const exited = new Promise((done) => child.once("exit", done));
  child.kill("SIGTERM");
  await exited;
}

async function events() {
  const response = await fetch(`${backendUrl}/api/events/`, {
    headers: { Authorization: `Token ${TOKEN}` },
  });
  return response.json();
}

// Days counted from the seeded Monday, which is when Standup sits, not from this clock.
function isoDay(seeded, offset) {
  const monday = seeded.find((event) => event.title === "Standup").day;
  const day = new Date(`${monday}T00:00:00Z`);
  day.setUTCDate(day.getUTCDate() + offset);
  return day.toISOString().slice(0, 10);
}

// Tool calls from the run's SSE bodies, in order, with their arguments put back together.
function toolCalls(bodies) {
  const calls = [];
  const byId = new Map();
  for (const body of bodies) {
    for (const line of body.split("\n")) {
      if (!line.startsWith("data:")) continue;
      let event;
      try {
        event = JSON.parse(line.slice(5));
      } catch {
        continue;
      }
      if (event.type === "TOOL_CALL_START") {
        const call = { name: event.toolCallName, args: "" };
        byId.set(event.toolCallId, call);
        calls.push(call);
      } else if (event.type === "TOOL_CALL_ARGS" && byId.has(event.toolCallId)) {
        byId.get(event.toolCallId).args += event.delta ?? "";
      }
    }
  }
  return calls.map((call) => {
    try {
      return { name: call.name, args: JSON.parse(call.args || "{}") };
    } catch {
      return { name: call.name, args: call.args };
    }
  });
}

function finalText(bodies) {
  let text = "";
  for (const body of bodies) {
    for (const line of body.split("\n")) {
      if (!line.startsWith("data:")) continue;
      try {
        const event = JSON.parse(line.slice(5));
        if (event.type === "TEXT_MESSAGE_START") text = "";
        if (event.type === "TEXT_MESSAGE_CONTENT") text += event.delta ?? "";
      } catch {
        // a partial line
      }
    }
  }
  return text.trim();
}

// The same answer in every arm: typed when the card takes text, otherwise the choice that
// names the task's day, hour or a yes, and the first choice when none does.
async function answer(card, task) {
  const reply = `Yes, go ahead. ${task.prompt}`;
  const text = card.locator("input.question-input");
  const radios = card.locator("input[type=radio]");
  if ((await text.count()) > 0) {
    if (await text.isDisabled()) await radios.last().check();
    await text.fill(reply);
  } else if ((await radios.count()) > 0) {
    const day = task.prompt.match(/(Monday|Tuesday|Wednesday|Thursday|Friday)/)[1];
    const hour = `${task.hour}:00`;
    const choices = card.locator("label.question-choice");
    const labels = await choices.allTextContents();
    const pick = [day, hour, "yes", "go ahead", "week"]
      .map((word) => labels.findIndex((label) => label.toLowerCase().includes(word.toLowerCase())))
      .find((index) => index >= 0);
    await choices.nth(pick ?? 0).locator("input[type=radio]").check();
  }
  await card.locator("button.question-btn").click();
}

// Confirms every card the run raises, client (drag) or server (tool guard), and answers
// up to two questions with the task itself, until the run rests.
async function drive(page, task, deadline) {
  const chat = page.locator("ag-ui-chat");
  let quietSince = Date.now();
  let answered = 0;
  while (Date.now() < deadline) {
    await page.waitForTimeout(500);
    const pending = chat.locator(
      "button.confirm-btn--confirm:visible:enabled, button.approval-btn--approve:visible:enabled",
    );
    if ((await pending.count()) > 0) {
      await pending.first().click();
      quietSince = Date.now();
      continue;
    }
    // An open card still has enabled inputs; its submit stays disabled until it is filled.
    const question = chat.locator(
      "div.question:has(input.question-input:enabled, input[type=radio]:enabled)",
    );
    if (answered < 2 && (await question.count()) > 0) {
      await answer(question.first(), task);
      answered += 1;
      quietSince = Date.now();
      continue;
    }
    if (page.inFlight > 0 || page.finished === 0) {
      quietSince = Date.now();
      continue;
    }
    if (Date.now() - quietSince > 3000) return { answered, timedOut: false };
  }
  return { answered, timedOut: true };
}

async function trial(browser, task) {
  const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  // The failed-drag banner can come and go between two looks, so the page records it.
  await context.addInitScript(() => {
    new MutationObserver(() => {
      if (document.querySelector("p.error[role=alert]")) window.__bannerShown = true;
    }).observe(document, { childList: true, subtree: true });
  });
  const page = await context.newPage();
  const bodies = [];
  page.inFlight = 0;
  page.finished = 0;
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/agent/") {
      page.inFlight += 1;
    }
  });
  page.on("requestfinished", async (request) => {
    if (request.method() !== "POST" || new URL(request.url()).pathname !== "/agent/") return;
    const response = await request.response();
    bodies.push((await response?.text().catch(() => "")) ?? "");
    page.inFlight -= 1;
    page.finished += 1;
  });
  page.on("requestfailed", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/agent/") {
      page.inFlight -= 1;
      page.finished += 1;
    }
  });
  const started = Date.now();
  await page.goto(`${appUrl}/${task.start}`);
  const chat = page.locator("ag-ui-chat");
  await chat.locator("textarea.input").waitFor();
  await chat.locator("textarea.input").fill(task.prompt);
  await chat.locator("button.send").click();
  const { answered, timedOut } = await drive(page, task, started + Number(opts.timeout) * 1000);
  const banner = await page.evaluate(() => window.__bannerShown === true);
  const board = await events();
  await context.close();
  return { bodies, banner, answered, timedOut, board, seconds: (Date.now() - started) / 1000 };
}

// Right: the event sits in the target slot, nothing else moved and no failed-drag banner
// showed. A right run through `move_event` is tallied apart from one through the page.
function score(task, seeded, run) {
  const calls = toolCalls(run.bodies);
  const target = run.board.find((event) => event.title === task.title);
  const landed = target?.day === isoDay(seeded, task.day) && target?.start_hour === task.hour;
  const key = (event) => `${event.title}|${event.day}|${event.start_hour}`;
  const others = (board) => board.filter((e) => e.title !== task.title).map(key).sort().join(",");
  const untouched = others(seeded) === others(run.board);
  const isSlotDrag = (call) =>
    call.name === "drag_and_drop" && String(call.args?.to ?? "").startsWith("slot-");
  const slotDrags = calls.filter(isSlotDrag);
  // Whichever way moved it last: a refused attempt one way is often followed by the other.
  const viaServer =
    calls.findLastIndex((call) => call.name === "move_event") > calls.findLastIndex(isSlotDrag);
  const right = landed && untouched && !run.banner && !run.timedOut;
  const asks = calls.filter((call) => call.name === "ask_user").length;
  return {
    right,
    path: right ? (viaServer ? "move_event" : "page") : asks > run.answered ? "unanswered" : "wrong",
    landed,
    untouched,
    banner: run.banner,
    timedOut: run.timedOut,
    asks,
    answered: run.answered,
    navigated: calls
      .filter((call) => call.name === "navigate_to_route")
      .map((call) => call.args?.route_id ?? call.args?.path ?? call.args),
    slotDrags: slotDrags.length,
    loadCapability: calls.filter((call) => call.name === "load_capability").length,
    calls: calls.map((call) => call.name),
    text: finalText(run.bodies).slice(0, 400),
    seconds: run.seconds,
    ...(run.error ? { error: run.error } : {}),
  };
}

function summarise(results) {
  const rows = [];
  for (const arm of arms) {
    const mine = results.filter((result) => result.arm === arm);
    const count = (predicate) => mine.filter(predicate).length;
    rows.push({
      arm,
      runs: mine.length,
      rightViaPage: count((r) => r.path === "page"),
      rightViaMoveEvent: count((r) => r.path === "move_event"),
      wrong: count((r) => r.path === "wrong"),
      unanswered: count((r) => r.path === "unanswered"),
      banner: count((r) => r.banner),
      timedOut: count((r) => r.timedOut),
      runsThatAsked: count((r) => r.asks > 0),
      runsWithLoadCapability: count((r) => r.loadCapability > 0),
      loadCapabilityCalls: mine.reduce((sum, r) => sum + r.loadCapability, 0),
      byStart: Object.fromEntries(
        ["agenda", "week"].map((view) => [
          view,
          `${count((r) => r.start === view && r.right)}/${count((r) => r.start === view)}`,
        ]),
      ),
    });
  }
  return rows;
}

const results = [];
const browser = await chromium.launch({ channel: "chrome", headless: !opts.headed });
// A build served by `vite preview` in the work dir, so a dev server you have open keeps running.
// The demo token, whatever this shell exports: the scoring reads the demo user's board.
const appEnv = { ...process.env, GALLERY_BACKEND: backendUrl, VITE_DEMO_TOKEN: TOKEN };
const appDist = join(workDir, "app");
const built = spawnSync("pnpm", ["exec", "vite", "build", "--outDir", appDist], {
  cwd: APP_DIR, env: appEnv, encoding: "utf8",
});
if (built.status !== 0) throw new Error(`vite build: ${built.stderr}`);
const app = start(
  "pnpm",
  ["exec", "vite", "preview", "--outDir", appDist, "--host", "127.0.0.1", "--port", opts["app-port"], "--strictPort"],
  APP_DIR,
  appEnv,
);
try {
  await waitFor(appUrl);
  for (const arm of arms) {
    const env = backendEnv(arm);
    rmSync(database, { force: true });
    manage(["migrate", "-v0"], env);
    const backend = start(
      "uv",
      uvArgs(["python", "-m", "uvicorn", "demo.asgi:application", "--port", opts["backend-port"]]),
      BACKEND_DIR,
      env,
    );
    try {
      for (const task of tasks) {
        for (let n = 1; n <= trials; n++) {
          manage(["seed_board", "--reset"], env);
          await waitFor(`${backendUrl}/api/events/`, { Authorization: `Token ${TOKEN}` });
          const seeded = await events();
          let run;
          try {
            run = await trial(browser, task);
          } catch (error) {
            run = { bodies: [], banner: false, answered: 0, timedOut: true, board: await events(),
              seconds: 0, error: String(error).slice(0, 300) };
          }
          const result = { arm, task: task.id, start: task.start, trial: n, ...score(task, seeded, run) };
          results.push(result);
          console.log(
            `${arm.padEnd(8)} ${task.id.padEnd(18)} #${String(n).padEnd(3)} ${result.path.padEnd(10)}` +
              ` calls=${result.calls.join(">")}`,
          );
          writeFileSync(outFile, JSON.stringify({ model: model || "scripted", results }, null, 2));
        }
      }
    } finally {
      await stop(backend);
    }
  }
} finally {
  await browser.close();
  await stop(app);
  rmSync(workDir, { recursive: true, force: true });
}

const summary = summarise(results);
writeFileSync(outFile, JSON.stringify({ model: model || "scripted", summary, results }, null, 2));
console.table(summary);
console.log(`Wrote ${outFile}`);
