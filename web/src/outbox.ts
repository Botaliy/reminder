// Changes to the «перечни» (the shopping list) work without the network: each
// is applied here at once and waits in a queue, kept across reloads, until the
// server takes it. In a shop with no signal the list still ticks.

import type { Task } from "./api";

export type Op =
  /** ids: the stand-in (negative) ids of the new items, until the server gives real ones. */
  | { kind: "add"; key: string; list_id: number; texts: string[]; ids: number[] }
  | { kind: "done" | "delete"; id: number }
  /** task: the item as it was, so it comes back even if it was deleted. */
  | { kind: "reopen"; id: number; task: Task }
  | { kind: "clear"; list_id: number };

/** What the «перечни» look like: open tasks, and «Купленное» (latest first). */
export type Shelf = { open: Task[]; bought: Task[] };

export type Ctx = { me: number; now: number; listName: (id: number) => string | null };

/** A new item as it'll look once saved. */
export function draftItem(id: number, text: string, listId: number, ctx: Ctx): Task {
  return {
    id, text, due_at: null, status: "open", nags: 0, created_at: ctx.now, done_at: null, repeat: null,
    owner_id: ctx.me, assignee_id: ctx.me, list_id: listId, list_name: ctx.listName(listId), someday: false,
    planned_on: null, important: false, notes: "", checklist: [], repeat_every: 1, is_copy: false, done_by: null,
    remind_before: 0, repeat_days: [], next_at: null, streak: 0, done_30d: 0,
  };
}

/** The shelf with one change applied; a change that finds nothing to change leaves it as it is. */
export function applyOp(shelf: Shelf, op: Op, ctx: Ctx): Shelf {
  switch (op.kind) {
    case "add": {
      const have = new Set(shelf.open.map((t) => t.id));
      const added = op.texts.map((text, i) => draftItem(op.ids[i], text, op.list_id, ctx)).filter((t) => !have.has(t.id));
      return { ...shelf, open: [...shelf.open, ...added] };
    }
    case "done": {
      const task = shelf.open.find((t) => t.id === op.id);
      if (!task) return shelf;
      const done: Task = { ...task, status: "done", done_at: ctx.now, done_by: ctx.me };
      return { open: shelf.open.filter((t) => t.id !== op.id), bought: [done, ...shelf.bought.filter((t) => t.id !== op.id)] };
    }
    case "delete":
      return { ...shelf, open: shelf.open.filter((t) => t.id !== op.id) };
    case "reopen": {
      const back: Task = { ...op.task, status: "open", done_at: null, done_by: null };
      return {
        open: [...shelf.open.filter((t) => t.id !== op.id), back],
        bought: shelf.bought.filter((t) => t.id !== op.id),
      };
    }
    case "clear":
      return { ...shelf, bought: shelf.bought.filter((t) => t.list_id !== op.list_id) };
  }
}

export function applyAll(shelf: Shelf, ops: Op[], ctx: Ctx): Shelf {
  return ops.reduce((s, op) => applyOp(s, op, ctx), shelf);
}

/** The ops after an "add" the server saved: its stand-in ids become the real
 * ones; an op still pointing at a stand-in that got no real id is dropped. */
export function remap(ops: Op[], ids: number[], real: number[]): Op[] {
  const map = new Map<number, number>();
  if (ids.length === real.length) ids.forEach((id, i) => map.set(id, real[i]));
  const out: Op[] = [];
  for (const op of ops) {
    if (op.kind === "add" || op.kind === "clear" || op.id >= 0) {
      out.push(op);
      continue;
    }
    const to = map.get(op.id);
    if (to === undefined) {
      if (ids.includes(op.id)) continue;
      out.push(op); // someone else's stand-in, from a later "add"
      continue;
    }
    out.push(op.kind === "reopen" ? { ...op, id: to, task: { ...op.task, id: to } } : { ...op, id: to });
  }
  return out;
}

/** Changes that cancel out before reaching the server: an item added and
 * deleted offline needn't be sent at all. */
export function squash(ops: Op[]): Op[] {
  const out = [...ops];
  for (let i = out.length - 1; i >= 0; i--) {
    const op = out[i];
    if (op.kind !== "delete" || op.id >= 0) continue;
    const at = out.findIndex((o) => o.kind === "add" && o.ids.includes(op.id));
    if (at < 0) continue;
    const add = out[at] as Extract<Op, { kind: "add" }>;
    const k = add.ids.indexOf(op.id);
    const ids = add.ids.filter((_, j) => j !== k);
    const texts = add.texts.filter((_, j) => j !== k);
    // Everything else about that item goes too.
    const rest = out.filter((o, j) => j !== i && !(o.kind !== "add" && o.kind !== "clear" && o.id === op.id));
    const idx = rest.indexOf(add);
    if (ids.length === 0) rest.splice(idx, 1);
    else rest[idx] = { ...add, ids, texts };
    return squash(rest);
  }
  return out;
}

/** Stand-in ids: negative, unlike the server's, and unique on this device. */
let lastTemp = 0;
export function tempId(): number {
  lastTemp = Math.min(lastTemp - 1, -Date.now() * 100);
  return lastTemp;
}

export function newKey(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
