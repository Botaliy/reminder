import { computed, signal } from "@preact/signals";
import { api, ApiError, type ChecklistItem, type List, type Me, type Repeat, type Task } from "./api";
import { atHour, dayKey, showDue, untilLabel } from "./format";
import { haptic } from "./telegram";

const SNAPSHOT_KEY = "reminders:tasks";
const ME_KEY = "reminders:me";

/** undefined: still finding out; null: needs to log in. */
export const me = signal<Me | null | undefined>(undefined);
export const openTasks = signal<Task[]>(loadSnapshot());
export const doneTasks = signal<Task[]>([]);
/** The server has older done tasks than those loaded. */
export const doneMore = signal(false);
const DONE_PAGE = 50;
export type Tab = "day" | "open" | "week" | "done";
export const tab = signal<Tab>("day");
/** Text in the search box; non-empty shows search results instead of the tab. */
export const query = signal("");
export const found = signal<Task[]>([]);
export const editing = signal<{ task: Task; askWhen: boolean } | null>(null);
/** An overdue task whose "Отложить" sheet is open. */
export const snoozing = signal<Task | null>(null);
export const offline = signal(false);
export const now = signal(nowSeconds());
/** Show one list only; null: all. */
export const listFilter = signal<number | null>(null);
export const toast = signal<{ text: string; undo?: () => void } | null>(null);

setInterval(() => (now.value = nowSeconds()), 20_000);

export function nowSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

function loadSnapshot(): Task[] {
  try {
    return JSON.parse(localStorage.getItem(SNAPSHOT_KEY) ?? "[]");
  } catch {
    return [];
  }
}

function setOpen(tasks: Task[]): void {
  const sorted = [...tasks].sort(
    (a, b) => (a.due_at === null ? 1 : 0) - (b.due_at === null ? 1 : 0) || (a.due_at ?? 0) - (b.due_at ?? 0) || a.id - b.id,
  );
  openTasks.value = sorted;
  localStorage.setItem(SNAPSHOT_KEY, JSON.stringify(sorted));
}

const byStar = (a: Task, b: Task) => Number(b.important) - Number(a.important);

/** Mine, for today: due today or overdue, or planned for today (or a day before, still open). */
export const myDay = computed(() => {
  const today = dayKey(now.value);
  const end = atHour(now.value, 0, 1);
  return openTasks.value
    .filter((t) => t.assignee_id === me.value?.id)
    .filter((t) => (t.due_at !== null && t.due_at < end) || (t.planned_on !== null && t.planned_on <= today))
    .sort((a, b) => byStar(a, b) || (a.due_at ?? Infinity) - (b.due_at ?? Infinity));
});

/** The next 7 days: what's due or planned on each. */
export const week = computed(() => {
  const days = Array.from({ length: 7 }, (_, i) => atHour(now.value, 12, i));
  return days.map((noon) => {
    const key = dayKey(noon);
    const tasks = openTasks.value.filter(
      (t) =>
        t.assignee_id === me.value?.id &&
        ((t.due_at !== null && dayKey(t.due_at) === key) || (t.due_at === null && t.planned_on === key)),
    );
    return { noon, tasks: tasks.sort(byStar) };
  });
});

export const groups = computed(() => {
  const t = now.value;
  const day = (ts: number) => {
    const d = new Date(ts * 1000);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  };
  const today = day(t);
  const myId = me.value?.id;
  const result: { title: string; tone?: "alert"; tasks: Task[] }[] = [
    { title: "Напоминаю", tone: "alert", tasks: [] },
    { title: "Сегодня", tasks: [] },
    { title: "Завтра", tasks: [] },
    { title: "Позже", tasks: [] },
    { title: "Входящие", tasks: [] },
    { title: "Когда-нибудь", tasks: [] },
    { title: "Попросил других", tasks: [] },
    { title: "В общих списках", tasks: [] },
  ];
  const only = listFilter.value;
  for (const task of openTasks.value) {
    if (only !== null && task.list_id !== only) continue;
    if (task.assignee_id !== myId && task.owner_id === myId) result[6].tasks.push(task);
    else if (task.assignee_id !== myId && task.owner_id !== myId) result[7].tasks.push(task);
    else if (task.due_at === null) result[task.someday ? 5 : 4].tasks.push(task);
    else if (task.due_at <= t) result[0].tasks.push(task);
    else if (day(task.due_at) === today) result[1].tasks.push(task);
    else if (day(task.due_at) - today <= 86_400_000 * 1.5) result[2].tasks.push(task);
    else result[3].tasks.push(task);
  }
  for (const g of result) g.tasks.sort(byStar);
  return result.filter((g) => g.tasks.length > 0);
});

let toastTimer: number | undefined;

