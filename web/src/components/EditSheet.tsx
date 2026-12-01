import { useEffect, useState } from "preact/hooks";
import { type ChecklistItem, REPEAT_LABELS, type Repeat, repeatLabel, type Task } from "../api";
import { beforeLabel, dayKey, fromInput, quickPicks, toInput, WEEKDAYS_MON, weekdayIndex } from "../format";
import { Icon } from "../icons";
import { addList, type Changes, closeTask, editing, me, now, saveTask } from "../state";
import { Sheet, Group, isShared } from "./ui";

/** Minutes before the time: the usual choices for "Напомнить". */
const BEFORE_PICKS = [0, 10, 30, 60, 1440];

export function EditSheet({ task, askWhen }: { task: Task; askWhen: boolean }) {
  const [text, setText] = useState(task.text);
  const [due, setDue] = useState<number | null>(task.due_at);
  const [repeat, setRepeat] = useState<Repeat | null>(task.repeat);
  const [every, setEvery] = useState(task.repeat_every || 1);
  const [days, setDays] = useState<number[]>(task.repeat_days ?? []);
  const [before, setBefore] = useState(task.remind_before ?? 0);
  const [assignee, setAssignee] = useState(task.assignee_id);
  const [inList, setInList] = useState<number | null>(task.list_id);
  const [someday, setSomeday] = useState(task.someday);
  const [important, setImportant] = useState(task.important);
  const [plannedOn, setPlannedOn] = useState<string | null>(task.planned_on);
  const [notes, setNotes] = useState(task.notes);
  const [items, setItems] = useState<ChecklistItem[]>(task.checklist);
  const [newItem, setNewItem] = useState("");
  const today = dayKey(now.value);
  const [busy, setBusy] = useState(false);
  const lists = me.value?.lists ?? [];
  const people = me.value?.people ?? [];
  const close = () => (editing.value = null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("keydown", onKey);
    // Inside Telegram, its Back button closes the sheet.
    const back = window.Telegram?.WebApp?.BackButton;
    back?.onClick(close);
    back?.show();
    return () => {
      document.removeEventListener("keydown", onKey);
      back?.offClick(close);
      back?.hide();
    };
  }, []);

  function pickTime(ts: number | null, laterOnPurpose = false) {
    setDue(ts);
    setSomeday(ts === null && laterOnPurpose);
    if (ts === null) setRepeat(null);
  }

  // Two days or more: "по вт, чт", every week; one day is just weekly.
  const onDays = due !== null && repeat === "weekly" && days.length >= 2;

  function toggleDay(d: number) {
    let next = days.includes(d) ? days.filter((x) => x !== d) : [...days, d];
    // The first tap: the due date's own weekday too, so the first time fits the pattern.
    if (days.length === 0 && due !== null && !next.includes(weekdayIndex(due))) next.push(weekdayIndex(due));
    setDays(next.sort((a, b) => a - b));
  }

  async function newList() {
    const name = prompt("Название нового списка");
    if (!name?.trim()) return;
    const made = await addList(name.trim());
    if (made) setInList(made.id);
  }

  async function save() {
    if (!text.trim()) return;
    setBusy(true);
    const changes: Changes = {};
    if (text.trim() !== task.text) changes.text = text.trim();
    if (due !== task.due_at) changes.due_at = due;
    if (repeat !== task.repeat) changes.repeat = due === null ? null : repeat;
    const sendEvery = onDays ? 1 : every;
    if (repeat && sendEvery !== task.repeat_every) changes.repeat_every = sendEvery;
    const sendDays = onDays ? days : [];
    if (JSON.stringify(sendDays) !== JSON.stringify(task.repeat_days ?? [])) changes.repeat_days = sendDays;
    const sendBefore = due === null ? 0 : before;
    if (sendBefore !== (task.remind_before ?? 0)) changes.remind_before = sendBefore;
    if (assignee !== task.assignee_id) changes.assignee_id = assignee;
    if (inList !== task.list_id) changes.list_id = inList;
    if (due === null && someday !== task.someday) changes.someday = someday;
    if (important !== task.important) changes.important = important;
    if (plannedOn !== task.planned_on) changes.planned_on = plannedOn;
    if (notes.trim() !== task.notes) changes.notes = notes.trim();
    const allItems = newItem.trim() ? [...items, { text: newItem.trim(), done: false }] : items;
    if (JSON.stringify(allItems) !== JSON.stringify(task.checklist)) changes.checklist = allItems;
    if (Object.keys(changes).length === 0 || (await saveTask(task, changes))) close();
    setBusy(false);
  }

  const chip = (on: boolean, small = true) => `chip ${small ? "small" : ""} ${on ? "on" : ""}`;

  return (
    <Sheet
      title={askWhen ? "Когда напомнить?" : "Задача"}
      onClose={close}
      footer={
        <>
          <button class="button danger" onClick={() => (close(), closeTask(task, "delete"))} disabled={busy}>
            <Icon name="trash" />
            Удалить
          </button>
          <button class="button primary" onClick={() => save()} disabled={busy || !text.trim()}>
            Сохранить
          </button>
        </>
      }
    >
      <textarea class="title-input" value={text} aria-label="Текст задачи" onInput={(e) => setText(e.currentTarget.value)} rows={2} maxLength={300} />
      <div class="chips toggles">
        <button class={`${chip(important, false)} warm`} aria-pressed={important} onClick={() => setImportant(!important)} disabled={busy}>
          <Icon name="star" filled={important} />
          Важно
        </button>
        <button
          class={`${chip(plannedOn === today, false)} warm`}
          aria-pressed={plannedOn === today}
          onClick={() => setPlannedOn(plannedOn === today ? null : today)}
          disabled={busy}
        >
          <Icon name="sun" />В мой день
        </button>
      </div>
      <Group icon="clock" label="Когда">
        <div class="chips">
          {quickPicks(now.value).map((pick) => (
            <button key={pick.label} class={chip(due === pick.ts)} onClick={() => pickTime(pick.ts)} disabled={busy}>
              {pick.label}
            </button>
          ))}
          <button class={chip(due === null && !someday)} onClick={() => pickTime(null)} disabled={busy}>
            <Icon name="inbox" />
            Во входящие
          </button>
          <button class={chip(due === null && someday)} onClick={() => pickTime(null, true)} disabled={busy}>
            <Icon name="cloud" />
            Когда-нибудь
          </button>
        </div>
        <label class="exact">
          <span>Точное время</span>
          <input
            class="input"
            type="datetime-local"
            value={due === null ? "" : toInput(due)}
            min={toInput(now.value)}
            onInput={(e) => setDue(fromInput(e.currentTarget.value))}
          />
        </label>
        <div class="group-title sub">
          <Icon name="bell" />
          Напомнить
        </div>
        <div class="chips">
          {BEFORE_PICKS.map((m) => (
            <button key={m} class={chip(before === m)} aria-pressed={before === m} onClick={() => setBefore(m)} disabled={busy || due === null}>
              {m === 0 ? "Вовремя" : beforeLabel(m)}
            </button>
          ))}
          {/* The AI can set any lead time: keep it on offer. */}
          {!BEFORE_PICKS.includes(task.remind_before ?? 0) && (
            <button
              class={chip(before === task.remind_before)}
              aria-pressed={before === task.remind_before}
              onClick={() => setBefore(task.remind_before)}
              disabled={busy || due === null}
            >
              {beforeLabel(task.remind_before)}
            </button>
          )}
        </div>
        <div class="group-title sub">
          <Icon name="repeat" />
          Повторять
        </div>
        <div class="chips">
          {([null, "daily", "weekdays", "weekly", "monthly", "yearly"] as (Repeat | null)[]).map((r) => (
            <button key={r ?? "once"} class={chip(repeat === r)} onClick={() => setRepeat(r)} disabled={busy || (r !== null && due === null)}>
              {r ? REPEAT_LABELS[r] : "Один раз"}
            </button>
          ))}
        </div>
        {repeat === "weekly" && due !== null && (
          <div class="chips days">
            {WEEKDAYS_MON.map((name, d) => (
              <button key={d} class={chip(days.includes(d))} aria-pressed={days.includes(d)} onClick={() => toggleDay(d)} disabled={busy}>
                {name}
              </button>
            ))}
          </div>
        )}
        {onDays && <p class="muted small">{repeatLabel("weekly", 1, days)}</p>}
        {repeat && repeat !== "weekdays" && !onDays && (
          <div class="row every">
            <span class="muted small">Раз в</span>
            <button class="icon-button small" aria-label="Чаще" onClick={() => setEvery(Math.max(1, every - 1))} disabled={busy || every <= 1}>
              −
            </button>
            <span class="every-value">{every}</span>
            <button class="icon-button small" aria-label="Реже" onClick={() => setEvery(Math.min(99, every + 1))} disabled={busy}>
              <Icon name="plus" />
            </button>
            <span class="muted small">— {repeatLabel(repeat, every)}</span>
          </div>
        )}
        {task.repeat && (task.done_30d ?? 0) > 0 && (
          <p class="muted small">
            Серия: {task.streak ?? 0} подряд · за 30 дней: {task.done_30d}
          </p>
        )}
      </Group>
      <Group icon="list" label="Список">
        <div class="chips">
          <button class={chip(inList === null)} onClick={() => setInList(null)} disabled={busy}>
            Без списка
          </button>
          {lists.map((l) => (
            <button key={l.id} class={chip(inList === l.id)} onClick={() => setInList(l.id)} disabled={busy}>
              {isShared(l) && <Icon name="users" />}
              {l.name}
            </button>
          ))}
          {task.list_id !== null && !lists.some((l) => l.id === task.list_id) && (
            <button class="chip small on" disabled>
              {task.list_name}
            </button>
          )}
          <button class="chip small dashed" onClick={newList} disabled={busy}>
            <Icon name="plus" />
            Новый
          </button>
        </div>
        {people.length > 1 && (
          <>
            <div class="group-title sub">
              <Icon name="user" />
              Кому напоминать
            </div>
            <div class="chips">
              {people.map((p) => (
                <button key={p.id} class={chip(assignee === p.id)} onClick={() => setAssignee(p.id)} disabled={busy}>
                  {p.id === me.value?.id ? "Мне" : p.name}
                </button>
              ))}
            </div>
          </>
        )}
      </Group>
      <Group icon="checklist" label={items.length > 0 ? `Чек-лист · ${items.filter((i) => i.done).length}/${items.length}` : "Чек-лист"}>
        {items.length > 0 && (
          <ul class="checklist">
            {items.map((item, i) => (
              <li key={i}>
                <label>
                  <input
                    class="visually-hidden"
                    type="checkbox"
                    checked={item.done}
                    onChange={() => setItems(items.map((it, j) => (j === i ? { ...it, done: !it.done } : it)))}
                  />
                  {/* Drawn, not native: the tick takes the theme's button text colour. */}
                  <span class="box" aria-hidden="true">
                    <Icon name="check" />
                  </span>
                  <span class={item.done ? "done" : ""}>{item.text}</span>
                </label>
                <button class="icon-button small" title="Убрать пункт" aria-label="Убрать пункт" onClick={() => setItems(items.filter((_, j) => j !== i))}>
                  <Icon name="x" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <input
          class="input"
          value={newItem}
          placeholder="Новый пункт — и Enter"
          aria-label="Новый пункт"
          enterKeyHint="done"
          maxLength={200}
          onInput={(e) => setNewItem(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && newItem.trim()) {
              e.preventDefault();
              setItems([...items, { text: newItem.trim(), done: false }]);
              setNewItem("");
            }
          }}
        />
      </Group>
      <Group icon="note" label="Заметка">
        <textarea
          class="input"
          value={notes}
          aria-label="Заметка"
          onInput={(e) => setNotes(e.currentTarget.value)}
          rows={3}
          maxLength={4000}
          placeholder="Телефон, ссылка, подробности…"
        />
      </Group>
    </Sheet>
  );
}
