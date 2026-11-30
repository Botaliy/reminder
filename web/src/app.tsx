import { useEffect, useRef, useState } from "preact/hooks";
import { api, ApiError, type ChecklistItem, REPEAT_LABELS, type Repeat, type Task } from "./api";
import { dayKey, dayTitle, fromInput, quickPicks, showDue, toInput } from "./format";
import { disablePush, enablePush, pushState, type PushState } from "./push";
import {
  addList, addTask, type Changes, closeTask, commandAnswer, doneTasks, runPlan, showingCalendar, editing, found, groups, listFilter, logout, managingLists, me,
  myDay, now, shareList,
  offline, openTasks, query, reopenTask, search, type Tab, week,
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
      <header class={`top ${tgInitData() ? "in-telegram" : ""}`}>
        {/* Telegram shows the app's name itself. */}
        {!tgInitData() && <h1>Напоминания</h1>}
        {!tgInitData() && me.value?.id !== 0 && (
          <div class="top-actions">
            <PushToggle />
            <button class="bell" onClick={() => (showingCalendar.value = true)} title="Задачи в календаре" aria-label="Задачи в календаре">
              📅
            </button>
            <button class="link muted" onClick={() => confirm("Выйти из приложения на этом устройстве?") && logout()}>
              Выйти
            </button>
          </div>
        )}
      </header>
      {offline.value && <div class="offline">Нет связи — показываю, что было в прошлый раз</div>}
      <input
        class="search"
        type="search"
        placeholder="🔍 Поиск по задачам и заметкам"
        value={query.value}
        onInput={(e) => search(e.currentTarget.value)}
      />
      {query.value.trim() ? (
        <main>
          <SearchResults />
        </main>
      ) : (
        <>
          <nav class="tabs">
            {(
              [
                ["day", "Мой день", myDay.value.length],
                ["open", "Все", openTasks.value.length],
                ["week", "Неделя", 0],
                ["done", "Сделано", 0],
              ] as [Tab, string, number][]
            ).map(([key, label, count]) => (
              <button key={key} class={tab.value === key ? "active" : ""} onClick={() => showTab(key)}>
                {label}
                {count > 0 && <span class="count">{count}</span>}
              </button>
            ))}
          </nav>
          {tab.value === "open" && <ListFilter />}
          <main>
            {tab.value === "day" && <MyDay />}
            {tab.value === "open" && <OpenList />}
            {tab.value === "week" && <Week />}
            {tab.value === "done" && <DoneList />}
          </main>
        </>
      )}
      {tab.value !== "done" && <AddBar />}
      {managingLists.value && <ListsSheet />}
      {commandAnswer.value && <CommandSheet />}
      {showingCalendar.value && <CalendarSheet />}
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
          {l.members.length > 0 || l.owner_id !== me.value?.id ? " 👥" : ""}
          {counts.get(l.id) ? <span class="chip-count">{counts.get(l.id)}</span> : null}
        </button>
      ))}
      <button class="chip small" onClick={() => (managingLists.value = true)} aria-label="Настроить списки">
        ⚙︎
      </button>
    </div>
  );
}

