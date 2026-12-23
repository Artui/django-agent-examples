/**
 * The gallery's A2UI catalog: the component's basic one, its Chart, and one of this app's own.
 *
 * A surface the agent draws names components from here and nothing else, so a host
 * widens what can be drawn by adding to this object, never by accepting markup. The
 * schema is what the agent reads, and the renderer is what the page draws.
 *
 * It is exported as one object because every place that draws a stored surface needs
 * the same one: a surface keeps the catalog id it was drawn under. A change that
 * breaks a drawn surface takes a new id.
 *
 * The backend holds the document this makes, for the runs no page starts. After a change
 * here, `pnpm catalog` records it again in `backend/agent/board_catalog.json`.
 */

import { chartComponent, type registerA2ui } from "@artooi/agents-web-components/a2ui";
import "./surfaces.css";

type HostCatalog = NonNullable<NonNullable<Parameters<typeof registerA2ui>[1]>["catalog"]>;
type Renderer = HostCatalog["renderers"][string];

const DYNAMIC_STRING = { $ref: "DynamicString" };
const DYNAMIC_NUMBER = { $ref: "DynamicNumber" };

/** A finite number, or undefined where there is none: the data is the agent's, so never throw. */
function amount(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function words(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

/**
 * LoadBar's look, set on its own elements: a list of saved widgets does not pass its
 * cards' surface parts on, so `::part()` rules would style the chat's bars and no others.
 * Colours are the component's tokens, so both colour schemes follow the page.
 */
const LOOK = {
  root: "display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px; align-items: baseline",
  label: "overflow-wrap: anywhere",
  value: "color: var(--ag-ui-muted); font-variant-numeric: tabular-nums",
  track:
    "grid-column: 1 / -1; block-size: 8px; border-radius: 4px; background: var(--ag-ui-border); overflow: hidden",
  fill: "block-size: 100%; border-radius: 4px; background: var(--ag-ui-accent)",
};

/**
 * One labelled bar. Each property is read through `scope.watch`, which is what
 * redraws it when the surface's data changes, and every word is set as text.
 */
const loadBar: Renderer = (component, scope) => {
  const root = document.createElement("div");
  root.style.cssText = LOOK.root;
  const piece = (role: Exclude<keyof typeof LOOK, "root">, tag = "span"): HTMLElement => {
    const element = document.createElement(tag);
    element.setAttribute("part", `a2ui-load-bar-${role}`);
    element.style.cssText = LOOK[role];
    return element;
  };
  const label = piece("label");
  const reading = piece("value");
  const track = piece("track", "div");
  const fill = piece("fill", "div");
  // The label and the reading already say it in words.
  track.setAttribute("aria-hidden", "true");
  track.append(fill);
  root.append(label, reading, track);

  let value: number | undefined;
  let max: number | undefined;
  let text = "";
  const draw = () => {
    let share = 0;
    if (value !== undefined && max !== undefined && max > 0) {
      share = Math.min(Math.max(value / max, 0), 1);
    }
    fill.style.inlineSize = `${share * 100}%`;
    // A dash, not 0: a value that could not be read is not an answer of none.
    reading.textContent = text !== "" ? text : value === undefined ? "–" : String(value);
  };
  scope.watch(component["label"], (read) => {
    label.textContent = words(read);
  });
  scope.watch(component["value"], (read) => {
    value = amount(read);
    draw();
  });
  scope.watch(component["max"], (read) => {
    max = amount(read);
    draw();
  });
  scope.watch(component["text"], (read) => {
    text = words(read);
    draw();
  });
  return root;
};

const chart = chartComponent();

export const boardCatalog: HostCatalog = {
  catalogId: "https://github.com/Artui/django-agent-examples/a2ui/board/v1",
  components: {
    ...chart.components,
    LoadBar: {
      description:
        "One labelled horizontal bar showing value against max. Repeat it over rows to compare amounts; give every bar the same max.",
      properties: {
        label: { ...DYNAMIC_STRING, description: "What the bar measures, such as a room." },
        value: { ...DYNAMIC_NUMBER, description: "The amount the bar shows." },
        max: { ...DYNAMIC_NUMBER, description: "The amount that fills the bar." },
        text: { ...DYNAMIC_STRING, description: "The amount in words; the bare value if left out." },
      },
      required: ["label", "value", "max"],
    },
  },
  renderers: { ...chart.renderers, LoadBar: loadBar },
};
