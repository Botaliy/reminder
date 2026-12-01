import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import { api, ApiError, type Channel, type ChecklistItem, type Prefs, REPEAT_LABELS, type Repeat, repeatLabel, type Task } from "./api";
import { beforeLabel, clock, dayKey, dayTitle, doneDayTitle, fromInput, quickPicks, showDue, toInput, untilLabel, WEEKDAYS_MON, weekdayIndex } from "./format";
import { Icon, type IconName } from "./icons";
import { disablePush, enablePush, pushState, type PushState } from "./push";
import {
  addList, addTask, type Changes, closeTask, commandAnswer, doneMore, doneTasks, loadMoreDone, runPlan, snoozeTask, snoozing, showingCalendar, showingSettings, editing, found, groups, listFilter, logout, managingLists, me,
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

/** The last 4 characters of the login code, as the bot shows them. */
const loginCode = (code: string) => code.slice(-4).toUpperCase();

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
      <p class="login-lead">Записать, не забыть, получить напоминание вовремя.</p>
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
            <Icon name="plane" />
            Войти через Telegram
          </a>
          <p class={`login-hint ${waiting ? "waiting" : ""}`}>
            {waiting && <span class="spinner" />}
            <span>
              {waiting
                ? "Жду подтверждения в Telegram — проверь, что код в боте такой же, нажми «✅ Войти» и возвращайся сюда."
                : "Откроется бот и спросит, ты ли это."}
            </span>
          </p>
          {/* The bot shows the same: a login link sent by someone else won't match. */}
          {link && (
            <p class="muted small">
              Код входа: <span class="login-code">{loginCode(link.code)}</span>
            </p>
          )}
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

  const inTelegram = Boolean(tgInitData());
  const today = new Date(now.value * 1000).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" });
  const tabs: [Tab, string, number][] = [
    ["day", "Мой день", myDay.value.length],
    ["open", "Все", openTasks.value.length],
    ["week", "Неделя", 0],
    ["done", "Сделано", 0],
  ];

  return (
    <div class={`app ${inTelegram ? "in-telegram" : ""}`}>
      {/* Telegram shows the app's name itself. */}
      {!inTelegram && (
        <header class="top">
          <div class="top-title">
            <span class="top-date">{today}</span>
            <h1>Напоминания</h1>
          </div>
          {me.value?.id !== 0 && (
            <div class="top-actions">
              <PushToggle />
              <button class="icon-button" onClick={() => (showingCalendar.value = true)} title="Задачи в календаре" aria-label="Задачи в календаре">
                <Icon name="calendar" />
              </button>
              <button class="icon-button" onClick={() => (showingSettings.value = true)} title="Мои настройки" aria-label="Мои настройки">
                <Icon name="sliders" />
              </button>
              <button
                class="icon-button"
                onClick={() => confirm("Выйти из приложения на этом устройстве?") && logout()}
                title="Выйти"
                aria-label="Выйти"
              >
                <Icon name="logout" />
              </button>
            </div>
          )}
        </header>
      )}
      {offline.value && (
        <div class="offline" role="status">
          <Icon name="cloudOff" />
          Нет связи — показываю, что было в прошлый раз
        </div>
      )}
      <label class="search">
        <Icon name="search" />
        <input
          type="search"
          placeholder="Поиск по задачам и заметкам"
          aria-label="Поиск по задачам и заметкам"
          value={query.value}
          onInput={(e) => search(e.currentTarget.value)}
        />
      </label>
      {query.value.trim() ? (
        <main>
          <SearchResults />
        </main>
      ) : (
        <>
          {/* data-tab moves the thumb under the active tab. */}
          <nav class="tabs" data-tab={tab.value}>
            {tabs.map(([key, label, count]) => (
              <button key={key} class={tab.value === key ? "active" : ""} aria-current={tab.value === key ? "page" : undefined} onClick={() => showTab(key)}>
                {label}
                {count > 0 && <span class="count">{count}</span>}
              </button>
            ))}
          </nav>
          {tab.value === "open" && <ListFilter />}
          <main key={tab.value}>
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
      {showingSettings.value && <SettingsSheet />}
      {snoozing.value && <SnoozeSheet />}
      {editing.value && <EditSheet key={editing.value.task.id} task={editing.value.task} askWhen={editing.value.askWhen} />}
      {toast.value && (
        <div class={`toast ${toast.value.undo ? "with-action" : ""}`} role="status">
          <span>{toast.value.text}</span>
          {toast.value.undo && (
            <button class="toast-action" onClick={toast.value.undo}>
              Отменить
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** A bottom sheet on a phone, a dialog on a wide screen. */
function Sheet(props: { title: string; icon?: IconName; onClose: () => void; footer?: ComponentChildren; children: ComponentChildren }) {
  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && props.onClose()}>
      <div class="sheet" role="dialog" aria-modal="true" aria-label={props.title}>
        <div class="sheet-head">
          <span class="grabber" aria-hidden="true" />
          <h2>
            {props.icon && <Icon name={props.icon} />}
            {props.title}
          </h2>
          <button class="icon-button" onClick={props.onClose} title="Закрыть" aria-label="Закрыть">
            <Icon name="x" />
          </button>
        </div>
        <div class="sheet-body">{props.children}</div>
        {props.footer && <div class="sheet-foot">{props.footer}</div>}
      </div>
    </div>
  );
}

/** A titled block of controls inside a sheet. */
function Group({ icon, label, children }: { icon: IconName; label: string; children: ComponentChildren }) {
  return (
    <div class="group">
      <div class="group-title">
        <Icon name={icon} />
        {label}
      </div>
      {children}
    </div>
  );
}

function Empty({ icon, title, children }: { icon: IconName; title: string; children?: ComponentChildren }) {
  return (
    <div class="empty">
      <span class="empty-art">
        <Icon name={icon} />
      </span>
      <p class="empty-title">{title}</p>
      {children && <p class="muted">{children}</p>}
    </div>
  );
}

const isShared = (l: { members: number[]; owner_id: number }) => l.members.length > 0 || l.owner_id !== me.value?.id;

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
      class={`icon-button ${state === "on" ? "on" : ""}`}
      onClick={toggle}
      disabled={busy}
      title={state === "on" ? "Уведомления включены" : "Включить уведомления"}
      aria-label={state === "on" ? "Выключить уведомления" : "Включить уведомления"}
    >
      <Icon name={state === "on" ? "bell" : "bellOff"} />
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

/** The calendar subscription: a secret link for Apple or Google Calendar. */
const HOURS = Array.from({ length: 24 }, (_, h) => h);
const CHANNELS: [Channel, string][] = [
  ["both", "Telegram и push"],
  ["telegram", "Только Telegram"],
  ["push", "Только push"],
];

/** Each person's own: digest and review hours, quiet hours, where reminders go. */
function SettingsSheet() {
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const close = () => (showingSettings.value = false);
  useEffect(() => {
    api<Prefs>("GET", "settings").then(setPrefs, () => showToast("Не получилось загрузить настройки"));
  }, []);

  async function change(changes: Partial<Prefs>) {
    try {
      setPrefs(await api<Prefs>("PATCH", "settings", changes));
    } catch (error) {
      showToast(error instanceof Error ? error.message : "Не получилось сохранить");
    }
  }

  const hourSelect = (value: number, onChange: (h: number) => void, label: string, off?: string) => (
    <select class="input" aria-label={label} value={value} onChange={(e) => onChange(Number(e.currentTarget.value))}>
      {off && <option value={-1}>{off}</option>}
      {HOURS.map((h) => (
        <option key={h} value={h}>
          {h}:00
        </option>
      ))}
    </select>
  );

  return (
    <Sheet title="Мои настройки" icon="sliders" onClose={close}>
      {prefs && (
        <>
          <Group icon="sun" label="Утренняя сводка">
            {hourSelect(prefs.digest_hour, (h) => change({ digest_hour: h }), "Час утренней сводки", "Не присылать")}
          </Group>
          <Group icon="inbox" label="Разбор недели (воскресенье)">
            {hourSelect(prefs.review_hour, (h) => change({ review_hour: h }), "Час разбора недели", "Не предлагать")}
          </Group>
          <Group icon="bellOff" label="Тихие часы — повторы ждут утра">
            <div class="row">
              {hourSelect(prefs.quiet_start, (h) => change({ quiet_start: h }), "Начало тихих часов")}
              <span class="muted">—</span>
              {hourSelect(prefs.quiet_end, (h) => change({ quiet_end: h }), "Конец тихих часов")}
            </div>
            {prefs.quiet_start === prefs.quiet_end && <p class="muted small">Одинаковые часы — тихих часов нет.</p>}
          </Group>
          <Group icon="bell" label="Куда присылать напоминания">
            <div class="chips">
              {CHANNELS.map(([key, label]) => (
                <button key={key} class={`chip ${prefs.channel === key ? "on" : ""}`} aria-pressed={prefs.channel === key} onClick={() => change({ channel: key })}>
                  {label}
                </button>
              ))}
            </div>
            <p class="muted small">«Только push» без включённых уведомлений в браузере всё равно придёт в Telegram.</p>
          </Group>
        </>
      )}
    </Sheet>
  );
}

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
    <Sheet title="Задачи в календаре" icon="calendar" onClose={close}>
      <p class="lead">
        Подпишись — и задачи со временем и запланированные на день появятся в твоём календаре и будут обновляться сами.
      </p>
      {links && (
        <>
          <a class="button primary" href={links.webcal}>
            Открыть в Календаре (iPhone, Mac)
          </a>
          <div class="copy-row">
            <input class="input" readOnly value={links.url} aria-label="Ссылка на календарь" onFocus={(e) => e.currentTarget.select()} />
            <button class="button ghost" onClick={() => navigator.clipboard.writeText(links.url).then(() => showToast("Скопировано"))}>
              <Icon name="copy" />
              Скопировать
            </button>
          </div>
          <p class="muted small">
            Google: calendar.google.com → «Другие календари» → ＋ → «По URL» → вставить ссылку. Ссылка секретная: кто её знает, видит
            твои задачи.
          </p>
          <button class="link muted" onClick={renew}>
            Сделать новую ссылку
          </button>
        </>
      )}
    </Sheet>
  );
}

/** What the AI made of a command: an answer, or a plan to confirm. */
function CommandSheet() {
  const command = commandAnswer.value!;
  const close = () => (commandAnswer.value = null);
  return (
    <Sheet
      title={command.token ? "Сделать так?" : "Ответ"}
      icon="sparkles"
      onClose={close}
      footer={
        command.token ? (
          <>
            <button class="button ghost" onClick={close}>
              Отмена
            </button>
            <button class="button primary" onClick={() => runPlan(command.token!)}>
              <Icon name="check" />
              Сделать
            </button>
          </>
        ) : (
          <button class="button primary" onClick={close}>
            Понятно
          </button>
        )
      }
    >
      <p class="answer">{command.answer}</p>
    </Sheet>
  );
}

/** Lists: who else sees each of mine; leaving one shared with me; a new one. */
function ListsSheet() {
  const [name, setName] = useState("");
  const myId = me.value?.id;
  const others = (me.value?.people ?? []).filter((p) => p.id !== myId);
  const close = () => (managingLists.value = false);
  return (
    <Sheet title="Списки" onClose={close}>
      <ul class="lists">
        {(me.value?.lists ?? []).map((l) => (
          <li key={l.id}>
            <span class="list-name">
              <Icon name={isShared(l) ? "users" : "list"} />
              {l.name}
            </span>
            {l.owner_id === myId ? (
              <span class="chips">
                {others.map((p) => {
                  const on = l.members.includes(p.id);
                  return (
                    <button key={p.id} class={`chip small ${on ? "on" : ""}`} aria-pressed={on} onClick={() => shareList(l, p.id, !on)}>
                      {on && <Icon name="check" />}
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
      {others.length > 0 && <p class="muted small">Нажми на имя, чтобы открыть список: его задачи увидят оба, отмечать может любой.</p>}
      <form
        class="new-list"
        onSubmit={async (e) => {
          e.preventDefault();
          if (name.trim() && (await addList(name.trim()))) setName("");
        }}
      >
        <input class="input" value={name} placeholder="Новый список" aria-label="Новый список" maxLength={40} onInput={(e) => setName(e.currentTarget.value)} />
        <button class="button ghost" type="submit" disabled={!name.trim()} aria-label="Добавить список">
          <Icon name="plus" />
        </button>
      </form>
      <button class="nav-row" onClick={() => ((managingLists.value = false), (showingCalendar.value = true))}>
        <Icon name="calendar" />
        <span>Задачи в календаре iPhone, Mac или Google</span>
        <Icon name="chevron" />
      </button>
      <button class="nav-row" onClick={() => ((managingLists.value = false), (showingSettings.value = true))}>
        <Icon name="sliders" />
        <span>Мои настройки: сводка, тихие часы, уведомления</span>
        <Icon name="chevron" />
      </button>
    </Sheet>
  );
}

function MyDay() {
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

function Week() {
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

function SearchResults() {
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

function OpenList() {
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

/** Later, from the list: for an overdue task of mine. */
function SnoozeSheet() {
  const task = snoozing.value!;
  return (
    <Sheet title="Отложить" icon="alarm" onClose={() => (snoozing.value = null)}>
      <button class="button ghost" onClick={() => snoozeTask(task, { minutes: 15 })}>
        +15 минут
      </button>
      <button class="button ghost" onClick={() => snoozeTask(task, { minutes: 60 })}>
        +1 час
      </button>
      <button class="button ghost" onClick={() => snoozeTask(task, { tomorrow: true })}>
        Завтра в это же время
      </button>
    </Sheet>
  );
}

/** The circle's tick, drawn when the task is done. */
function Tick() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7 12.5l3.2 3.2L17 9" />
    </svg>
  );
}

/** How long the tick and the folding row take before the task leaves the list. */
const CLOSING_MS = 460;

function TaskRow({ task }: { task: Task }) {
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

function DoneRow({ task, when, who, children }: { task: Task; when: string | null | 0; who?: string; children?: ComponentChildren }) {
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

function DoneList() {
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

/** Minutes before the time: the usual choices for "Напомнить". */
const BEFORE_PICKS = [0, 10, 30, 60, 1440];

function EditSheet({ task, askWhen }: { task: Task; askWhen: boolean }) {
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
