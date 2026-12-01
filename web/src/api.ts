import { WEEKDAYS_MON } from "./format";
import { tgInitData } from "./telegram";

export type Task = {
  id: number;
  text: string;
  due_at: number | null;
  status: "open" | "done" | "cancelled";
  nags: number;
  created_at: number;
  done_at: number | null;
  repeat: Repeat | null;
  owner_id: number;
  assignee_id: number;
  list_id: number | null;
  list_name: string | null;
  /** No time on purpose ("когда-нибудь"), not just unsorted. */
  someday: boolean;
  /** A local date ("YYYY-MM-DD") it's planned for, without a time: "my day". */
  planned_on: string | null;
  important: boolean;
  notes: string;
  checklist: ChecklistItem[];
  /** "каждые 2 недели": 2. */
  repeat_every: number;
  /** A done time of a repeating task: it can't be brought back on its own. */
  is_copy: boolean;
  /** Who ticked it off (or deleted it). */
  done_by: number | null;
  /** Minutes before due_at the first reminder comes; 0: at the time. */
  remind_before: number;
  /** Weekly on these weekdays (0 = Monday), sorted; []: weekly from the due date. */
  repeat_days: number[];
  /** When the next reminder goes out (after a snooze, later than due_at). */
  next_at: number | null;
  /** A repeating task: its latest times done in a row; 0 otherwise (and in old cached copies). */
  streak: number;
  /** A repeating task: times done in the last 30 days. */
  done_30d: number;
};

export type ChecklistItem = { text: string; done: boolean };

/** quick: a «перечень» — things to tick, no times or reminders (the shopping list). */
export type List = { id: number; name: string; owner_id: number; members: number[]; quick: boolean };

export type Repeat = "daily" | "weekdays" | "weekly" | "monthly" | "yearly";

export const REPEAT_LABELS: Record<Repeat, string> = {
  daily: "Каждый день",
  weekdays: "По будням",
  weekly: "Каждую неделю",
  monthly: "Каждый месяц",
  yearly: "Каждый год",
};

const UNITS: Partial<Record<Repeat, [string, string, string]>> = {
  daily: ["день", "дня", "дней"],
  weekly: ["неделю", "недели", "недель"],
  monthly: ["месяц", "месяца", "месяцев"],
  yearly: ["год", "года", "лет"],
};

/** "каждую неделю", "каждые 2 недели", "по вт, чт" — like the bot's repeat_label. */
export function repeatLabel(repeat: Repeat, every = 1, days: number[] = []): string {
  if (repeat === "weekly" && days.length >= 2) return `по ${days.map((d) => WEEKDAYS_MON[d]).join(", ")}`;
  const units = UNITS[repeat];
  if (every <= 1 || !units) return REPEAT_LABELS[repeat].toLowerCase();
  const [one, few, many] = units;
  const n10 = every % 10;
  const n100 = every % 100;
  if (n10 === 1 && n100 !== 11) return `${repeat === "weekly" ? "каждую" : "каждый"} ${every} ${one}`;
  return `каждые ${every} ${n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14) ? few : many}`;
}

export type Channel = "both" | "telegram" | "push";
export type Prefs = {
  quiet_start: number;
  quiet_end: number;
  digest_hour: number;
  review_hour: number;
  channel: Channel;
  /** The evening summary's hour; -1: off. */
  evening_hour: number;
  /** IANA name: the zone the server reads times in. */
  tz: string;
};

export type Me = {
  id: number;
  name: string;
  bot: string;
  people: { id: number; name: string }[];
  /** VAPID key for push; null when the server has no push. */
  push_key: string | null;
  lists: List[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Inside Telegram there's no cookie: every request carries the signed initData. */
export function authHeaders(): Record<string, string> {
  const initData = tgInitData();
  return initData ? { Authorization: `tma ${initData}` } : {};
}

/** A call to our server: "tasks" goes to ./api/tasks, next to the page. */
export async function api<T>(method: "GET" | "POST" | "PATCH", path: string, body?: unknown): Promise<T> {
  const headers = authHeaders();
  // The server takes changes only as JSON (that's its CSRF guard), even empty ones.
  if (method !== "GET") headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`api/${path}`, {
      method,
      headers,
      body: method === "GET" ? undefined : JSON.stringify(body ?? {}),
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "Нет связи с сервером");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data.error ?? `Ошибка ${response.status}`);
  return data as T;
}