/** The calendar subscription: a secret link for Apple or Google Calendar. */
function CalendarSheet() {
  const [links, setLinks] = useState<{ url: string; webcal: string } | null>(null);
  const close = () => (showingCalendar.value = false);
  useEffect(() => {
    api<{ url: string; webcal: string }>("GET", "calendar").then(setLinks, () => showToast("Не получилось получить ссылку"));
  }, []);

  async function renew() {
    if (!confirm("Сделать новую ссылку? Старая подписка перестанет обновляться, её надо будет заменить.")) return;
    setLinks(await api<{ url: string; webcal: string }>("POST", "calendar/new"));
    showToast("Новая ссылка готова");
  }

  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && close()}>
      <div class="sheet" role="dialog" aria-modal="true">
        <div class="sheet-head">
          <h2>📅 Задачи в календаре</h2>
          <button class="link muted" onClick={close}>
            Закрыть
          </button>
        </div>
        <p class="muted small">
          Подпишись — и задачи со временем и запланированные на день появятся в твоём календаре и будут обновляться сами.
        </p>
        {links && (
          <>
            <a class="button primary" href={links.webcal}>
              Открыть в Календаре (iPhone, Mac)
            </a>
            <input class="item-input" readOnly value={links.url} onFocus={(e) => e.currentTarget.select()} />
            <button class="button" onClick={() => navigator.clipboard.writeText(links.url).then(() => showToast("Скопировано"))}>
              Скопировать ссылку
            </button>
            <p class="muted small">
              Google: calendar.google.com → «Другие календари» → ＋ → «По URL» → вставить ссылку. Ссылка секретная: кто её знает, видит
              твои задачи.
            </p>
            <button class="link muted" onClick={renew}>
              Сделать новую ссылку
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/** What the AI made of a command: an answer, or a plan to confirm. */
function CommandSheet() {
  const command = commandAnswer.value!;
  const close = () => (commandAnswer.value = null);
  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && close()}>
      <div class="sheet" role="dialog" aria-modal="true">
        <p class="answer">🤖 {command.answer}</p>
        <div class="sheet-actions">
          {command.token ? (
            <>
              <button class="button" onClick={close}>
                Отмена
              </button>
              <button class="button primary" onClick={() => runPlan(command.token!)}>
                ✅ Сделать
              </button>
            </>
          ) : (
            <button class="button primary" onClick={close}>
              Понятно
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** Lists: who else sees each of mine; leaving one shared with me; a new one. */
function ListsSheet() {
  const [name, setName] = useState("");
  const myId = me.value?.id;
  const others = (me.value?.people ?? []).filter((p) => p.id !== myId);
  const close = () => (managingLists.value = false);
  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && close()}>
      <div class="sheet" role="dialog" aria-modal="true">
        <div class="sheet-head">
          <h2>Списки</h2>
          <button class="link muted" onClick={close}>
            Закрыть
          </button>
        </div>
        <ul class="lists">
          {(me.value?.lists ?? []).map((l) => (
            <li key={l.id}>
              <span class="list-name">{l.name}</span>
              {l.owner_id === myId ? (
                <span class="chips">
                  {others.map((p) => {
                    const on = l.members.includes(p.id);
                    return (
                      <button key={p.id} class={`chip small ${on ? "on" : ""}`} onClick={() => shareList(l, p.id, !on)}>
                        {on ? "👥 " : ""}
                        {p.name}
                      </button>
                    );
                  })}
                </span>
              ) : (
                <span class="chips">
                  <span class="muted small">список {personName(l.owner_id)}</span>
                  <button class="chip small" onClick={() => myId && confirm(`Выйти из списка «${l.name}»?`) && shareList(l, myId, false)}>
                    Выйти
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
        <button class="link" onClick={() => ((managingLists.value = false), (showingCalendar.value = true))}>
          📅 Задачи в календаре iPhone, Mac или Google
        </button>
        {others.length > 0 && <p class="muted small">Нажми на имя, чтобы открыть список: его задачи увидят оба, отмечать может любой.</p>}
        <form
          class="new-list"
          onSubmit={async (e) => {
            e.preventDefault();
            if (name.trim() && (await addList(name.trim()))) setName("");
          }}
        >
          <input class="item-input" value={name} placeholder="＋ Новый список" maxLength={40} onInput={(e) => setName(e.currentTarget.value)} />
        </form>
      </div>
    </div>
  );
}

function MyDay() {
  if (myDay.value.length === 0) {
    return (
      <div class="empty">
        <p>На сегодня ничего.</p>
        <p class="muted">Открой задачу во «Все» и нажми «☀️ В мой день» — или добавь новую внизу.</p>
      </div>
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

function Week() {
  return (
    <>
      {week.value.map(({ noon, tasks }) => (
        <section key={noon}>
          <h2>{dayTitle(noon, now.value)}</h2>
          {tasks.length === 0 ? (
            <p class="muted small day-empty">свободно</p>
          ) : (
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

function SearchResults() {
  if (found.value.length === 0) return <div class="empty muted">Ничего не нашлось.</div>;
  return (
    <ul class="tasks">
      {found.value.map((task) =>
        task.status === "open" ? (
          <TaskRow key={task.id} task={task} />
        ) : (
          <li class="task done" key={task.id}>
            <span class="check checked" />
            <span class="body">
              <span class="text">{task.text}</span>
              {task.done_at && <span class="when">сделано {showDue(task.done_at, now.value)}</span>}
            </span>
          </li>
        ),
      )}
    </ul>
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
      : task.owner_id !== myId && task.assignee_id === myId
        ? ` · просит ${personName(task.owner_id)}`
        : task.owner_id !== myId
          ? ` · ${personName(task.owner_id)}`
          : "";
  return (
    <li class="task">
      <button class="check" aria-label="Готово" onClick={() => closeTask(task, "done")} />
      <button class="body" onClick={() => (editing.value = { task, askWhen: false })}>
        <span class="text">
          {task.important && <span class="star">⭐ </span>}
          {task.text}
        </span>
        <span class={`when ${overdue ? "alert" : ""}`}>
          {task.due_at === null ? (task.someday ? "когда-нибудь" : "без времени") : showDue(task.due_at, now.value)}
          {overdue && task.nags > 0 && " · напоминаю"}
          {task.repeat && ` · 🔁 ${REPEAT_LABELS[task.repeat].toLowerCase()}`}
          {people}
          {task.list_name && listFilter.value === null && ` · ${task.list_name}`}
          {task.checklist.length > 0 && ` · ☑ ${task.checklist.filter((i) => i.done).length}/${task.checklist.length}`}
          {task.notes && " · 📝"}
          {task.due_at === null && task.planned_on === dayKey(now.value) && tab.value !== "day" && " · ☀️"}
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
      <input
        value={text}
        onInput={(e) => setText(e.currentTarget.value)}
        placeholder="Что и когда напомнить?"
        enterKeyHint="send"
        maxLength={500}
        aria-label="Новая задача"
      />
      <button class="send" type="submit" disabled={!text.trim() && !busy} aria-label="Добавить">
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
  const [important, setImportant] = useState(task.important);
  const [plannedOn, setPlannedOn] = useState<string | null>(task.planned_on);
  const [notes, setNotes] = useState(task.notes);
  const [items, setItems] = useState<ChecklistItem[]>(task.checklist);
  const [newItem, setNewItem] = useState("");
  const today = dayKey(now.value);
  const [busy, setBusy] = useState(false);
  const lists = me.value?.lists ?? [];
  const people = me.value?.people ?? [];
  const dialog = useRef<HTMLDivElement>(null);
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
    if (important !== task.important) changes.important = important;
    if (plannedOn !== task.planned_on) changes.planned_on = plannedOn;
    if (notes.trim() !== task.notes) changes.notes = notes.trim();
    const allItems = newItem.trim() ? [...items, { text: newItem.trim(), done: false }] : items;
    if (JSON.stringify(allItems) !== JSON.stringify(task.checklist)) changes.checklist = allItems;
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
          <button class={`chip ${important ? "on" : ""}`} onClick={() => setImportant(!important)} disabled={busy}>
            ⭐ Важно
          </button>
          <button
            class={`chip ${plannedOn === today ? "on" : ""}`}
            onClick={() => setPlannedOn(plannedOn === today ? null : today)}
            disabled={busy}
          >
            ☀️ В мой день
          </button>
        </div>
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
                {l.members.length > 0 || l.owner_id !== me.value?.id ? " 👥" : ""}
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
        <div class="field">
          <span class="muted small">Чек-лист</span>
          <ul class="checklist">
            {items.map((item, i) => (
              <li key={i}>
                <label>
                  <input
                    type="checkbox"
                    checked={item.done}
                    onChange={() => setItems(items.map((it, j) => (j === i ? { ...it, done: !it.done } : it)))}
                  />
                  <span class={item.done ? "done" : ""}>{item.text}</span>
                </label>
                <button class="link muted" aria-label="Убрать пункт" onClick={() => setItems(items.filter((_, j) => j !== i))}>
                  ✕
                </button>
              </li>
            ))}
          </ul>
          <input
            class="item-input"
            value={newItem}
            placeholder="＋ Пункт"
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
        </div>
        <label class="field">
          <span class="muted small">Заметка</span>
          <textarea
            value={notes}
            onInput={(e) => setNotes(e.currentTarget.value)}
            rows={3}
            maxLength={4000}
            placeholder="Телефон, ссылка, подробности…"
          />
        </label>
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
