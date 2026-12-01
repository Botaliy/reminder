import { useEffect, useState } from "preact/hooks";
import { api, type Channel } from "../api";
import { deviceTz, tzLabel } from "../format";
import { Icon } from "../icons";
import {
  addList,
  commandAnswer,
  loadPrefs,
  prefs,
  runPlan,
  savePrefs,
  setListQuick,
  snoozeTask,
  snoozing,
  showingCalendar,
  showingSettings,
  managingLists,
  me,
  shareList,
  showToast,
} from "../state";
import { Sheet, Group, isShared, personName } from "./ui";

const HOURS = Array.from({ length: 24 }, (_, h) => h);
const CHANNELS: [Channel, string][] = [
  ["both", "Telegram и push"],
  ["telegram", "Только Telegram"],
  ["push", "Только push"],
];

/** Each person's own: digest, evening and review hours, quiet hours, where reminders go, the time zone. */
export function SettingsSheet() {
  const close = () => (showingSettings.value = false);
  useEffect(() => {
    // Fresh each time: the bot may have changed them.
    void loadPrefs().then(() => prefs.value || showToast("Не получилось загрузить настройки"));
  }, []);
  const change = savePrefs;
  const p = prefs.value;
  const device = deviceTz();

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
      {p && (
        <>
          <Group icon="sun" label="Утренняя сводка">
            {hourSelect(p.digest_hour, (h) => change({ digest_hour: h }), "Час утренней сводки", "Не присылать")}
          </Group>
          <Group icon="moon" label="Вечерний итог">
            {hourSelect(p.evening_hour ?? -1, (h) => change({ evening_hour: h }), "Час вечернего итога", "Не присылать")}
            <p class="muted small">Что осталось на сегодня — и кнопка перенести на завтра.</p>
          </Group>
          <Group icon="inbox" label="Разбор недели (воскресенье)">
            {hourSelect(p.review_hour, (h) => change({ review_hour: h }), "Час разбора недели", "Не предлагать")}
          </Group>
          <Group icon="bellOff" label="Тихие часы — повторы ждут утра">
            <div class="row">
              {hourSelect(p.quiet_start, (h) => change({ quiet_start: h }), "Начало тихих часов")}
              <span class="muted">—</span>
              {hourSelect(p.quiet_end, (h) => change({ quiet_end: h }), "Конец тихих часов")}
            </div>
            {p.quiet_start === p.quiet_end && <p class="muted small">Одинаковые часы — тихих часов нет.</p>}
          </Group>
          <Group icon="bell" label="Куда присылать напоминания">
            <div class="chips">
              {CHANNELS.map(([key, label]) => (
                <button key={key} class={`chip ${p.channel === key ? "on" : ""}`} aria-pressed={p.channel === key} onClick={() => change({ channel: key })}>
                  {label}
                </button>
              ))}
            </div>
            <p class="muted small">«Только push» без включённых уведомлений в браузере всё равно придёт в Telegram.</p>
          </Group>
          <Group icon="globe" label="Часовой пояс">
            <p class="tz">{p.tz ? tzLabel(p.tz) : "Не задан"}</p>
            {device && device !== p.tz && (
              <button class="button ghost" onClick={() => change({ tz: device })}>
                Взять с этого устройства: {tzLabel(device)}
              </button>
            )}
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
              <Icon name={l.quick ? "cart" : isShared(l) ? "users" : "list"} />
              {l.name}
            </span>
            {l.owner_id === myId ? (
              <span class="chips">
                <button class={`chip small ${l.quick ? "on" : ""}`} aria-pressed={l.quick} onClick={() => setListQuick(l, !l.quick)}>
                  <Icon name="cart" />
                  перечень
                </button>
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
      {(me.value?.lists ?? []).some((l) => l.owner_id === myId) && (
        <p class="muted small">Перечень — список без времени и напоминаний: покупки, что взять в поездку.</p>
      )}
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
