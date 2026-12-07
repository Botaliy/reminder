import { useState } from "preact/hooks";
import type { List } from "../api";
import { splitItems } from "../format";
import { Icon } from "../icons";
import { addItems, addTask, bought, openTasks, quickList, suggest } from "../state";

/** How many suggestions show above the composer. */
const SUGGESTIONS = 12;

/** What usually goes into the list and isn't in it now (nor just bought),
 * starting with what's being typed after the last comma. */
export function suggestionsFor(all: string[], have: string[], typed: string, max = SUGGESTIONS): string[] {
  const taken = new Set(have.map((t) => t.toLocaleLowerCase("ru")));
  const prefix = typed.trim().toLocaleLowerCase("ru");
  const fresh = all.filter((s) => !taken.has(s.toLocaleLowerCase("ru")));
  if (!prefix) return fresh.slice(0, max);
  const starts = fresh.filter((s) => s.toLocaleLowerCase("ru").startsWith(prefix));
  const inside = fresh.filter((s) => !starts.includes(s) && s.toLocaleLowerCase("ru").includes(prefix));
  return [...starts, ...inside].filter((s) => s.toLocaleLowerCase("ru") !== prefix).slice(0, max);
}

export function AddBar() {
  const [text, setText] = useState("");
  // Requests in flight: the field stays usable (and the keyboard open) meanwhile.
  const [pending, setPending] = useState(0);
  const busy = pending > 0;
  // A «перечень» picked under «Все»: items as typed, straight into it, no AI.
  const list = quickList.value;

  async function submit(event: Event) {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    const { items, rest } = list ? splitItems(value) : { items: [], rest: "" };
    if (list && items.length === 0) return setText("");
    // Over the limit: the rest waits in the field for the next send.
    setText(rest);
    if (list) {
      // Saved here at once (offline too), sent when it can be.
      addItems(list, items);
      return;
    }
    setPending((n) => n + 1);
    const ok = await addTask(value);
    setPending((n) => n - 1);
    // Not saved: give the text back, unless something new is being typed.
    if (!ok) setText((current) => (current === rest ? value : current || value));
  }

  return (
    <form class="add" onSubmit={submit}>
      {list && <Suggestions list={list} text={text} setText={setText} />}
      <div class="composer">
        <Icon name={list ? "cart" : "sparkles"} />
        <input
          value={text}
          onInput={(e) => setText(e.currentTarget.value)}
          placeholder={list ? `Добавить в «${list.name}»: молоко, хлеб…` : "Что и когда напомнить?"}
          enterKeyHint="send"
          maxLength={500}
          aria-label={list ? `Добавить в «${list.name}»` : "Новая задача"}
        />
        <button class="send" type="submit" disabled={!text.trim() && !busy} aria-label="Добавить">
          {busy ? <span class="spinner" /> : <Icon name="arrowUp" />}
        </button>
      </div>
    </form>
  );
}

/** Chips of what usually goes into the list: a tap adds it (and drops what was being typed for it). */
function Suggestions({ list, text, setText }: { list: List; text: string; setText: (text: string) => void }) {
  const cut = text.lastIndexOf(",");
  const typed = text.slice(cut + 1);
  const have = [...openTasks.value, ...bought.value].filter((t) => t.list_id === list.id).map((t) => t.text);
  const shown = suggestionsFor(suggest.value[String(list.id)] ?? [], have, typed);
  if (shown.length === 0) return null;
  return (
    <div class="chips suggest" role="group" aria-label="Часто добавляю">
      {shown.map((s) => (
        <button
          key={s}
          type="button"
          class="chip small"
          // Keeps the keyboard up: the field doesn't lose focus to the chip.
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            addItems(list, [s]);
            setText(typed.trim() ? text.slice(0, cut + 1).replace(/,\s*$/, "") : text);
          }}
        >
          <Icon name="plus" />
          {s}
        </button>
      ))}
    </div>
  );
}
