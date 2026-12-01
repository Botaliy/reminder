// Live updates: the server says "changed" over Server-Sent Events and the page
// refetches. Read with fetch, not EventSource: inside Telegram the request
// needs the Authorization header, which EventSource can't send.

import { authHeaders } from "./api";

export type SseEvent = { event: string; data: string };

/** The complete events in what's arrived so far; rest: an unfinished one, to
 * prepend to the next chunk. Comment lines (": ping") carry nothing. */
export function parseSse(text: string): { events: SseEvent[]; rest: string } {
  const normalized = text.replace(/\r\n?/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: SseEvent[] = [];
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    let any = false;
    for (const line of block.split("\n")) {
      if (line === "" || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      let value = colon < 0 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") {
        event = value;
        any = true;
      } else if (field === "data") {
        data.push(value);
        any = true;
      }
    }
    if (any) events.push({ event, data: data.join("\n") });
  }
  return { events, rest };
}

/** The wait before reconnecting after the attempt-th failure in a row. */
export function backoff(attempt: number): number {
  return [1000, 2000, 5000][attempt] ?? 15_000;
}

/** A stream that reconnects by itself until closed; a 401 stops it until the
 * next open(). onChanged also runs after a dropped stream comes back, since
 * changes may have been missed meanwhile. */
export function liveStream(onChanged: () => void): { open(): void; close(): void } {
  let abort: AbortController | null = null;
  let retry: number | undefined;
  let attempt = 0;

  async function connect(ctrl: AbortController, missed: boolean) {
    let opened = false;
    try {
      const response = await fetch("api/events", {
        headers: { ...authHeaders(), Accept: "text/event-stream" },
        credentials: "same-origin",
        cache: "no-store",
        signal: ctrl.signal,
      });
      if (response.status === 401) {
        // Logged out or Telegram's signature expired: the regular refresh deals with it.
        abort = null;
        return;
      }
      if (!response.ok || !response.body) throw new Error(`events ${response.status}`);
      opened = true;
      attempt = 0;
      if (missed) onChanged();
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        const { events, rest } = parseSse(buffer + decoder.decode(value, { stream: true }));
        buffer = rest;
        if (events.some((e) => e.event === "changed")) onChanged();
      }
    } catch {
      // Network gone or aborted: the check below tells them apart.
    }
    if (ctrl.signal.aborted || abort !== ctrl) return;
    retry = window.setTimeout(() => {
      if (abort === ctrl) void connect(ctrl, missed || opened);
    }, backoff(attempt++));
  }

  return {
    open() {
      if (abort) return;
      attempt = 0;
      abort = new AbortController();
      void connect(abort, false);
    },
    close() {
      clearTimeout(retry);
      abort?.abort();
      abort = null;
    },
  };
}
