import { useState } from "preact/hooks";
import { splitItems } from "../format";
import { Icon } from "../icons";
import { addItems, addTask, quickList } from "../state";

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
    setPending((n) => n + 1);
    const ok = list ? await addItems(list, items) : await addTask(value);
    setPending((n) => n - 1);
    // Not saved: give the text back, unless something new is being typed.
    if (!ok) setText((current) => (current === rest ? value : current || value));
  }

  return (
    <form class="add" onSubmit={submit}>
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
