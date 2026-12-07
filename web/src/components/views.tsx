import type { Task } from "../api";
import { clock, dayTitle, doneDayTitle, showDue } from "../format";
import { Icon } from "../icons";
import { useEffect } from "preact/hooks";
import { bought, byAdded, clearBought, doneMore, doneTasks, doneToday, loadMoreDone, found, groups, listFilter, managingLists, me, myDay, now, openTasks, quickList, reopenTask, unbuy, week } from "../state";
import { Empty, isShared, personName } from "./ui";
import { TaskRow, DoneRow } from "./TaskRow";

export function MyDay() {
  const done = doneToday.value;
  const left = myDay.value.length;
  if (left === 0 && done > 0) {
    return (
      <Empty icon="check" title="На сегодня всё">
        Сделано: {done}
      </Empty>
    );
  }
  if (left === 0) {
    return (
      <Empty icon="sun" title="На сегодня чисто">
        Открой задачу во «Все» и нажми «В мой день» — или добавь новую внизу.
      </Empty>
    );
  }
  return (
    <>
      <Tally done={done} total={done + left} />
      <ul class="tasks">
        {myDay.value.map((task) => (
          <TaskRow key={task.id} task={task} />
        ))}
      </ul>
    </>
  );
}

/** "Сделано 2 из 5" and a thin bar: the day's progress, quietly. */
function Tally({ done, total }: { done: number; total: number }) {
  return (
    <div class="tally">
      <span class="tally-text">
        Сделано {done} из {total}
      </span>
      <div class="tally-bar" role="progressbar" aria-label="Сделано за сегодня" aria-valuemin={0} aria-valuemax={total} aria-valuenow={done}>
        <span style={{ width: `${(done / total) * 100}%` }} />
      </div>
    </div>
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
  if (quickList.value) return <QuickList />;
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
        <section class="block" key={group.key}>
          <h2 class={`block-title ${group.tone === "alert" ? "alert" : ""}`}>
            {group.quick && <Icon name="cart" />}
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

/** One «перечень»: its items in the order they were added, the composer below adds more,
 * and what's been ticked off stays below, crossed out, a tap away from coming back. */
function QuickList() {
  const list = quickList.value!;
  useWakeLock();
  const items = openTasks.value.filter((t) => t.list_id === list.id).sort(byAdded);
  const got = bought.value.filter((t) => t.list_id === list.id);
  return (
    <>
      {items.length === 0 ? (
        <Empty icon="cart" title={got.length > 0 ? "Всё куплено" : `В «${list.name}» пусто`}>
          {got.length === 0 && (
            <>
              Напиши внизу через запятую: <i>молоко, хлеб, сыр</i>
            </>
          )}
        </Empty>
      ) : (
        <ul class="tasks">
          {items.map((task) => (
            <TaskRow key={task.id} task={task} />
          ))}
        </ul>
      )}
      {got.length > 0 && (
        <section class="block bought">
          <h2 class="block-title">
            Купленное
            <span class="block-count">{got.length}</span>
            <button class="link block-action" onClick={() => clearBought(list)}>
              Убрать
            </button>
          </h2>
          <ul class="tasks">
            {got.map((task) => (
              <DoneRow
                key={task.id}
                task={task}
                when={null}
                who={task.done_by && task.done_by !== me.value?.id ? personName(task.done_by) : undefined}
                onTick={() => unbuy(task)}
              />
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

/** While a «перечень» is open the screen doesn't go dark: no unlocking the phone at every shelf. */
function useWakeLock() {
  useEffect(() => {
    if (!("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let gone = false;
    const take = async () => {
      if (document.visibilityState !== "visible" || (lock && !lock.released)) return;
      try {
        lock = await navigator.wakeLock.request("screen");
        if (gone) void lock.release();
      } catch {
        // Low battery, or not allowed here: the screen goes dark as usual.
      }
    };
    // The system lets go when the page is hidden: taken again on the way back.
    document.addEventListener("visibilitychange", take);
    void take();
    return () => {
      gone = true;
      document.removeEventListener("visibilitychange", take);
      void lock?.release();
    };
  }, []);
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
          {l.quick && <Icon name="cart" />}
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
