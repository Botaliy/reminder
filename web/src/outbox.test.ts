import { describe, expect, it } from "vitest";
import { suggestionsFor } from "./components/AddBar";
import { applyAll, draftItem, remap, squash, tempId, type Ctx, type Op, type Shelf } from "./outbox";

const ctx: Ctx = { me: 1, now: 1000, listName: () => "Покупки" };
const item = (id: number, text: string) => draftItem(id, text, 7, ctx);
const texts = (s: Shelf) => ({ open: s.open.map((t) => t.text), bought: s.bought.map((t) => t.text) });

describe("applyAll", () => {
  it("ticks, deletes, brings back and clears", () => {
    const shelf: Shelf = { open: [item(1, "молоко"), item(2, "хлеб"), item(3, "сыр")], bought: [] };
    const ops: Op[] = [
      { kind: "done", id: 1 },
      { kind: "done", id: 2 },
      { kind: "delete", id: 3 },
      { kind: "add", key: "k", list_id: 7, texts: ["яйца"], ids: [-5] },
    ];
    expect(texts(applyAll(shelf, ops, ctx))).toEqual({ open: ["яйца"], bought: ["хлеб", "молоко"] });
    const back = applyAll(shelf, [...ops, { kind: "reopen", id: 2, task: item(2, "хлеб") }, { kind: "clear", list_id: 7 }], ctx);
    expect(texts(back)).toEqual({ open: ["яйца", "хлеб"], bought: [] });
  });

  it("applied again on the server's copy changes nothing twice", () => {
    const ops: Op[] = [{ kind: "add", key: "k", list_id: 7, texts: ["яйца"], ids: [-5] }, { kind: "done", id: 1 }];
    const once = applyAll({ open: [item(1, "молоко")], bought: [] }, ops, ctx);
    expect(texts(applyAll(once, ops, ctx))).toEqual(texts(once));
  });
});

describe("remap", () => {
  it("moves later ops to the real ids", () => {
    const ops: Op[] = [
      { kind: "done", id: -1 },
      { kind: "reopen", id: -2, task: item(-2, "хлеб") },
      { kind: "done", id: 9 },
      { kind: "delete", id: -77 },
    ];
    const out = remap(ops, [-1, -2], [101, 102]);
    expect(out).toEqual([
      { kind: "done", id: 101 },
      { kind: "reopen", id: 102, task: { ...item(-2, "хлеб"), id: 102 } },
      { kind: "done", id: 9 },
      { kind: "delete", id: -77 },
    ]);
  });

  it("drops ops on items the server didn't take", () => {
    expect(remap([{ kind: "done", id: -1 }], [-1], [])).toEqual([]);
  });
});

describe("squash", () => {
  it("an item added and deleted offline is never sent", () => {
    const ops: Op[] = [
      { kind: "add", key: "k", list_id: 7, texts: ["молоко", "хлеб"], ids: [-1, -2] },
      { kind: "done", id: -1 },
      { kind: "delete", id: -1 },
      { kind: "add", key: "m", list_id: 7, texts: ["сыр"], ids: [-3] },
      { kind: "delete", id: -3 },
    ];
    expect(squash(ops)).toEqual([{ kind: "add", key: "k", list_id: 7, texts: ["хлеб"], ids: [-2] }]);
  });

  it("leaves saved items alone", () => {
    const ops: Op[] = [{ kind: "done", id: 5 }, { kind: "delete", id: 5 }];
    expect(squash(ops)).toEqual(ops);
  });
});

it("stand-in ids are negative and new every time", () => {
  const a = tempId();
  const b = tempId();
  expect(a).toBeLessThan(0);
  expect(b).toBeLessThan(a);
});

describe("suggestionsFor", () => {
  const all = ["молоко", "хлеб", "Масло", "сыр", "кефир"];
  it("skips what's in the list already", () => {
    expect(suggestionsFor(all, ["Молоко", "сыр"], "")).toEqual(["хлеб", "Масло", "кефир"]);
  });
  it("starts with what's being typed", () => {
    expect(suggestionsFor(all, [], "м")).toEqual(["молоко", "Масло"]);
    expect(suggestionsFor(all, [], "фи")).toEqual(["кефир"]);
    // Typed in full: nothing to suggest for it.
    expect(suggestionsFor(all, [], "хлеб")).toEqual([]);
  });
});
