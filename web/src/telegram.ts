// Inside Telegram the page is a Mini App: Telegram's script gives initData
// (who's asking, signed by Telegram) and the theme. In a browser it isn't
// loaded at all, so the PWA works offline and talks to no one but us.

export type TgWebApp = {
  initData: string;
  colorScheme: "light" | "dark";
  themeParams: Record<string, string>;
  ready(): void;
  expand(): void;
  onEvent(event: string, callback: () => void): void;
  HapticFeedback?: {
    notificationOccurred(type: "success" | "warning" | "error"): void;
    impactOccurred(style: "light" | "medium" | "heavy" | "rigid" | "soft"): void;
  };
  BackButton?: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void };
  setHeaderColor?(color: string): void;
};

declare global {
  interface Window {
    Telegram?: { WebApp: TgWebApp };
  }
}

function launchedFromTelegram(): boolean {
  return location.hash.includes("tgWebAppData") || sessionStorage.getItem("__telegram__initParams") !== null;
}

export async function loadTelegram(): Promise<TgWebApp | null> {
  if (!launchedFromTelegram()) return null;
  await new Promise<void>((resolve) => {
    const script = document.createElement("script");
    script.src = "https://telegram.org/js/telegram-web-app.js";
    script.onload = script.onerror = () => resolve();
    document.head.append(script);
  });
  const tg = window.Telegram?.WebApp;
  if (!tg?.initData) return null;
  tg.ready();
  tg.expand();
  return tg;
}

export function tgInitData(): string {
  return window.Telegram?.WebApp?.initData ?? "";
}

/** Telegram's signature on initData is accepted for a day (the server's
 * MAX_INIT_DATA_AGE): a Mini App left open longer must be reopened. */
export function initDataStale(): boolean {
  const authDate = Number(new URLSearchParams(tgInitData()).get("auth_date"));
  return authDate > 0 && Date.now() / 1000 - authDate > 24 * 3600;
}

/** "light": a small tick, e.g. a swipe passing the point where letting go acts. */
export function haptic(type: "success" | "warning" | "error" | "light"): void {
  const feedback = window.Telegram?.WebApp?.HapticFeedback;
  if (type === "light") feedback?.impactOccurred("light");
  else feedback?.notificationOccurred(type);
}
