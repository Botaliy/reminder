import { useEffect } from "preact/hooks";
import { Icon } from "./icons";
import { commandAnswer, flush, outbox, snoozing, showingCalendar, showingSettings, editing, logout, managingLists, me, myDay, now, offline, openTasks, query, refreshSoon, search, type Tab, showTab, tab, toast } from "./state";
import { liveStream } from "./live";
import { tgInitData } from "./telegram";
import { Login } from "./components/Login";
import { MyDay, Week, SearchResults, OpenList, DoneList, ListFilter } from "./components/views";
import { SettingsSheet, CalendarSheet, CommandSheet, ListsSheet, SnoozeSheet } from "./components/sheets";
import { EditSheet } from "./components/EditSheet";
import { AddBar } from "./components/AddBar";
import { PushToggle } from "./components/PushToggle";
import { TravelBanner } from "./components/TravelBanner";

export function App() {
  if (me.value === undefined) return <div class="splash" />;
  if (me.value === null) return <Login />;
  return <Main />;
}

function Main() {
  // Back from Telegram or another app: the bot may have changed things.
  // While the page is in sight, the server also says when anything changes;
  // the minute timer stays as the fallback. Logging out unmounts this: the stream closes.
  useEffect(() => {
    const live = liveStream(refreshSoon);
    if (document.visibilityState === "visible") live.open();
    const onVisible = () => {
      if (document.visibilityState !== "visible") return live.close();
      live.open();
      void showTab(tab.value, true);
    };
    document.addEventListener("visibilitychange", onVisible);
    // The network is back: what was ticked offline goes to the server.
    const onOnline = () => void flush().then(() => showTab(tab.value, true));
    window.addEventListener("online", onOnline);
    const timer = setInterval(() => document.visibilityState === "visible" && void showTab(tab.value, true), 60_000);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
      clearInterval(timer);
      live.close();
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
          {outbox.value.length > 0
            ? `Нет связи — изменений ждут отправки: ${outbox.value.length}`
            : "Нет связи — показываю, что было в прошлый раз"}
        </div>
      )}
      <TravelBanner />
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
