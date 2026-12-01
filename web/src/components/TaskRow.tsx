import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { repeatLabel, type Task } from "../api";
import { beforeLabel, clock, dayKey, showDue, untilLabel } from "../format";
import { Icon } from "../icons";
import { closeTask, snoozing, editing, listFilter, me, now, query, tab } from "../state";
import { Tick, personName } from "./ui";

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

  function complete() {
    if (closing) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return void closeTask(task, "done");
    setClosing(true);
    setTimeout(() => closeTask(task, "done"), CLOSING_MS);
  }

  return (
    <li class={`task ${closing ? "closing" : ""} ${overdue && snoozedTill === null ? "overdue" : ""}`}>
      <div class="task-in">
        <button class="check" aria-label="Готово" onClick={complete}>
          <Tick />
        </button>
        <button class="body" onClick={() => (editing.value = { task, askWhen: false })}>
          <span class="text">{task.text}</span>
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
        </button>
        {task.important && (
          <span class="star" title="Важно">
            <Icon name="star" filled />
          </span>
        )}
        {overdue && task.assignee_id === myId && (
          <button class={`icon-button small snooze ${snoozedTill !== null ? "quiet" : ""}`} title="Отложить" aria-label="Отложить" onClick={() => (snoozing.value = task)}>
            <Icon name="alarm" />
          </button>
        )}
      </div>
    </li>
  );
}

export function DoneRow({ task, when, who, children }: { task: Task; when: string | null | 0; who?: string; children?: ComponentChildren }) {
  return (
    <li class="task done">
      <div class="task-in">
        <span class="check checked">
          <Tick />
        </span>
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
