import { defineAnswer } from "@artooi/agents-web-components/answer";
import type { DetailedHTMLProps, DragEvent, HTMLAttributes } from "react";
import { authHeaders, type EventRow } from "../api";
import { eventElementId, formatHour } from "./calendar";
import { beginDrag, endDrag } from "./dragging";

// At module scope, not in an effect: React 19 sets `headers` as a property only
// when the element is already defined at commit, and as a string attribute otherwise.
defineAnswer();

const ANSWERS = "/answers/";
const TEAM_ANSWERS = "/answers/team/";
const HEADERS = authHeaders();

type AnswerProps = DetailedHTMLProps<HTMLAttributes<HTMLElement>, HTMLElement> & {
  src: string;
  skill: string;
  subject: string;
  version: string;
  headers: Record<string, string>;
};

declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "ag-ui-answer": AnswerProps;
    }
  }
}

interface Props {
  event: EventRow;
  selected: boolean;
  onSelect: (eventId: number) => void;
  compact?: boolean;
}

/**
 * One draggable card. The `id` attribute is what the agent addresses: it is the
 * same string `getPageMap` reports and `resolvePageTarget` resolves.
 *
 * A selected card offers two one-click answers. `version` is the row's
 * `updated_at`, so a move drops the answer shown. A move to another slot mounts the
 * card again with its panel closed, and the next open asks; a backlog reorder keeps the
 * card, so an open panel stays open, finds no answer for the new version and offers to
 * write one. The server resolves the version itself, so a stale page never reads a
 * stale answer.
 */
export function EventCard({ event, selected, onSelect, compact = false }: Props) {
  return (
    <article
      id={eventElementId(event.id)}
      className={`card${selected ? " card-selected" : ""}${compact ? " card-compact" : ""}`}
      draggable
      onDragStart={(dragEvent) => beginDrag(eventElementId(event.id), dragEvent.dataTransfer)}
      onDragEnd={endDrag}
      onClick={() => onSelect(event.id)}
      aria-label={event.title}
    >
      <span className="card-title">{event.title}</span>
      <span className="card-meta">
        {event.start_hour === null ? "unscheduled" : formatHour(event.start_hour)}
        {event.room === "" ? "" : ` · ${event.room}`}
      </span>
      {selected ? (
        // Its own drag source, cancelled, so pressing a trigger never drags the card.
        <div
          ref={revealOpenedAnswers}
          className="card-answers"
          draggable
          onDragStart={stopDrag}
          onClick={(clickEvent) => clickEvent.stopPropagation()}
        >
          <ag-ui-answer
            src={ANSWERS}
            skill="explain-event"
            subject={String(event.id)}
            version={event.updated_at}
            headers={HEADERS}
          >
            Explain
          </ag-ui-answer>
          <ag-ui-answer
            src={TEAM_ANSWERS}
            skill="event-brief"
            subject={String(event.id)}
            version={event.updated_at}
            headers={HEADERS}
          >
            Team brief
          </ag-ui-answer>
        </div>
      ) : null}
    </article>
  );
}

// The query of the stylesheet's phone layout, where the grid is too short to show an answer.
const PHONE = "(max-width: 720px) and (min-height: 480px)";

// The element announces its answer with events of its own, which React has no prop for.
function revealOpenedAnswers(box: HTMLDivElement) {
  const events = ["click", "ag-ui-answer-streaming", "ag-ui-answer-loaded"];
  const reveal = (event: Event) => {
    const { target } = event;
    // A click inside an open answer (copy, a rating, a link) must not move the grid.
    if (event.type === "click" && !onTrigger(event)) {
      return;
    }
    if (
      target instanceof HTMLElement &&
      target.matches("ag-ui-answer[open]") &&
      window.matchMedia(PHONE).matches
    ) {
      target.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  };
  events.forEach((name) => box.addEventListener(name, reveal));
  return () => events.forEach((name) => box.removeEventListener(name, reveal));
}

// The trigger is inside the element's open shadow root, so only the composed path shows it.
function onTrigger(event: Event): boolean {
  return event
    .composedPath()
    .some((node) => node instanceof Element && node.getAttribute("part") === "trigger");
}

function stopDrag(dragEvent: DragEvent) {
  dragEvent.preventDefault();
  dragEvent.stopPropagation();
}