export function showToast(text: string, undo?: () => void): void {
  clearTimeout(toastTimer);
  toast.value = { text, undo };
  toastTimer = window.setTimeout(() => (toast.value = null), undo ? 5000 : 3000);
}

function failed(error: unknown): void {
  if (error instanceof ApiError && error.status === 401) {
    me.value = null;
    return;
  }
  if (error instanceof ApiError && error.status === 0) offline.value = true;
  haptic("error");
  showToast(error instanceof Error ? error.message : "Что-то пошло не так");
}

function cachedMe(): Me | null {
  try {
    return JSON.parse(localStorage.getItem(ME_KEY) ?? "null");
  } catch {
    return null;
  }
}

export async function start(): Promise<void> {
  try {
    me.value = await api<Me>("GET", "me");
    localStorage.setItem(ME_KEY, JSON.stringify(me.value));
    await refresh();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) me.value = null;
    else if (error instanceof ApiError && error.status === 0) {
      // Offline at launch: the last known tasks, as the last known person.
      offline.value = true;
      me.value = cachedMe() ?? { id: 0, name: "", bot: "", people: [], push_key: null, lists: [] };
    } else failed(error);
  }
}

/** quiet: a background refresh (timer, back to the tab) — no toasts or buzz,
 * only the offline banner. */
export async function refresh(quiet = false): Promise<void> {
  if (offline.value && me.value?.id === 0) {
    // Started offline without a cached profile: get it now that we may be back.
    await start();
    return;
  }
  try {
    const open = await api<{ tasks: Task[] }>("GET", "tasks");
    setOpen(open.tasks);
    if (tab.value === "done") {
      const { tasks, more } = await api<{ tasks: Task[]; more: boolean }>("GET", "tasks?status=done");
      // Pages loaded with "Показать ещё" stay through a background refresh.
      const ids = new Set(tasks.map((t) => t.id));
      const last = tasks.at(-1)?.done_at ?? 0;
      const tail =
        more && doneTasks.value.length > DONE_PAGE ? doneTasks.value.filter((t) => !ids.has(t.id) && (t.done_at ?? 0) <= last) : [];
      doneTasks.value = [...tasks, ...tail];
      if (tail.length === 0) doneMore.value = more;
    }
    offline.value = false;
  } catch (error) {
    if (quiet && error instanceof ApiError && error.status === 0) offline.value = true;
    else failed(error);
  }
}

/** Free text, read by the AI on the server. True if it became a task. */
export async function addTask(text: string): Promise<boolean> {
  try {
    const response = await api<{
      task?: Task;
      more?: Task[];
      note?: string;
      command?: { answer: string; token: string | null };
    }>("POST", "tasks", { text });
    if (response.command) {
      // "перенеси всё рабочее на понедельник": an answer, maybe a plan to confirm.
      commandAnswer.value = response.command;
      return true;
    }
    const { task, note } = response as { task: Task; note?: string };
    const more = response.more ?? [];
    setOpen([...openTasks.value, task, ...more]);
    if (more.length > 0) {
      // "молоко, в 6 позвонить маме": several at once.
      haptic("success");
      showToast(`Добавлено задач: ${1 + more.length}`);
      if (task.due_at === null && !task.someday) editing.value = { task, askWhen: true };
      return true;
    }
    haptic("success");
    // How the AI read it, so a wrong time is noticed right away.
    const where = task.list_name ? ` · ${task.list_name}` : "";
    const whom = task.assignee_id !== me.value?.id ? ` · → ${me.value?.people.find((p) => p.id === task.assignee_id)?.name}` : "";
    if (note) showToast(note);
    else if (task.due_at !== null) showToast(`⏰ ${showDue(task.due_at, nowSeconds())}${whom}${where}`);
    else if (task.someday) showToast(`💭 Когда-нибудь${where}`);
    // No time and not "когда-нибудь": ask when.
    if (task.due_at === null && !task.someday) editing.value = { task, askWhen: true };
    return true;
  } catch (error) {
    failed(error);
    return false;
  }
}

export type Changes = {
  text?: string;
  due_at?: number | null;
  repeat?: Repeat | null;
  assignee_id?: number;
  list_id?: number | null;
  someday?: boolean;
  planned_on?: string | null;
  important?: boolean;
  notes?: string;
  checklist?: ChecklistItem[];
  repeat_every?: number;
  remind_before?: number;
  repeat_days?: number[];
};

let searchTimer: number | undefined;

/** Search as you type, on the server (open and done, text, notes, checklists). */
export function search(text: string): void {
  query.value = text;
  clearTimeout(searchTimer);
  if (!text.trim()) {
    found.value = [];
    return;
  }
  searchTimer = window.setTimeout(async () => {
    try {
      found.value = (await api<{ tasks: Task[] }>("GET", `tasks?q=${encodeURIComponent(text.trim())}`)).tasks;
    } catch (error) {
      failed(error);
    }
  }, 300);
}

