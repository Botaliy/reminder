import { useEffect, useState } from "preact/hooks";
import { api, type Channel, type Prefs } from "../api";
import { Icon } from "../icons";
import { addList, commandAnswer, runPlan, snoozeTask, snoozing, showingCalendar, showingSettings, managingLists, me, shareList, showToast } from "../state";
import { Sheet, Group, isShared, personName } from "./ui";

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const CHANNELS: [Channel, string][] = [
  ["both", "Telegram и push"],
  ["telegram", "Только Telegram"],
  ["push", "Только push"],
];

/** Each person's own: digest and review hours, quiet hours, where reminders go. */
export function SettingsSheet() {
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

/** The calendar subscription: a secret link for Apple or Google Calendar. */
export function CalendarSheet() {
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
export function CommandSheet() {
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
export function ListsSheet() {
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

/** Later, from the list: for an overdue task of mine. */
export function SnoozeSheet() {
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
