import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { repeatLabel, type Task } from "../api";
import { beforeLabel, clock, dayKey, showDue, untilLabel } from "../format";
import { Icon } from "../icons";
import { closeTask, snoozing, editing, isQuick, listFilter, me, now, query, showToast, tab } from "../state";
import { Tick, personName } from "./ui";
import { useSwipe } from "./useSwipe";

/** How long the tick and the folding row take before the task leaves the list. */
const CLOSING_MS = 460;

export function TaskRow({ task }: { task: Task }) {
  const [closing, setClosing] = useState(false);
  const overdue = task.due_at !== null && task.due_at <= now.value;
  const myId = me.value?.id;
  // Under "Все" the group's title already says "когда-нибудь".
  const grouped = tab.value === "open" && !query.value.trim();
  const done = task.checklist.filter((i) => i.done).length;
  // Under a day of the week the date is in the title already.
  const timeOnly = tab.value === "week" && !query.value.trim() && !overdue;
  // Snoozed: overdue, no reminders sent yet, the next one still ahead.
  const snoozedTill = overdue && task.nags === 0 && task.next_at != null && task.next_at > now.value ? task.next_at : null;
  // An item of a «перечень» («молоко»): nothing to remind of or put off.
  const item = isQuick(task);
  const compact = item && task.due_at === null;
  const canSnooze = overdue && task.assignee_id === myId && !item;
  const streak = task.repeat ? (task.streak ?? 0) : 0;

  function complete() {
    if (closing) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return void closeTask(task, "done");
    setClosing(true);
    setTimeout(() => closeTask(task, "done"), CLOSING_MS);
  }

  function remove() {
    if (closing) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return void closeTask(task, "delete");
    setClosing(true);
    setTimeout(() => closeTask(task, "delete"), CLOSING_MS);
  }

  // Right: done, as the circle; left: snooze where the snooze button is, delete for an item of a «перечень».
  const onLeft = canSnooze ? () => (snoozing.value = task) : compact ? remove : null;
  const swipe = useSwipe({ onRight: complete, onLeft, disabled: closing });

  return (
    <li class={`task ${compact ? "compact" : ""} ${closing ? "closing" : ""} ${overdue && snoozedTill === null ? "overdue" : ""} ${swipe.side ? "swiping" : ""}`}>
      {swipe.side && (
        <span class={`swipe ${swipe.side} ${swipe.side === "left" && !canSnooze ? "delete" : ""} ${swipe.armed ? "armed" : ""}`} aria-hidden="true">
          <Icon name={swipe.side === "right" ? "check" : canSnooze ? "alarm" : "trash"} />
          {swipe.side === "right" ? "Готово" : canSnooze ? "Отложить" : "Удалить"}
        </span>
      )}
      <div class="task-in" ref={swipe.ref} {...swipe.handlers}>
        <button class="check" aria-label="Готово" onClick={complete}>
          <Tick />
        </button>
        <button
          class="body"
          onClick={() =>
            // Added offline, not on the server yet: nothing there to edit.
            task.id < 0 ? showToast("Пункт ещё не сохранён — откроется, когда будет связь") : (editing.value = { task, askWhen: false })
          }
        >
          <span class="text">{task.text}</span>
          {compact ? (
            <span class="meta">
              {task.owner_id !== myId && (
                <span class="m">
                  <Icon name="user" />
                  {personName(task.owner_id)}
                </span>
              )}
            </span>
          ) : (
            <span class="meta">
              {/* Snoozed: it's handled for now, so no red — just when it comes back. */}
              {snoozedTill !== null && (
                <span class="m">
                  <Icon name="alarm" />
                  отложено до {untilLabel(snoozedTill, now.value)}
                </span>
              )}
              {task.due_at !== null && snoozedTill === null && (
                <span class={`m when ${overdue ? "alert" : ""}`}>
                  <Icon name={overdue && task.nags > 0 ? "bell" : "clock"} />
                  {timeOnly ? clock(task.due_at) : showDue(task.due_at, now.value)}
                  {overdue && task.nags > 0 && " · напоминаю"}
                </span>
              )}
              {task.due_at !== null && !overdue && (task.remind_before ?? 0) > 0 && (
                <span class="m" title="Напомню заранее">
                  <Icon name="bell" />
                  {beforeLabel(task.remind_before)}
                </span>
              )}
              {task.due_at === null && task.someday && !grouped && (
                <span class="m">
                  <Icon name="cloud" />
                  когда-нибудь
                </span>
              )}
              {task.due_at === null && task.planned_on === dayKey(now.value) && tab.value !== "day" && (
                <span class="m warm" title="В моём дне">
                  <Icon name="sun" />
                  сегодня
                </span>
              )}
              {task.repeat && (
                <span class="m">
                  <Icon name="repeat" />
                  {repeatLabel(task.repeat, task.repeat_every, task.repeat_days ?? [])}
                </span>
              )}
              {streak >= 2 && (
                <span class="m warm" title={`Сделано ${streak} раз подряд`}>
                  <Icon name="flame" />
                  {streak}
                </span>
              )}
              {task.owner_id === myId && task.assignee_id !== myId ? (
                <span class="m">
                  <Icon name="arrowRight" />
                  {personName(task.assignee_id)}
                </span>
              ) : task.owner_id !== myId ? (
                <span class="m">
                  <Icon name="user" />
                  {task.assignee_id === myId ? `просит ${personName(task.owner_id)}` : personName(task.owner_id)}
                </span>
              ) : null}
              {task.list_name && listFilter.value === null && (
                <span class="m">
                  <Icon name="list" />
                  {task.list_name}
                </span>
              )}
              {task.checklist.length > 0 && (
                <span class="m">
                  <Icon name="checklist" />
                  {done}/{task.checklist.length}
                </span>
              )}
              {task.notes && (
                <span class="m" title="Есть заметка">
                  <Icon name="note" />
                </span>
              )}
            </span>
          )}
        </button>
        {task.important && (
          <span class="star" title="Важно">
            <Icon name="star" filled />
          </span>
        )}
        {canSnooze && (
          <button class={`icon-button small snooze ${snoozedTill !== null ? "quiet" : ""}`} title="Отложить" aria-label="Отложить" onClick={() => (snoozing.value = task)}>
            <Icon name="alarm" />
          </button>
        )}
      </div>
    </li>
  );
}

export function DoneRow({
  task,
  when,
  who,
  onTick,
  children,
}: {
  task: Task;
  when: string | null | 0;
  who?: string;
  /** The circle takes the tick back (an item of «Купленное»). */
  onTick?: () => void;
  children?: ComponentChildren;
}) {
  return (
    <li class="task done">
      <div class="task-in">
        {onTick ? (
          <button class="check checked" aria-label="Вернуть в список" onClick={onTick}>
            <Tick />
          </button>
        ) : (
          <span class="check checked">
            <Tick />
          </span>
        )}
        <span class="body">
          <span class="text">{task.text}</span>
          {(when || who) && (
            <span class="meta">
              {when && <span class="m">{when}</span>}
              {who && (
                <span class="m">
                  <Icon name="user" />
                  {who}
                </span>
              )}
            </span>
          )}
        </span>
        {children}
      </div>
    </li>
  );
}
