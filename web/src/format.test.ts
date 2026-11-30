// Runs in Europe/Berlin (npm test sets TZ): local times below are Berlin's.
import { describe, expect, it } from "vitest";
import { repeatLabel } from "./api";
import { dayKey, doneDayTitle, fromInput, quickPicks, showDue, toInput } from "./format";

const at = (local: string) => new Date(local).getTime() / 1000;
const NOW = at("2026-11-30T14:00"); // a Monday

describe("showDue", () => {
  it("says today, tomorrow, the weekday, the date", () => {
    expect(showDue(at("2026-11-30T18:30"), NOW)).toBe("сегодня, 18:30");
    expect(showDue(at("2026-12-01T09:00"), NOW)).toBe("завтра, 09:00");
    expect(showDue(at("2026-11-29T10:00"), NOW)).toBe("вчера, 10:00");
    expect(showDue(at("2026-12-04T10:00"), NOW)).toBe("пт, 4 дек, 10:00");
    expect(showDue(at("2026-12-20T10:00"), NOW)).toBe("20 дек, 10:00");
    expect(showDue(at("2027-01-04T10:00"), NOW)).toBe("4 янв 2027, 10:00");
  });
});

describe("quickPicks", () => {
  it("offers the evening only while it's more than an hour away", () => {
    expect(quickPicks(NOW).map((p) => p.label)).toEqual(["Через час", "Вечером, 19:00", "Завтра в 9:00"]);
    const late = quickPicks(at("2026-11-30T18:30"));
    expect(late.map((p) => p.label)).toEqual(["Через час", "Завтра в 9:00"]);
    expect(late[1].ts).toBe(at("2026-12-01T09:00"));
  });
});

describe("days and inputs", () => {
  it("dayKey is the local date", () => {
    expect(dayKey(at("2026-11-30T23:59"))).toBe("2026-11-30");
    expect(dayKey(at("2026-12-01T00:01"))).toBe("2026-12-01");
  });
  it("datetime-local round-trips", () => {
    expect(toInput(at("2026-12-04T09:05"))).toBe("2026-12-04T09:05");
    expect(fromInput("2026-12-04T09:05")).toBe(at("2026-12-04T09:05"));
    expect(fromInput("")).toBeNull();
  });
  it("done list headings", () => {
    expect(doneDayTitle(at("2026-11-30T09:00"), NOW)).toBe("Сегодня");
    expect(doneDayTitle(at("2026-11-29T22:00"), NOW)).toBe("Вчера");
    expect(doneDayTitle(at("2026-11-27T10:00"), NOW)).toBe("пт, 27 ноя");
    expect(doneDayTitle(at("2025-12-31T10:00"), NOW)).toBe("ср, 31 дек 2025");
  });
});

describe("repeatLabel", () => {
  it("matches the bot's wording", () => {
    expect(repeatLabel("weekly")).toBe("каждую неделю");
    expect(repeatLabel("weekly", 2)).toBe("каждые 2 недели");
    expect(repeatLabel("monthly", 5)).toBe("каждые 5 месяцев");
    expect(repeatLabel("weekly", 21)).toBe("каждую 21 неделю");
    expect(repeatLabel("yearly", 3)).toBe("каждые 3 года");
    expect(repeatLabel("weekdays", 2)).toBe("по будням");
  });
});
