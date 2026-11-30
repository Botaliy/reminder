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
};

export type ChecklistItem = { text: string; done: boolean };

export type List = { id: number; name: string; owner_id: number; members: number[] };

export type Repeat = "daily" | "weekdays" | "weekly" | "monthly";

export const REPEAT_LABELS: Record<Repeat, string> = {
  daily: "Каждый день",
  weekdays: "По будням",
  weekly: "Каждую неделю",
  monthly: "Каждый месяц",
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

/** A call to our server: "tasks" goes to ./api/tasks, next to the page. */
export async function api<T>(method: "GET" | "POST" | "PATCH", path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const initData = tgInitData();
  if (initData) headers.Authorization = `tma ${initData}`;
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
