import { useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, REPEAT_LABELS, type Repeat, type Task } from "./api";
import { fromInput, quickPicks, showDue, toInput } from "./format";
import { disablePush, enablePush, pushState, type PushState } from "./push";
import {
  addList, addTask, type Changes, closeTask, doneTasks, editing, groups, listFilter, logout, me, now, offline,
  openTasks, reopenTask,
  saveTask, showTab, showToast, start, tab, toast,
} from "./state";
import { initDataStale, tgInitData } from "./telegram";

export function App() {
  if (me.value === undefined) return <div class="splash" />;
  if (me.value === null) return <Login />;
  return <Main />;
}

// --- login -----------------------------------------------------------------

function Login() {
  const [link, setLink] = useState<{ code: string; url: string } | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [problem, setProblem] = useState("");

  async function newCode() {
    try {
      const { code, link: url } = await api<{ code: string; link: string }>("POST", "login");
      setLink({ code, url });
      setProblem("");
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Не получилось");
    }
  }

  useEffect(() => {
    void newCode();
  }, []);

  // After the tap, ask every 2 seconds whether the bot got a "yes".
  useEffect(() => {
    if (!waiting || !link) return;
    const timer = setInterval(async () => {
      try {
        const { state } = await api<{ state: string }>("GET", `login/${link.code}`);
        if (state === "ok") {
          clearInterval(timer);
          await start();
        }
      } catch (error) {
        if (error instanceof ApiError && error.status === 410) {
          clearInterval(timer);
          setWaiting(false);
          await newCode();
        }
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [waiting, link]);

  return (
    <div class="login">
      <img class="login-icon" src="./icon.svg" alt="" width={88} height={88} />
      <h1>Напоминания</h1>
      <p class="muted">Записать, не забыть, получить напоминание вовремя.</p>
      {tgInitData() ? (
        <p class="problem">
          {initDataStale()
            ? "Приложение открыто слишком давно — закрой его и открой заново из бота."
            : "Тебя нет в списке пользователей этого бота."}
        </p>
      ) : (
        <>
          <a
            class={`button primary big ${link ? "" : "disabled"}`}
            href={link?.url}
            target="_blank"
            rel="noopener"
            onClick={() => setWaiting(true)}
          >
            Войти через Telegram
          </a>
          <p class="muted small">
            {waiting
              ? "Жду подтверждения в Telegram — нажми там «✅ Войти» и возвращайся сюда."
              : "Откроется бот и спросит, ты ли это."}
          </p>
        </>
      )}
      {problem && <p class="problem">{problem}</p>}
    </div>
  );
}

// --- the app ---------------------------------------------------------------

function Main() {
  // Back from Telegram or another app: the bot may have changed things.
  useEffect(() => {
    const onVisible = () => document.visibilityState === "visible" && void showTab(tab.value, true);
    document.addEventListener("visibilitychange", onVisible);
    const timer = setInterval(() => document.visibilityState === "visible" && void showTab(tab.value, true), 60_000);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      clearInterval(timer);
    };
  }, []);

  return (
    <div class="app">
      <header class="top">
        <h1>Напоминания</h1>
        {!tgInitData() && me.value?.id !== 0 && (
          <div class="top-actions">
            <PushToggle />
            <button class="link muted" onClick={() => confirm("Выйти из приложения на этом устройстве?") && logout()}>
              Выйти
            </button>
          </div>
        )}
      </header>
      {offline.value && <div class="offline">Нет связи — показываю, что было в прошлый раз</div>}
      <nav class="tabs">
        <button class={tab.value === "open" ? "active" : ""} onClick={() => showTab("open")}>
          Активные{openTasks.value.length > 0 && <span class="count">{openTasks.value.length}</span>}
        </button>
        <button class={tab.value === "done" ? "active" : ""} onClick={() => showTab("done")}>
          Сделано
        </button>
      </nav>
      {tab.value === "open" && <ListFilter />}
      <main>{tab.value === "open" ? <OpenList /> : <DoneList />}</main>
      {tab.value === "open" && <AddBar />}
      {editing.value && <EditSheet key={editing.value.task.id} task={editing.value.task} askWhen={editing.value.askWhen} />}
      {toast.value && (
        <div class="toast" role="status">
          <span>{toast.value.text}</span>
          {toast.value.undo && (
            <button class="link" onClick={toast.value.undo}>
              Отменить
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function personName(id: number): string {
  return me.value?.people.find((p) => p.id === id)?.name ?? "?";
}

/** The bell: reminders as notifications on this device. */
function PushToggle() {
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void pushState().then(setState);
  }, []);
  if (!me.value?.push_key || state === null || state === "unsupported") return null;

  async function toggle() {
    if (state === "install-first") {
      alert("Чтобы получать уведомления на iPhone, открой эту страницу в Safari → «Поделиться» → «На экран «Домой»», и запусти приложение оттуда.");
      return;
    }
    if (state === "denied") {
      alert("Уведомления запрещены в настройках браузера для этого сайта. Разреши их там и нажми ещё раз.");
      return;
    }
    setBusy(true);
    try {
      const next = state === "on" ? await disablePush() : await enablePush(me.value!.push_key!);
      setState(next);
      showToast(next === "on" ? "Уведомления включены" : next === "off" ? "Уведомления выключены" : "Уведомления запрещены");
    } catch {
      showToast("Не получилось включить уведомления");
    }
    setBusy(false);
  }

  return (
    <button
      class={`bell ${state === "on" ? "on" : ""}`}
      onClick={toggle}
      disabled={busy}
      title={state === "on" ? "Уведомления включены" : "Включить уведомления"}
      aria-label={state === "on" ? "Выключить уведомления" : "Включить уведомления"}
    >
      {state === "on" ? "🔔" : "🔕"}
    </button>
  );
}

/** Chips under the tabs: all, or one list. */
function ListFilter() {
  const lists = me.value?.lists ?? [];
  if (lists.length === 0) return null;
  const counts = new Map<number, number>();
  for (const t of openTasks.value) if (t.list_id !== null) counts.set(t.list_id, (counts.get(t.list_id) ?? 0) + 1);
  return (
    <div class="chips filter">
      <button class={`chip small ${listFilter.value === null ? "on" : ""}`} onClick={() => (listFilter.value = null)}>
        Все
      </button>
      {lists.map((l) => (
        <button key={l.id} class={`chip small ${listFilter.value === l.id ? "on" : ""}`} onClick={() => (listFilter.value = l.id)}>
          {l.name}
          {counts.get(l.id) ? <span class="chip-count">{counts.get(l.id)}</span> : null}
        </button>
      ))}
    </div>
  );
}

function OpenList() {
  if (openTasks.value.length === 0) {
    return (
      <div class="empty">
        <p>Пока ничего не запланировано.</p>
        <p class="muted">
          Напиши внизу, например: <i>завтра в 10 позвонить в банк</i>
        </p>
      </div>
    );
  }
  return (
    <>
      {groups.value.map((group) => (
        <section key={group.title}>
          <h2 class={group.tone === "alert" ? "alert" : ""}>{group.title}</h2>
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

function TaskRow({ task }: { task: Task }) {
  const overdue = task.due_at !== null && task.due_at <= now.value;
  const myId = me.value?.id;
  const people =
    task.owner_id === myId && task.assignee_id !== myId
      ? ` · → ${personName(task.assignee_id)}`
      : task.owner_id !== myId
        ? ` · просит ${personName(task.owner_id)}`
        : "";
  return (
    <li class="task">
      <button class="check" aria-label="Готово" onClick={() => closeTask(task, "done")} />
      <button class="body" onClick={() => (editing.value = { task, askWhen: false })}>
        <span class="text">{task.text}</span>
        <span class={`when ${overdue ? "alert" : ""}`}>
          {task.due_at === null ? (task.someday ? "когда-нибудь" : "без времени") : showDue(task.due_at, now.value)}
          {overdue && task.nags > 0 && " · напоминаю"}
          {task.repeat && ` · 🔁 ${REPEAT_LABELS[task.repeat].toLowerCase()}`}
          {people}
          {task.list_name && listFilter.value === null && ` · ${task.list_name}`}
        </span>
      </button>
    </li>
  );
}

function DoneList() {
  if (doneTasks.value.length === 0) return <div class="empty muted">Здесь появится то, что сделано.</div>;
  return (
    <ul class="tasks">
      {doneTasks.value.map((task) => (
        <li class="task done" key={task.id}>
          <span class="check checked" />
          <span class="body">
            <span class="text">{task.text}</span>
            {task.done_at && <span class="when">{showDue(task.done_at, now.value)}</span>}
          </span>
          <button class="link" onClick={() => reopenTask(task)}>
            Вернуть
          </button>
        </li>
      ))}
    </ul>
  );
}

function AddBar() {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: Event) {
    event.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    if (await addTask(value)) setText("");
    setBusy(false);
  }

  return (
    <form class="add" onSubmit={submit}>
      <input
        value={text}
        onInput={(e) => setText(e.currentTarget.value)}
        placeholder="Что и когда напомнить?"
        enterKeyHint="send"
        maxLength={500}
        disabled={busy}
        aria-label="Новая задача"
      />
      <button class="send" type="submit" disabled={busy || !text.trim()} aria-label="Добавить">
        {busy ? <span class="spinner" /> : "↑"}
      </button>
    </form>
  );
}

function EditSheet({ task, askWhen }: { task: Task; askWhen: boolean }) {
  const [text, setText] = useState(task.text);
  const [due, setDue] = useState<number | null>(task.due_at);
  const [repeat, setRepeat] = useState<Repeat | null>(task.repeat);
  const [assignee, setAssignee] = useState(task.assignee_id);
  const [inList, setInList] = useState<number | null>(task.list_id);
  const [someday, setSomeday] = useState(task.someday);
  const [busy, setBusy] = useState(false);
  const lists = me.value?.lists ?? [];
  const people = me.value?.people ?? [];
  const dialog = useRef<HTMLDivElement>(null);
  const close = () => (editing.value = null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  function pickTime(ts: number | null, laterOnPurpose = false) {
    setDue(ts);
    setSomeday(ts === null && laterOnPurpose);
    if (ts === null) setRepeat(null);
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
    if (assignee !== task.assignee_id) changes.assignee_id = assignee;
    if (inList !== task.list_id) changes.list_id = inList;
    if (due === null && someday !== task.someday) changes.someday = someday;
    if (Object.keys(changes).length === 0 || (await saveTask(task, changes))) close();
    setBusy(false);
  }

  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && close()}>
      <div class="sheet" role="dialog" aria-modal="true" ref={dialog}>
        <div class="sheet-head">
          <h2>{askWhen ? "Когда напомнить?" : "Задача"}</h2>
          <button class="link muted" onClick={close}>
            Закрыть
          </button>
        </div>
        <textarea value={text} onInput={(e) => setText(e.currentTarget.value)} rows={2} maxLength={300} />
        <div class="chips">
          {quickPicks(now.value).map((pick) => (
            <button key={pick.label} class={`chip ${due === pick.ts ? "on" : ""}`} onClick={() => pickTime(pick.ts)} disabled={busy}>
              {pick.label}
            </button>
          ))}
          <button class={`chip ${due === null && !someday ? "on" : ""}`} onClick={() => pickTime(null)} disabled={busy}>
            📥 Во входящие
          </button>
          <button class={`chip ${due === null && someday ? "on" : ""}`} onClick={() => pickTime(null, true)} disabled={busy}>
            💭 Когда-нибудь
          </button>
        </div>
        <label class="field">
          <span class="muted small">Или точное время</span>
          <input
            type="datetime-local"
            value={due === null ? "" : toInput(due)}
            min={toInput(now.value)}
            onInput={(e) => setDue(fromInput(e.currentTarget.value))}
          />
        </label>
        <div class="field">
          <span class="muted small">Повторять</span>
          <div class="chips">
            {([null, "daily", "weekdays", "weekly", "monthly"] as (Repeat | null)[]).map((r) => (
              <button
                key={r ?? "once"}
                class={`chip small ${repeat === r ? "on" : ""}`}
                onClick={() => setRepeat(r)}
                disabled={busy || (r !== null && due === null)}
              >
                {r ? REPEAT_LABELS[r] : "Один раз"}
              </button>
            ))}
          </div>
        </div>
        <div class="field">
          <span class="muted small">Список</span>
          <div class="chips">
            <button class={`chip small ${inList === null ? "on" : ""}`} onClick={() => setInList(null)} disabled={busy}>
              Без списка
            </button>
            {lists.map((l) => (
              <button key={l.id} class={`chip small ${inList === l.id ? "on" : ""}`} onClick={() => setInList(l.id)} disabled={busy}>
                {l.name}
              </button>
            ))}
            {task.list_id !== null && !lists.some((l) => l.id === task.list_id) && (
              <button class="chip small on" disabled>
                {task.list_name}
              </button>
            )}
            <button class="chip small" onClick={newList} disabled={busy}>
              ＋ Новый
            </button>
          </div>
        </div>
        {people.length > 1 && (
          <div class="field">
            <span class="muted small">Кому напоминать</span>
            <div class="chips">
              {people.map((p) => (
                <button key={p.id} class={`chip small ${assignee === p.id ? "on" : ""}`} onClick={() => setAssignee(p.id)} disabled={busy}>
                  {p.id === me.value?.id ? "Мне" : p.name}
                </button>
              ))}
            </div>
          </div>
        )}
        <div class="sheet-actions">
          <button class="button danger" onClick={() => (close(), closeTask(task, "delete"))} disabled={busy}>
            Удалить
          </button>
          <button class="button primary" onClick={() => save()} disabled={busy || !text.trim()}>
            Сохранить
          </button>
        </div>
      </div>
    </div>
  );
}
