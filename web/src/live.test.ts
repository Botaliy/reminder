import { describe, expect, it } from "vitest";
import { backoff, parseSse } from "./live";

describe("parseSse", () => {
  it("reads events and skips pings", () => {
    const { events, rest } = parseSse(": ping\n\nevent: changed\ndata: {}\n\n");
    expect(events).toEqual([{ event: "changed", data: "{}" }]);
    expect(rest).toBe("");
  });
  it("keeps an unfinished event for the next chunk", () => {
    const first = parseSse("event: changed\nda");
    expect(first.events).toEqual([]);
    const second = parseSse(first.rest + "ta: {}\n\nevent: chan");
    expect(second.events).toEqual([{ event: "changed", data: "{}" }]);
    expect(second.rest).toBe("event: chan");
  });
  it("takes CRLF, data without a space, several data lines, the default name", () => {
    expect(parseSse("event:changed\r\ndata:{}\r\n\r\n").events).toEqual([{ event: "changed", data: "{}" }]);
    expect(parseSse("data: a\ndata: b\n\n").events).toEqual([{ event: "message", data: "a\nb" }]);
  });
  it("a burst is several events at once", () => {
    expect(parseSse("event: changed\ndata: {}\n\nevent: changed\ndata: {}\n\n").events).toHaveLength(2);
  });
});

describe("backoff", () => {
  it("waits 1, 2, 5 seconds, then every 15", () => {
    expect([0, 1, 2, 3, 10].map(backoff)).toEqual([1000, 2000, 5000, 15_000, 15_000]);
  });
});