export const managingLists = signal(false);
export const showingCalendar = signal(false);
export const showingSettings = signal(false);
/** The AI's answer to a command, with a token when there's a plan to confirm. */
export const commandAnswer = signal<{ answer: string; token: string | null } | null>(null);

export async function runPlan(token: string): Promise<void> {
  commandAnswer.value = null;
  try {
    const { answer } = await api<{ answer: string }>("POST", `commands/${token}`);
    showToast(answer);
    await refresh(true);
  } catch (error) {
    failed(error);
  }
}

export async function shareList(list: List, userId: number, on: boolean): Promise<void> {
  try {
    const { lists } = await api<{ lists: List[] }>("POST", `lists/${list.id}/share`, { user_id: userId, on });
    if (me.value) me.value = { ...me.value, lists };
    localStorage.setItem(ME_KEY, JSON.stringify(me.value));
    await refresh(true);
  } catch (error) {
    failed(error);
  }
}

export async function addList(name: string): Promise<List | null> {
  try {
    const { list, lists } = await api<{ list: List; lists: List[] }>("POST", "lists", { name });
    if (me.value) me.value = { ...me.value, lists };
    localStorage.setItem(ME_KEY, JSON.stringify(me.value));
    return list;
  } catch (error) {
    failed(error);
    return null;
  }
}

function replaceTask(saved: Task): void {
  setOpen(openTasks.value.map((t) => (t.id === saved.id ? saved : t)));
  found.value = found.value.map((t) => (t.id === saved.id ? saved : t));
}

export async function saveTask(task: Task, changes: Changes): Promise<boolean> {
  try {
    const { task: saved } = await api<{ task: Task }>("PATCH", `tasks/${task.id}`, changes);
    replaceTask(saved);
    return true;
  } catch (error) {
    failed(error);
    return false;
  }
}

export async function closeTask(task: Task, how: "done" | "delete"): Promise<void> {
  // Gone from the list at once; back if the server says no.
  setOpen(openTasks.value.filter((t) => t.id !== task.id));
  try {
    const { task: after, undo_id } = await api<{ task: Task; undo_id?: number }>("POST", `tasks/${task.id}/${how}`);
    haptic("success");
    // undo_id: for a repeating task, the done copy; reopening it puts the task back at this time.
    const undo = () => reopenTask(task, undo_id ?? task.id);
    if (after.status === "open") {
      // A repeating task: done this time, back with its next time.
      setOpen([...openTasks.value, after]);
      showToast("Готово, до следующего раза", undo);
    } else {
      showToast(how === "done" ? "Готово" : "Удалено", undo);
    }
  } catch (error) {
    setOpen([...openTasks.value, task]);
    failed(error);
  }
}

/** undoId: what to reopen — the task itself, or the done copy of a repeating one. */
export async function reopenTask(task: Task, undoId = task.id): Promise<void> {
  toast.value = null;
  try {
    const { task: reopened } = await api<{ task: Task }>("POST", `tasks/${undoId}/reopen`);
    setOpen([...openTasks.value.filter((t) => t.id !== task.id && t.id !== reopened.id), reopened]);
    doneTasks.value = doneTasks.value.filter((t) => t.id !== undoId);
  } catch (error) {
    failed(error);
  }
}

export async function snoozeTask(task: Task, how: { minutes: number } | { tomorrow: true }): Promise<void> {
  snoozing.value = null;
  try {
    const { task: saved } = await api<{ task: Task }>("POST", `tasks/${task.id}/snooze`, how);
    replaceTask(saved);
    haptic("success");
    const until = saved.next_at ?? saved.due_at;
    showToast(until === null ? "Отложено" : `Отложено до ${untilLabel(until, nowSeconds())}`);
  } catch (error) {
    failed(error);
  }
}

export async function loadMoreDone(): Promise<void> {
  try {
    const { tasks, more } = await api<{ tasks: Task[]; more: boolean }>("GET", `tasks?status=done&offset=${doneTasks.value.length}`);
    const ids = new Set(doneTasks.value.map((t) => t.id));
    doneTasks.value = [...doneTasks.value, ...tasks.filter((t) => !ids.has(t.id))];
    doneMore.value = more;
  } catch (error) {
    failed(error);
  }
}

export async function showTab(which: Tab, quiet = false): Promise<void> {
  tab.value = which;
  await refresh(quiet);
}

export async function logout(): Promise<void> {
  try {
    await api("POST", "logout");
  } finally {
    localStorage.removeItem(SNAPSHOT_KEY);
    localStorage.removeItem(ME_KEY);
    openTasks.value = [];
    me.value = null;
  }
}
