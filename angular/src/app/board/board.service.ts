/**
 * The board's state, as an injectable with signals.
 *
 * Same contract as the other apps in the gallery: signals instead of `useState`,
 * `computed` instead of `useMemo`. The agent sees the same seams either way.
 */

import { Injectable, computed, signal } from "@angular/core";
import { type EventRow, listEvents, moveEvent, reorderEvent } from "../api";

@Injectable({ providedIn: "root" })
export class BoardService {
  private readonly all = signal<EventRow[]>([]);

  readonly filter = signal<string>("all");
  readonly selection = signal<number | null>(null);
  private readonly loadError = signal<string | null>(null);
  private readonly refusal = signal<string | null>(null);
  readonly error = computed(() => this.refusal() ?? this.loadError());
  readonly loading = signal(true);
  /** True while a move is saving; reported in the page map so an agent can wait. */
  readonly saving = signal(false);

  readonly events = computed(() => {
    const room = this.filter();
    return room === "all" ? this.all() : this.all().filter((event) => event.room === room);
  });
  readonly scheduled = computed(() => this.events().filter((event) => event.day !== null));
  readonly backlog = computed(() =>
    this.events()
      .filter((event) => event.day === null)
      .sort((left, right) => left.position - right.position),
  );
  readonly rooms = computed(() =>
    [...new Set(this.all().map((event) => event.room).filter(Boolean))].sort(),
  );

  async reload(): Promise<void> {
    try {
      this.all.set(await listEvents());
      this.loadError.set(null);
    } catch (cause) {
      this.loadError.set(cause instanceof Error ? cause.message : String(cause));
    } finally {
      this.loading.set(false);
    }
  }

  private async persist(operation: Promise<EventRow>): Promise<void> {
    let refusal: string | null = null;
    this.saving.set(true);
    try {
      await operation;
    } catch (cause) {
      refusal = cause instanceof Error ? cause.message : String(cause);
    }
    // Kept apart from the load error: a reload when a run ends must not clear it.
    this.refusal.set(refusal);
    await this.reload();
    this.saving.set(false);
  }

  select(eventId: number | null): void {
    this.selection.set(eventId);
  }

  setFilter(room: string): void {
    this.filter.set(room);
  }

  schedule(eventId: number, day: string, hour: number): Promise<void> {
    return this.persist(moveEvent(eventId, day, hour));
  }

  unschedule(eventId: number): Promise<void> {
    return this.persist(moveEvent(eventId, null, null));
  }

  reorder(eventId: number, beforeEventId: number | null): Promise<void> {
    return this.persist(reorderEvent(eventId, beforeEventId));
  }

  at(day: string, hour: number): EventRow | undefined {
    return this.scheduled().find((event) => event.day === day && event.start_hour === hour);
  }

  snapshot() {
    return {
      saving: this.saving(),
      filter: this.filter(),
      selection: this.selection(),
      scheduled: this.scheduled(),
      backlog: this.backlog(),
    };
  }
}
