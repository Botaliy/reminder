import type { Task } from "../api";
import { clock, dayTitle, doneDayTitle, showDue } from "../format";
import { Icon } from "../icons";
import { doneMore, doneTasks, loadMoreDone, found, groups, listFilter, managingLists, me, myDay, now, openTasks, reopenTask, week } from "../state";
import { Empty, isShared, personName } from "./ui";
import { TaskRow, DoneRow } from "./TaskRow";

export function MyDay() {
  if (myDay.value.length === 0) {
    return (
      <Empty icon="sun" title="На сегодня чисто">
        Открой задачу во «Все» и нажми «В мой день» — или добавь новую внизу.
      </Empty>
    );
  }
  return (
    <ul class="tasks">
      {myDay.value.map((task) => (
        <TaskRow key={task.id} task={task} />
      ))}
    </ul>
  );
}

export function Week() {
  return (
    <>
      {week.value.map(({ noon, tasks }, i) => (
        <section class={`block ${tasks.length === 0 ? "free" : ""}`} key={noon}>
          <h2 class={`block-title ${i === 0 ? "today" : ""}`}>
            {dayTitle(noon, now.value)}
            {tasks.length === 0 && <span class="block-note">свободно</span>}
          </h2>
          {tasks.length > 0 && (
            <ul class="tasks">
              {tasks.map((task) => (
                <TaskRow key={task.id} task={task} />
              ))}
            </ul>
          )}
        </section>
      ))}
    </>
  );
}

export function SearchResults() {
  if (found.value.length === 0) return <Empty icon="search" title="Ничего не нашлось" />;
  return (
    <ul class="tasks">
      {found.value.map((task) =>
        task.status === "open" ? (
          <TaskRow key={task.id} task={task} />
        ) : (
          <DoneRow key={task.id} task={task} when={task.done_at && `сделано ${showDue(task.done_at, now.value)}`} />
        ),
      )}
    </ul>
  );
}

export function OpenList() {
  if (openTasks.value.length === 0) {
    return (
      <Empty icon="sparkles" title="Пока ничего не запланировано">
        Напиши внизу, например: <i>завтра в 10 позвонить в банк</i>
      </Empty>
    );
  }
  return (
    <>
      {groups.value.map((group) => (
        <section class="block" key={group.title}>
          <h2 class={`block-title ${group.tone === "alert" ? "alert" : ""}`}>
            {group.title}
            <span class="block-count">{group.tasks.length}</span>
          </h2>
          <ul class="tasks">
            {group.tasks.map((task) => (
              <TaskRow key={task.id} task={task} />
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

export function DoneList() {
  if (doneTasks.value.length === 0) return <Empty icon="check" title="Здесь появится то, что сделано" />;
  // By day, latest first (the server sends them in that order).
  const days: { title: string; tasks: Task[] }[] = [];
  for (const task of doneTasks.value) {
    const title = task.done_at ? doneDayTitle(task.done_at, now.value) : "Раньше";
    if (days.at(-1)?.title !== title) days.push({ title, tasks: [] });
    days.at(-1)!.tasks.push(task);
  }
  return (
    <>
      {days.map((day) => (
        <section class="block" key={day.title}>
          <h2 class="block-title">
            {day.title}
            <span class="block-count">{day.tasks.length}</span>
          </h2>
          <ul class="tasks">
            {day.tasks.map((task) => (
              <DoneRow
                key={task.id}
                task={task}
                when={task.done_at && clock(task.done_at)}
                who={task.done_by && task.done_by !== me.value?.id ? personName(task.done_by) : undefined}
              >
                {/* A done time of a repeating task: the task itself is already waiting for the next time. */}
                {!task.is_copy && (
                  <button class="link" onClick={() => reopenTask(task)}>
                    <Icon name="undo" />
                    Вернуть
                  </button>
                )}
              </DoneRow>
            ))}
          </ul>
        </section>
      ))}
      {doneMore.value && (
        <div class="more">
          <button class="button ghost" onClick={loadMoreDone}>
            Показать ещё
          </button>
        </div>
      )}
    </>
  );
}

/** Chips under the tabs: all, or one list. */
export function ListFilter() {
  const lists = me.value?.lists ?? [];
  if (lists.length === 0) return null;
  const counts = new Map<number, number>();
  for (const t of openTasks.value) if (t.list_id !== null) counts.set(t.list_id, (counts.get(t.list_id) ?? 0) + 1);
  return (
    <div class="chips filter">
      <button class={`chip ${listFilter.value === null ? "on" : ""}`} onClick={() => (listFilter.value = null)}>
        Все
      </button>
      {lists.map((l) => (
        <button key={l.id} class={`chip ${listFilter.value === l.id ? "on" : ""}`} onClick={() => (listFilter.value = l.id)}>
          {isShared(l) && <Icon name="users" />}
          {l.name}
          {counts.get(l.id) ? <span class="chip-count">{counts.get(l.id)}</span> : null}
        </button>
      ))}
      <button class="chip round" onClick={() => (managingLists.value = true)} title="Настроить списки" aria-label="Настроить списки">
        <Icon name="sliders" />
      </button>
    </div>
  );
}
