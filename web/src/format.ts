// Times on the page are in the device's own time zone; the server keeps unix seconds.

const WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];
/** Monday first, like the server's repeat_days (0 = Monday). */
export const WEEKDAYS_MON = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

export const EVENING_HOUR = 19;
export const MORNING_HOUR = 9;

const date = (ts: number) => new Date(ts * 1000);
const pad = (n: number) => String(n).padStart(2, "0");

/** Whole calendar days from now's date to ts's date. */
export function dayDiff(ts: number, now: number): number {
  const a = date(now);
  const b = date(ts);
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((start(b) - start(a)) / 86_400_000);
}

export function clock(ts: number): string {
  const d = date(ts);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** "сегодня, 10:00", "завтра, 10:00", "пт, 4 дек, 10:00", "4 янв 2027, 10:00". */
export function showDue(ts: number, now: number): string {
  const days = dayDiff(ts, now);
  if (days === 0) return `сегодня, ${clock(ts)}`;
  if (days === 1) return `завтра, ${clock(ts)}`;
  if (days === -1) return `вчера, ${clock(ts)}`;
  const d = date(ts);
  let day = `${d.getDate()} ${MONTHS[d.getMonth()]}`;
  if (d.getFullYear() !== date(now).getFullYear()) day += ` ${d.getFullYear()}`;
  if (days > 1 && days < 7) day = `${WEEKDAYS[d.getDay()]}, ${day}`;
  return `${day}, ${clock(ts)}`;
}

export function atHour(now: number, hour: number, days = 0): number {
  const d = date(now);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days, hour).getTime() / 1000;
}

export function quickPicks(now: number): { label: string; ts: number }[] {
  const picks = [{ label: "Через час", ts: now + 3600 }];
  const evening = atHour(now, EVENING_HOUR);
  if (evening - now > 3600) picks.push({ label: `Вечером, ${EVENING_HOUR}:00`, ts: evening });
  picks.push({ label: `Завтра в ${MORNING_HOUR}:00`, ts: atHour(now, MORNING_HOUR, 1) });
  return picks;
}

/** The local date as "YYYY-MM-DD", like the server's planned_on. */
export function dayKey(ts: number): string {
  const d = date(ts);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "пн, 1 дек" for the week view. */
export function dayTitle(ts: number, now: number): string {
  const days = dayDiff(ts, now);
  const d = date(ts);
  const name = `${WEEKDAYS[d.getDay()]}, ${d.getDate()} ${MONTHS[d.getMonth()]}`;
  return days === 0 ? `Сегодня, ${name}` : days === 1 ? `Завтра, ${name}` : name;
}

/** "Сегодня", "Вчера", "пт, 27 ноя": a day heading in the done list. */
export function doneDayTitle(ts: number, now: number): string {
  const days = dayDiff(ts, now);
  if (days === 0) return "Сегодня";
  if (days === -1) return "Вчера";
  const d = date(ts);
  let name = `${WEEKDAYS[d.getDay()]}, ${d.getDate()} ${MONTHS[d.getMonth()]}`;
  if (d.getFullYear() !== date(now).getFullYear()) name += ` ${d.getFullYear()}`;
  return name;
}

/** For <input type="datetime-local">. */
export function toInput(ts: number): string {
  const d = date(ts);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${clock(ts)}`;
}

export function fromInput(value: string): number | null {
  const ms = new Date(value).getTime();
  return Number.isNaN(ms) ? null : Math.floor(ms / 1000);
}

/** The weekday of ts as the server counts it: 0 = Monday … 6 = Sunday. */
export function weekdayIndex(ts: number): number {
  return (date(ts).getDay() + 6) % 7;
}

/** "за 10 мин", "за 1 ч 30 мин", "за 2 д": how long before the time a reminder comes. */
export function beforeLabel(minutes: number): string {
  if (minutes >= 1440 && minutes % 1440 === 0) return `за ${minutes / 1440} д`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return `за ${[h && `${h} ч`, m && `${m} мин`].filter(Boolean).join(" ")}`;
}

/** "15:00" today, "завтра, 09:00" on another day: the end of a snooze. */
export function untilLabel(ts: number, now: number): string {
  return dayDiff(ts, now) === 0 ? clock(ts) : showDue(ts, now);
}

/** "молоко, хлеб\nсыр" → items for a «перечень»: one per comma or line, at most max;
 * rest: what's beyond max, to give back to the field. */
export function splitItems(text: string, max = 30): { items: string[]; rest: string } {
  const all = text
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
  return { items: all.slice(0, max), rest: all.slice(max).join(", ") };
}

/** The device's own zone, e.g. "Europe/Berlin"; "" if the browser won't say. */
export function deviceTz(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
  } catch {
    return "";
  }
}

/** "America/New_York" → "America/New York". */
export function tzLabel(tz: string): string {
  return tz.replace(/_/g, " ");
}

/** Whether the clocks of two zones show the same time right now: "Europe/Kiev"
 * and "Europe/Kyiv" are one zone under two names, Berlin and Paris two zones
 * with one time — neither is worth asking about. */
export function sameClock(a: string, b: string, at = new Date()): boolean {
  try {
    const wall = (timeZone: string) => new Intl.DateTimeFormat("en-GB", { timeZone, dateStyle: "short", timeStyle: "short" }).format(at);
    return wall(a) === wall(b);
  } catch {
    return a === b;
  }
}

/** Ask to switch the saved zone: the device's clock shows another time, and that zone wasn't turned down before. */
export function shouldAskTz(saved: string | undefined, device: string, declined: string | null): boolean {
  return Boolean(saved && device && saved !== device && declined !== device && !sameClock(saved, device));
}
