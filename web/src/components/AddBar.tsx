import { useState } from "preact/hooks";
import { Icon } from "../icons";
import { addTask } from "../state";

export function AddBar() {
  const [text, setText] = useState("");
  // Requests in flight: the field stays usable (and the keyboard open) meanwhile.
  const [pending, setPending] = useState(0);
  const busy = pending > 0;

  async function submit(event: Event) {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    setText("");
    setPending((n) => n + 1);
    const ok = await addTask(value);
    setPending((n) => n - 1);
    // Not saved: give the text back, unless something new is being typed.
    if (!ok) setText((current) => current || value);
  }

  return (
    <form class="add" onSubmit={submit}>
      <div class="composer">
        <Icon name="sparkles" />
        <input
          value={text}
          onInput={(e) => setText(e.currentTarget.value)}
          placeholder="Что и когда напомнить?"
          enterKeyHint="send"
          maxLength={500}
          aria-label="Новая задача"
        />
        <button class="send" type="submit" disabled={!text.trim() && !busy} aria-label="Добавить">
          {busy ? <span class="spinner" /> : <Icon name="arrowUp" />}
        </button>
      </div>
    </form>
  );
}
